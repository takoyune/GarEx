"""Taskforce engine DAT/TASKFORCE (.dat) archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Taskforce/ArcDAT.cs
- Specification: docs/formats/DAT_TASKFORCE.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE, BinaryReader
from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

TSKF_MAGIC = b"tskf"
ORCE_SUBMAGIC = b"orce"

HEADER_SIZE = 0x0C
NAME_FIELD_SIZE = 0x100
ENTRY_RECORD_SIZE = 0x10C
MAX_TSKF_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)
UINT32_MAX = 0xFFFFFFFF

_CACHE_INDEX_END_KEY = "dat_taskforce_index_end"

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp", "tex"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "flac", "opus", "m4a", "wma"})
_SCRIPT_EXTS = frozenset({"txt", "scr", "ks", "xml", "json", "csv", "ini", "lua"})


def _detect_type(name: str) -> str:
    """Detect entry type from filename extension."""
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


def _read_header(reader: BinaryReader) -> tuple[int, int]:
    """Read and validate the DAT/TASKFORCE header.

    Returns ``(count, index_end)``.
    Raises ``CorruptArchiveError`` on any invalid magic, count, or bounds.
    """
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"DAT/TASKFORCE archive header truncated (size={file_size})")

    reader.seek(0)
    magic, sub_magic, count = struct.unpack("<4s4si", reader.read_exact(HEADER_SIZE))
    if magic != TSKF_MAGIC:
        raise CorruptArchiveError(f"Invalid DAT/TASKFORCE magic: {magic!r}")
    if sub_magic != ORCE_SUBMAGIC:
        raise CorruptArchiveError(f"Invalid DAT/TASKFORCE sub-magic: {sub_magic!r}")
    if count <= 0 or count >= MAX_TSKF_ENTRIES:
        raise CorruptArchiveError(f"Invalid DAT/TASKFORCE entry count: {count}")

    index_size = count * ENTRY_RECORD_SIZE
    if index_size > file_size - HEADER_SIZE:
        raise CorruptArchiveError(
            f"DAT/TASKFORCE index table extends beyond file "
            f"(index_size={index_size}, file_size={file_size})"
        )

    return count, HEADER_SIZE + index_size


def _check_entry_bounds(
    idx: int,
    offset: int,
    packed_size: int,
    file_size: int,
    index_end: int,
) -> None:
    """Validate that an entry's stored payload lies within file bounds past the index."""
    if offset < 0 or packed_size < 0:
        raise CorruptArchiveError(
            f"DAT/TASKFORCE entry #{idx} has negative bounds "
            f"(offset={offset}, packed_size={packed_size})"
        )
    if offset > file_size or packed_size > file_size - offset:
        raise CorruptArchiveError(
            f"DAT/TASKFORCE entry #{idx} extends beyond file "
            f"(offset={offset}, packed_size={packed_size}, file_size={file_size})"
        )
    if packed_size > 0 and offset < index_end:
        raise CorruptArchiveError(
            f"DAT/TASKFORCE entry #{idx} offset {offset} overlaps header/index "
            f"(index_end={index_end})"
        )


def _read_entries(reader: BinaryReader) -> list[Entry]:
    """Parse and strictly validate the DAT/TASKFORCE index table."""
    file_size = reader.length
    count, index_end = _read_header(reader)

    reader.seek(HEADER_SIZE)
    raw_index = reader.read_exact(count * ENTRY_RECORD_SIZE)

    entries: list[Entry] = []
    for idx, (raw_name, offset, unpacked_size, packed_size) in enumerate(
        struct.iter_unpack("<256sIII", raw_index)
    ):
        name_bytes = raw_name.split(b"\x00", 1)[0]
        if not name_bytes:
            raise CorruptArchiveError(f"DAT/TASKFORCE entry #{idx} has an empty name")
        _check_entry_bounds(idx, offset, packed_size, file_size, index_end)
        name = name_bytes.decode("cp932", errors="replace").replace("\\", "/")
        is_packed = unpacked_size != packed_size
        entries.append(
            Entry(
                name=name,
                size=unpacked_size,
                packed_size=packed_size if is_packed else None,
                offset=offset,
                type=_detect_type(name),
            )
        )

    reader.cache[_CACHE_INDEX_END_KEY] = index_end
    return entries


@register_format
class TaskforceDatFormat(NativeFormat):
    """Taskforce engine DAT/TASKFORCE resource archive decoder and creator."""

    tag: ClassVar[str] = "DAT/TASKFORCE"
    description: ClassVar[str] = "Taskforce engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("dat",)
    aliases: ClassVar[tuple[str, ...]] = ("TASKFORCE", "TSKF")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for 'tskforce' magic, sane count, bounded index, and valid first entry."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            _count, index_end = _read_header(reader)
            reader.seek(HEADER_SIZE)
            raw_name, offset, _unpacked_size, packed_size = struct.unpack(
                "<256sIII", reader.read_exact(ENTRY_RECORD_SIZE)
            )
            if not raw_name.split(b"\x00", 1)[0]:
                return False
            _check_entry_bounds(0, offset, packed_size, reader.length, index_end)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the DAT/TASKFORCE archive directory and return metadata and entries."""
        entries = _read_entries(reader)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract raw or LZSS-decompressed entry bytes with strict bounds checks."""
        if entry.size < 0 or entry.offset < 0:
            raise CorruptArchiveError(
                f"Invalid negative bounds for DAT/TASKFORCE entry '{entry.name}' "
                f"(offset={entry.offset}, size={entry.size})"
            )

        index_end = reader.cache.get(_CACHE_INDEX_END_KEY)

        if entry.packed_size is None:
            if entry.size == 0:
                return b""
            if entry.offset > reader.length or entry.size > reader.length - entry.offset:
                raise CorruptArchiveError(
                    f"Entry '{entry.name}' extends beyond DAT/TASKFORCE archive bounds "
                    f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
                )
            if isinstance(index_end, int) and entry.offset < index_end:
                raise CorruptArchiveError(
                    f"Entry '{entry.name}' offset {entry.offset} overlaps header/index "
                    f"(index_end={index_end})"
                )
            reader.seek(entry.offset)
            return reader.read_exact(entry.size)

        if entry.packed_size < 0:
            raise CorruptArchiveError(
                f"Negative packed_size {entry.packed_size} for entry '{entry.name}'"
            )
        if entry.offset > reader.length or entry.packed_size > reader.length - entry.offset:
            raise CorruptArchiveError(
                f"Packed entry '{entry.name}' extends beyond DAT/TASKFORCE archive bounds "
                f"(offset={entry.offset}, packed_size={entry.packed_size}, file_size={reader.length})"
            )
        if entry.packed_size > 0 and isinstance(index_end, int) and entry.offset < index_end:
            raise CorruptArchiveError(
                f"Packed entry '{entry.name}' offset {entry.offset} overlaps header/index "
                f"(index_end={index_end})"
            )
        if entry.size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"DAT/TASKFORCE entry '{entry.name}' unpacked_size {entry.size} exceeds limit "
                f"({DEFAULT_MAX_DECOMPRESS_SIZE} bytes)"
            )

        reader.seek(entry.offset)
        compressed = reader.read_exact(entry.packed_size)
        decompressed = decompress_lzss(
            compressed,
            entry.size,
            frame_size=0x1000,
            frame_init_pos=0xFEE,
            frame_fill=0,
            max_size=DEFAULT_MAX_DECOMPRESS_SIZE,
        )
        if len(decompressed) != entry.size:
            raise CorruptArchiveError(
                f"DAT/TASKFORCE LZSS stream truncated for entry '{entry.name}': "
                f"got {len(decompressed)} bytes, expected {entry.size}"
            )
        return decompressed

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new uncompressed DAT/TASKFORCE archive."""
        count = len(files)
        if count <= 0 or count >= MAX_TSKF_ENTRIES:
            raise ValueError(
                f"DAT/TASKFORCE entry count must be between 1 and {MAX_TSKF_ENTRIES - 1}"
            )

        encoded_items: list[tuple[bytes, bytes]] = []
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name or "\x00" in clean_name:
                raise ValueError(f"Invalid DAT/TASKFORCE entry name: {clean_name!r}")
            try:
                raw_name = clean_name.encode("cp932")
            except UnicodeEncodeError as exc:
                raise ValueError(
                    f"DAT/TASKFORCE entry name is not encodable as cp932: {clean_name!r}"
                ) from exc
            if len(raw_name) > NAME_FIELD_SIZE:
                raise ValueError(
                    f"DAT/TASKFORCE entry name exceeds {NAME_FIELD_SIZE} bytes in cp932: "
                    f"{clean_name!r}"
                )
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > UINT32_MAX:
                raise ValueError(
                    f"DAT/TASKFORCE entry '{clean_name}' exceeds uint32 size limit"
                )
            encoded_items.append((raw_name.ljust(NAME_FIELD_SIZE, b"\x00"), payload))

        data_start = HEADER_SIZE + count * ENTRY_RECORD_SIZE
        if data_start > UINT32_MAX:
            raise ValueError("DAT/TASKFORCE index table exceeds uint32 offset limit")

        index = bytearray()
        cursor = data_start
        for padded_name, payload in encoded_items:
            size = len(payload)
            if cursor > UINT32_MAX or size > UINT32_MAX - cursor:
                raise ValueError("DAT/TASKFORCE archive exceeds uint32 offset limit")
            index += struct.pack("<256sIII", padded_name, cursor, size, size)
            cursor += size

        header = struct.pack("<4s4si", TSKF_MAGIC, ORCE_SUBMAGIC, count)

        output.seek(0)
        output.write(header)
        output.write(index)
        for _padded_name, payload in encoded_items:
            output.write(payload)
