"""Lambda engine DAT/CLS (.dat) archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Lambda/ArcCLS.cs
- Specification: docs/formats/DAT_CLS.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

CLS_MAGIC = b"CLS_"
FILELINK_MAGIC = b"FILELINK"
TEXFILE_SUBMAGIC = b"TEXFILE"

MIN_HEADER_SIZE = 0x1C
DEFAULT_HEADER_SIZE = 0x20
ENTRY_RECORD_SIZE = 0x40
NAME_FIELD_SIZE = 0x28
MAX_CLS_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)
UINT32_MAX = 0xFFFFFFFF

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp", "tex"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "flac", "opus", "m4a", "wma"})
_SCRIPT_EXTS = frozenset({"txt", "scr", "ks", "xml", "json", "csv", "ini", "lua"})


def _detect_type(reader: BinaryReader, offset: int, size: int, name: str) -> str:
    """Detect entry type from payload signature (matching ArcCLS.cs) with extension fallback."""
    if size >= 4:
        reader.seek(offset)
        head = reader.read_exact(min(size, 11))
        sig4 = head[:4]
        if sig4 == CLS_MAGIC:
            if len(head) >= 11 and head[4:11] == TEXFILE_SUBMAGIC:
                return "image"
        elif sig4 in (b"\x89PNG", b"DDS ", b"GIF8") or sig4.startswith((b"BM", b"\xff\xd8\xff")):
            return "image"
        elif sig4 == b"OggS":
            return "audio"
        elif sig4 == b"RIFF" and size >= 12:
            reader.seek(offset + 8)
            if reader.read_exact(4) == b"WAVE":
                return "audio"

    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


def _read_header(reader: BinaryReader) -> tuple[int, int, int]:
    """Read and validate the DAT/CLS header.

    Returns ``(count, index_offset, index_end)``.
    Raises ``CorruptArchiveError`` on any invalid magic, count, or bounds.
    """
    file_size = reader.length
    if file_size < MIN_HEADER_SIZE:
        raise CorruptArchiveError(f"DAT/CLS archive header truncated (size={file_size})")

    reader.seek(0)
    magic, sub_magic, _unk0, count, _unk1, index_offset = struct.unpack(
        "<4s8sIiII", reader.read_exact(MIN_HEADER_SIZE)
    )
    if magic != CLS_MAGIC:
        raise CorruptArchiveError(f"Invalid DAT/CLS magic: {magic!r}")
    if sub_magic != FILELINK_MAGIC:
        raise CorruptArchiveError(f"Invalid DAT/CLS sub-magic: {sub_magic!r}")
    if count <= 0 or count >= MAX_CLS_ENTRIES:
        raise CorruptArchiveError(f"Invalid DAT/CLS entry count: {count}")
    if index_offset < MIN_HEADER_SIZE:
        raise CorruptArchiveError(
            f"DAT/CLS index offset {index_offset} overlaps header (min={MIN_HEADER_SIZE})"
        )

    index_size = count * ENTRY_RECORD_SIZE
    if index_offset > file_size or index_size > file_size - index_offset:
        raise CorruptArchiveError(
            f"DAT/CLS index table extends beyond file "
            f"(index_offset={index_offset}, index_size={index_size}, file_size={file_size})"
        )

    index_end = index_offset + index_size
    return count, index_offset, index_end


def _check_entry_bounds(
    idx: int,
    offset: int,
    size: int,
    file_size: int,
    index_offset: int,
    index_end: int,
) -> None:
    """Validate that an entry payload lies within the archive without overlapping metadata."""
    if offset > file_size or size > file_size - offset:
        raise CorruptArchiveError(
            f"DAT/CLS entry #{idx} extends beyond file "
            f"(offset={offset}, size={size}, file_size={file_size})"
        )
    if size > 0:
        if offset < MIN_HEADER_SIZE:
            raise CorruptArchiveError(
                f"DAT/CLS entry #{idx} offset {offset} overlaps header (min={MIN_HEADER_SIZE})"
            )
        if offset < index_end and offset + size > index_offset:
            raise CorruptArchiveError(
                f"DAT/CLS entry #{idx} payload [{offset}, {offset + size}) "
                f"overlaps index table [{index_offset}, {index_end})"
            )


def _read_entries(reader: BinaryReader) -> list[Entry]:
    """Parse and strictly validate the DAT/CLS index table."""
    file_size = reader.length
    count, index_offset, index_end = _read_header(reader)

    reader.seek(index_offset)
    raw_index = reader.read_exact(count * ENTRY_RECORD_SIZE)

    raw_records: list[tuple[str, int, int]] = []
    for idx, (raw_name, _unk0, offset, size, _reserved) in enumerate(
        struct.iter_unpack("<40sIII12s", raw_index)
    ):
        name_bytes = raw_name.split(b"\x00", 1)[0]
        if not name_bytes:
            raise CorruptArchiveError(f"DAT/CLS entry #{idx} has an empty name")
        _check_entry_bounds(idx, offset, size, file_size, index_offset, index_end)
        name = name_bytes.decode("cp932", errors="replace").replace("\\", "/")
        raw_records.append((name, offset, size))

    entries: list[Entry] = []
    for name, offset, size in raw_records:
        entries.append(
            Entry(
                name=name,
                size=size,
                packed_size=None,
                offset=offset,
                type=_detect_type(reader, offset, size, name),
            )
        )
    return entries


@register_format
class LambdaDatClsFormat(NativeFormat):
    """Lambda engine DAT/CLS resource archive decoder and creator."""

    tag: ClassVar[str] = "DAT/CLS"
    description: ClassVar[str] = "Lambda engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("dat",)
    aliases: ClassVar[tuple[str, ...]] = ("LAMBDA/CLS",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for CLS_FILELINK magic, sane count, bounded index, and valid first entry."""
        if reader.length < MIN_HEADER_SIZE:
            return False
        try:
            _count, index_offset, index_end = _read_header(reader)
            reader.seek(index_offset)
            raw_name, _unk0, offset, size, _reserved = struct.unpack(
                "<40sIII12s", reader.read_exact(ENTRY_RECORD_SIZE)
            )
            if not raw_name.split(b"\x00", 1)[0]:
                return False
            _check_entry_bounds(0, offset, size, reader.length, index_offset, index_end)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the DAT/CLS archive directory and return metadata and entries."""
        entries = _read_entries(reader)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract raw uncompressed entry bytes with strict bounds checks."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")
        if entry.size == 0:
            return b""
        if (
            entry.offset < 0
            or entry.offset > reader.length
            or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond DAT/CLS archive bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )
        reader.seek(entry.offset)
        return reader.read_exact(entry.size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new uncompressed DAT/CLS archive."""
        count = len(files)
        if count <= 0 or count >= MAX_CLS_ENTRIES:
            raise ValueError(
                f"DAT/CLS entry count must be between 1 and {MAX_CLS_ENTRIES - 1}"
            )

        encoded_items: list[tuple[bytes, bytes]] = []
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name or "\x00" in clean_name:
                raise ValueError(f"Invalid DAT/CLS entry name: {clean_name!r}")
            try:
                raw_name = clean_name.encode("cp932")
            except UnicodeEncodeError as exc:
                raise ValueError(
                    f"DAT/CLS entry name is not encodable as cp932: {clean_name!r}"
                ) from exc
            if len(raw_name) > NAME_FIELD_SIZE:
                raise ValueError(
                    f"DAT/CLS entry name exceeds {NAME_FIELD_SIZE} bytes in cp932: {clean_name!r}"
                )
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > UINT32_MAX:
                raise ValueError(
                    f"DAT/CLS entry '{clean_name}' exceeds uint32 size limit"
                )
            encoded_items.append((raw_name.ljust(NAME_FIELD_SIZE, b"\x00"), payload))

        index_offset = DEFAULT_HEADER_SIZE
        data_start = index_offset + count * ENTRY_RECORD_SIZE
        if data_start > UINT32_MAX:
            raise ValueError("DAT/CLS index table exceeds uint32 offset limit")

        index = bytearray()
        cursor = data_start
        for padded_name, payload in encoded_items:
            size = len(payload)
            if cursor > UINT32_MAX or size > UINT32_MAX - cursor:
                raise ValueError("DAT/CLS archive exceeds uint32 offset limit")
            index += struct.pack("<40sIII12s", padded_name, 0, cursor, size, b"\x00" * 12)
            cursor += size

        header = struct.pack(
            "<4s8sIiII",
            CLS_MAGIC,
            FILELINK_MAGIC,
            0,
            count,
            0,
            index_offset,
        ).ljust(DEFAULT_HEADER_SIZE, b"\x00")

        output.seek(0)
        output.write(header)
        output.write(index)
        for _padded_name, payload in encoded_items:
            output.write(payload)
