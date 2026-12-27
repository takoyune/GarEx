"""C's ware DAT/ARC2 (.dat / .arc) archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/CsWare/ArcARC2.cs
- Specification: docs/formats/DAT_ARC2.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

ARC2_MAGIC = b"arc2"
HEADER_SIZE = 0x0C
ENTRY_RECORD_SIZE = 0x20
NAME_FIELD_SIZE = 0x10
MAX_ARC2_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)
UINT32_MAX = 0xFFFFFFFF

_CACHE_KEY = "dat_arc2_keys"

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "flac", "opus", "m4a", "wma"})
_SCRIPT_EXTS = frozenset({"txt", "scr", "ks", "xml", "json", "csv", "ini", "lua"})


def _detect_type(name: str, head: bytes) -> str:
    """Detect entry type from decrypted leading bytes, falling back to extension."""
    if head.startswith((b"\x89PNG", b"BM", b"\xff\xd8\xff", b"GIF8", b"DDS ")):
        return "image"
    if head.startswith((b"OggS", b"RIFF", b"fLaC", b"ID3")):
        return "audio"
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


def _decrypt_arc2(data: bytes, key1: int, key2: int) -> bytes:
    """Decrypt ARC2 payload bytes using the Fibonacci additive uint32 stream."""
    if (key1 | key2) == 0 or not data:
        return data

    orig_len = len(data)
    padded_len = (orig_len + 3) & ~3
    buf = bytearray(data)
    if padded_len > orig_len:
        buf.extend(b"\x00" * (padded_len - orig_len))

    k1 = key1 & UINT32_MAX
    k2 = key2 & UINT32_MAX
    for pos in range(0, padded_len, 4):
        key_sum = (k1 + k2) & UINT32_MAX
        word = struct.unpack_from("<I", buf, pos)[0]
        struct.pack_into("<I", buf, pos, (word - key_sum) & UINT32_MAX)
        k1 = k2
        k2 = key_sum

    return bytes(buf[:orig_len])


def _decode_name(raw_name: bytes, idx: int) -> str:
    """Decode a fixed 16-byte null-padded CP932 entry name."""
    nul = raw_name.find(b"\x00")
    trimmed = raw_name if nul == -1 else raw_name[:nul]
    if not trimmed:
        raise CorruptArchiveError(f"DAT/ARC2 entry #{idx} has an empty name")
    return trimmed.decode("cp932", errors="replace").replace("\\", "/")


def _read_header(reader: BinaryReader) -> tuple[int, int, int]:
    """Read and validate the 12-byte ARC2 header.

    Returns ``(count, index_offset, index_end)``.
    Raises ``CorruptArchiveError`` on invalid magic, count, or bounds.
    """
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"DAT/ARC2 archive header truncated (size={file_size})")

    reader.seek(0)
    magic, count, index_offset = struct.unpack("<4siI", reader.read_exact(HEADER_SIZE))
    if magic != ARC2_MAGIC:
        raise CorruptArchiveError(f"Invalid DAT/ARC2 magic: {magic!r}")
    if count <= 0 or count >= MAX_ARC2_ENTRIES:
        raise CorruptArchiveError(f"Invalid DAT/ARC2 entry count: {count}")
    if index_offset < HEADER_SIZE or index_offset >= file_size:
        raise CorruptArchiveError(
            f"DAT/ARC2 index offset {index_offset} out of bounds "
            f"(header={HEADER_SIZE}, file_size={file_size})"
        )

    index_size = count * ENTRY_RECORD_SIZE
    if index_size > file_size - index_offset:
        raise CorruptArchiveError(
            f"DAT/ARC2 index table extends beyond file "
            f"(index_offset={index_offset}, index_size={index_size}, file_size={file_size})"
        )
    return count, index_offset, index_offset + index_size


def _validate_entry_bounds(
    offset: int,
    size: int,
    index_offset: int,
    index_end: int,
    file_size: int,
    label: str,
) -> None:
    """Validate that an entry payload lies cleanly within the archive file."""
    if offset < 0 or size < 0 or offset > file_size or size > file_size - offset:
        raise CorruptArchiveError(
            f"DAT/ARC2 entry '{label}' extends beyond file "
            f"(offset={offset}, size={size}, file_size={file_size})"
        )
    if size > 0:
        if offset < HEADER_SIZE:
            raise CorruptArchiveError(
                f"DAT/ARC2 entry '{label}' overlaps header (offset={offset})"
            )
        if offset < index_end and offset + size > index_offset:
            raise CorruptArchiveError(
                f"DAT/ARC2 entry '{label}' overlaps index table "
                f"(offset={offset}, size={size}, index=[{index_offset}, {index_end}))"
            )


def _read_entries(reader: BinaryReader) -> list[Entry]:
    """Parse and strictly validate the ARC2 index table and cache per-entry keys."""
    file_size = reader.length
    count, index_offset, index_end = _read_header(reader)

    reader.seek(index_offset)
    raw_index = reader.read_exact(count * ENTRY_RECORD_SIZE)

    seen_names: set[str] = set()
    entries: list[Entry] = []
    key_map: dict[str, tuple[int, int, int, int]] = {}

    for idx, (raw_name, offset, size, key1, key2) in enumerate(
        struct.iter_unpack("<16sIIII", raw_index)
    ):
        name = _decode_name(raw_name, idx)
        _validate_entry_bounds(offset, size, index_offset, index_end, file_size, name)
        if name in seen_names:
            continue
        seen_names.add(name)

        head = b""
        if size >= 4:
            reader.seek(offset)
            raw_sig = reader.read_u32_le()
            dec_sig = (raw_sig - ((key1 + key2) & UINT32_MAX)) & UINT32_MAX
            head = struct.pack("<I", dec_sig)

        key_map[name] = (offset, size, key1, key2)
        entries.append(
            Entry(
                name=name,
                size=size,
                packed_size=None,
                offset=offset,
                type=_detect_type(name, head),
            )
        )

    reader.cache[_CACHE_KEY] = key_map
    return entries


@register_format
class CsWareDatArc2Format(NativeFormat):
    """C's ware DAT/ARC2 resource archive decoder and creator."""

    tag: ClassVar[str] = "DAT/ARC2"
    description: ClassVar[str] = "C's ware resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("dat", "arc")
    aliases: ClassVar[tuple[str, ...]] = ("CSWARE/ARC2",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for arc2 magic, sane count, valid index table, and first entry bounds."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            _count, index_offset, index_end = _read_header(reader)
            reader.seek(index_offset)
            raw_first = reader.read_exact(ENTRY_RECORD_SIZE)
            raw_name, offset, size, _key1, _key2 = struct.unpack("<16sIIII", raw_first)
            if not raw_name or raw_name[0] == 0:
                return False
            _validate_entry_bounds(
                offset, size, index_offset, index_end, reader.length, "entry#0"
            )
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the DAT/ARC2 archive directory and return metadata and entries."""
        entries = _read_entries(reader)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract and decrypt entry bytes with strict bounds checks."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")
        if (
            entry.offset < 0
            or entry.offset > reader.length
            or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond DAT/ARC2 archive bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )
        if entry.size == 0:
            return b""

        key_map = reader.cache.get(_CACHE_KEY)
        if not isinstance(key_map, dict) or entry.name not in key_map:
            _read_entries(reader)
            key_map = reader.cache.get(_CACHE_KEY, {})

        key1 = 0
        key2 = 0
        cached = key_map.get(entry.name) if isinstance(key_map, dict) else None
        if cached is not None:
            cached_offset, cached_size, cached_k1, cached_k2 = cached
            if entry.offset == cached_offset and entry.size == cached_size:
                key1, key2 = cached_k1, cached_k2

        reader.seek(entry.offset)
        raw = reader.read_exact(entry.size)
        return _decrypt_arc2(raw, key1, key2)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new unencrypted DAT/ARC2 archive."""
        count = len(files)
        if count <= 0 or count >= MAX_ARC2_ENTRIES:
            raise ValueError(
                f"DAT/ARC2 entry count must be between 1 and {MAX_ARC2_ENTRIES - 1}"
            )

        seen_names: set[str] = set()
        items: list[tuple[bytes, bytes]] = []
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name or "\x00" in clean_name:
                raise ValueError(f"Invalid DAT/ARC2 entry name: {clean_name!r}")
            if clean_name in seen_names:
                raise ValueError(f"Duplicate DAT/ARC2 entry name: {clean_name!r}")
            try:
                raw_name = clean_name.encode("cp932")
            except UnicodeEncodeError as exc:
                raise ValueError(
                    f"DAT/ARC2 entry name is not encodable as cp932: {clean_name!r}"
                ) from exc
            if len(raw_name) > NAME_FIELD_SIZE:
                raise ValueError(
                    f"DAT/ARC2 entry name exceeds {NAME_FIELD_SIZE} bytes in cp932: {clean_name!r}"
                )
            seen_names.add(clean_name)

            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > UINT32_MAX:
                raise ValueError(
                    f"DAT/ARC2 entry '{clean_name}' exceeds uint32 size limit"
                )
            items.append((raw_name.ljust(NAME_FIELD_SIZE, b"\x00"), payload))

        index_offset = HEADER_SIZE
        data_start = index_offset + count * ENTRY_RECORD_SIZE
        if data_start > UINT32_MAX:
            raise ValueError("DAT/ARC2 index table exceeds uint32 offset limit")

        index = bytearray()
        cursor = data_start
        for padded_name, payload in items:
            size = len(payload)
            if cursor > UINT32_MAX or size > UINT32_MAX - cursor:
                raise ValueError("DAT/ARC2 archive exceeds uint32 offset limit")
            index += struct.pack("<16sIIII", padded_name, cursor, size, 0, 0)
            cursor += size

        output.seek(0)
        output.write(struct.pack("<4siI", ARC2_MAGIC, count, index_offset))
        output.write(index)
        for _padded_name, payload in items:
            output.write(payload)
