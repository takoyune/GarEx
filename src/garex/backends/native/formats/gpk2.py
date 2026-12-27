"""GPK2 resource archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Gpk2/ArcGPK2.cs
- Specification: docs/formats/GPK2.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

GPK2_MAGIC = b"GPK2"
HEADER_SIZE = 8
ENTRY_RECORD_SIZE = 0x88
MAX_NAME_BYTES = 0x80
MAX_GPK2_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)
MAX_U32 = 0xFFFFFFFF

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "gif", "webp"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "flac", "wma"})
_SCRIPT_EXTS = frozenset({"txt", "scr", "ks", "scn", "lua", "xml", "json", "ini"})


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


def _decode_name(raw: bytes) -> str:
    null_pos = raw.find(b"\x00")
    if null_pos != -1:
        raw = raw[:null_pos]
    return raw.decode("cp932", errors="replace").replace("\\", "/")


def _read_index(reader: BinaryReader) -> list[tuple[str, int, int]]:
    """Read and strictly validate the GPK2 header and index table."""
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"GPK2 archive header truncated (size={file_size})")

    reader.seek(0)
    magic = reader.read_exact(4)
    if magic != GPK2_MAGIC:
        raise CorruptArchiveError(f"Invalid GPK2 magic: {magic!r}")

    index_offset = reader.read_u32_le()
    if index_offset < HEADER_SIZE or index_offset >= file_size:
        raise CorruptArchiveError(
            f"GPK2 index offset out of bounds (index_offset={index_offset}, file_size={file_size})"
        )
    if index_offset + 4 > file_size:
        raise CorruptArchiveError(
            f"GPK2 entry count truncated (index_offset={index_offset}, file_size={file_size})"
        )

    reader.seek(index_offset)
    count = reader.read_i32_le()
    if count <= 0 or count >= MAX_GPK2_ENTRIES:
        raise CorruptArchiveError(f"Invalid GPK2 entry count: {count}")

    entries_start = index_offset + 4
    index_size = count * ENTRY_RECORD_SIZE
    if entries_start + index_size > file_size:
        raise CorruptArchiveError(
            f"GPK2 index table extends beyond file "
            f"(entries_start={entries_start}, index_size={index_size}, file_size={file_size})"
        )

    raw_index = reader.read_exact(index_size)
    records: list[tuple[str, int, int]] = []
    for i in range(count):
        base = i * ENTRY_RECORD_SIZE
        offset, size = struct.unpack_from("<II", raw_index, base)
        raw_name = raw_index[base + 8 : base + ENTRY_RECORD_SIZE]
        name = _decode_name(raw_name)

        if size > 0 and offset < HEADER_SIZE:
            raise CorruptArchiveError(
                f"GPK2 entry '{name}' offset {offset} overlaps header (header_size={HEADER_SIZE})"
            )
        if offset + size > file_size:
            raise CorruptArchiveError(
                f"GPK2 entry '{name}' extends beyond file "
                f"(offset={offset}, size={size}, file_size={file_size})"
            )
        records.append((name, offset, size))

    return records


@register_format
class Gpk2Format(NativeFormat):
    """GPK2 resource archive decoder and creator."""

    tag: ClassVar[str] = "GPK2"
    description: ClassVar[str] = "GPK2 resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("gpk2",)
    aliases: ClassVar[tuple[str, ...]] = ("GPK2/ARC",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for GPK2 magic, valid index offset, sane count, and in-bounds index table."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            reader.seek(0)
            if reader.read_exact(4) != GPK2_MAGIC:
                return False
            index_offset = reader.read_u32_le()
            if index_offset < HEADER_SIZE or index_offset + 4 > reader.length:
                return False
            reader.seek(index_offset)
            count = reader.read_i32_le()
            if count <= 0 or count >= MAX_GPK2_ENTRIES:
                return False
            entries_end = index_offset + 4 + count * ENTRY_RECORD_SIZE
            return entries_end <= reader.length
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the GPK2 index table and return archive metadata and entries."""
        records = _read_index(reader)
        entries = [
            Entry(
                name=name,
                size=size,
                packed_size=None,
                offset=offset,
                type=_detect_type(name),
            )
            for name, offset, size in records
        ]

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read raw uncompressed entry bytes with strict bounds checks."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")
        if entry.size == 0:
            return b""
        if entry.offset < HEADER_SIZE or entry.offset + entry.size > reader.length:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond GPK2 archive bounds "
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
        """Create a new uncompressed GPK2 archive."""
        if not files:
            raise ValueError("GPK2 archive requires at least one entry")
        if len(files) >= MAX_GPK2_ENTRIES:
            raise ValueError(f"GPK2 entry count {len(files)} exceeds maximum {MAX_GPK2_ENTRIES - 1}")

        encoded_entries: list[tuple[bytes, Path]] = []
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            raw_name = clean_name.encode("cp932", errors="replace")
            if len(raw_name) > MAX_NAME_BYTES:
                raise ValueError(
                    f"GPK2 entry name '{clean_name}' exceeds {MAX_NAME_BYTES} bytes in CP932"
                )
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            encoded_entries.append((raw_name, full_path))

        output.seek(0)
        output.write(b"\x00" * HEADER_SIZE)

        records: list[tuple[int, int, bytes]] = []
        for raw_name, full_path in encoded_entries:
            content = full_path.read_bytes()
            offset = output.tell()
            size = len(content)
            if offset > MAX_U32 or size > MAX_U32 or offset + size > MAX_U32:
                raise ValueError("GPK2 archive exceeds 32-bit offset/size limit")
            output.write(content)
            name_field = raw_name + b"\x00" * (MAX_NAME_BYTES - len(raw_name))
            records.append((offset, size, name_field))

        index_offset = output.tell()
        if index_offset > MAX_U32:
            raise ValueError("GPK2 index offset exceeds 32-bit limit")

        output.write(struct.pack("<i", len(records)))
        for offset, size, name_field in records:
            output.write(struct.pack("<II", offset, size))
            output.write(name_field)

        output.seek(0)
        output.write(struct.pack("<4sI", GPK2_MAGIC, index_offset))
