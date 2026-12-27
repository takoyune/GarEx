"""ads engine 060/POG audio archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Ads/ArcPOG.cs
- Specification: docs/formats/060_POG.md
"""

from __future__ import annotations

import struct
from pathlib import Path, PurePosixPath
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

POG_MAGIC = b"POG\x00"
HEADER_SIZE = 0x10
OFFSET_RECORD_SIZE = 4
NAMES_HEADER_SIZE = 4
NAME_RECORD_HEADER_SIZE = 8
MAX_POG_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)
MAX_UINT32 = 0xFFFFFFFF


def _normalize_entry_name(rel_path: str) -> str:
    """Normalize a relative archive entry path and reject traversal/absolute paths."""
    normalized = rel_path.replace("\\", "/")
    pure = PurePosixPath(normalized)
    if not normalized or pure.is_absolute() or ".." in pure.parts:
        raise ValueError(f"Invalid or unsafe archive entry path: {rel_path!r}")
    name = pure.as_posix()
    if not name or name == ".":
        raise ValueError(f"Invalid empty archive entry path: {rel_path!r}")
    return name


def _parse_pog(reader: BinaryReader) -> list[Entry]:
    """Parse and strictly validate a 060/POG archive header, offset table, and names table.

    Raises ``CorruptArchiveError`` on any truncated section, invalid magic/count,
    overlapping offset, or malformed name record.
    """
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"060/POG header truncated (size={file_size})")

    reader.seek(0)
    magic = reader.read_exact(4)
    if magic != POG_MAGIC:
        raise CorruptArchiveError(f"Invalid 060/POG magic: {magic!r}")

    names_offset = reader.read_u32_le()
    count = reader.read_i32_le()
    _reserved = reader.read_u32_le()

    if count <= 0 or count >= MAX_POG_ENTRIES:
        raise CorruptArchiveError(f"Invalid 060/POG entry count: {count}")

    offsets_count = count + 1
    offsets_size = offsets_count * OFFSET_RECORD_SIZE
    offsets_end = HEADER_SIZE + offsets_size
    if offsets_end > file_size:
        raise CorruptArchiveError(
            f"060/POG offset table extends beyond file (offsets_end={offsets_end}, file_size={file_size})"
        )

    if names_offset < offsets_end or names_offset + NAMES_HEADER_SIZE > file_size:
        raise CorruptArchiveError(
            f"060/POG names_offset out of bounds "
            f"(names_offset={names_offset}, offsets_end={offsets_end}, file_size={file_size})"
        )

    raw_offsets = reader.read_exact(offsets_size)
    offsets = struct.unpack(f"<{offsets_count}I", raw_offsets)

    spans: list[tuple[int, int]] = []
    for i in range(count):
        offset = offsets[i]
        next_offset = offsets[i + 1]
        if next_offset < offset:
            raise CorruptArchiveError(
                f"060/POG entry #{i} has negative size (offset={offset}, next_offset={next_offset})"
            )
        size = next_offset - offset
        if offset < offsets_end:
            raise CorruptArchiveError(
                f"060/POG entry #{i} offset {offset} overlaps offset table (offsets_end={offsets_end})"
            )
        if offset + size > file_size:
            raise CorruptArchiveError(
                f"060/POG entry #{i} extends beyond file "
                f"(offset={offset}, size={size}, file_size={file_size})"
            )
        spans.append((offset, size))

    names: list[str] = [""] * count
    reader.seek(names_offset)
    _names_header = reader.read_i32_le()

    while reader.tell() < file_size:
        remaining = file_size - reader.tell()
        if remaining < NAME_RECORD_HEADER_SIZE:
            raise CorruptArchiveError(
                f"060/POG name record header truncated at offset {reader.tell()} "
                f"(remaining={remaining})"
            )
        record_length = reader.read_i32_le()
        index = reader.read_i32_le()
        if record_length < 4:
            raise CorruptArchiveError(
                f"060/POG name record length {record_length} is smaller than 4"
            )
        if index < 0 or index >= count:
            raise CorruptArchiveError(
                f"060/POG name record index {index} out of range (count={count})"
            )
        name_len = record_length - 4
        if name_len > file_size - reader.tell():
            raise CorruptArchiveError(
                f"060/POG name record for index {index} extends beyond file "
                f"(name_len={name_len}, remaining={file_size - reader.tell()})"
            )
        raw_name = reader.read_exact(name_len)
        names[index] = raw_name.split(b"\x00", 1)[0].decode("cp932", errors="replace")

    entries: list[Entry] = []
    for i, (offset, size) in enumerate(spans):
        entry_name = names[i] if names[i] else f"entry_{i:04d}"
        entries.append(
            Entry(
                name=entry_name,
                size=size,
                packed_size=None,
                offset=offset,
                type="audio",
            )
        )
    return entries


@register_format
class PogFormat(NativeFormat):
    """ads engine 060/POG audio archive decoder and creator."""

    tag: ClassVar[str] = "060/POG"
    description: ClassVar[str] = "ads engine audio archive"
    extensions: ClassVar[tuple[str, ...]] = ("pog",)
    aliases: ClassVar[tuple[str, ...]] = ("POG", "ADS/POG")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for 'POG\\x00' magic, sane count, and in-bounds table offsets."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            reader.seek(0)
            if reader.read_exact(4) != POG_MAGIC:
                return False
            names_offset = reader.read_u32_le()
            count = reader.read_i32_le()
            if count <= 0 or count >= MAX_POG_ENTRIES:
                return False
            offsets_end = HEADER_SIZE + (count + 1) * OFFSET_RECORD_SIZE
            if offsets_end > reader.length:
                return False
            if names_offset < offsets_end or names_offset + NAMES_HEADER_SIZE > reader.length:
                return False
            first_offset = reader.read_u32_le()  # unused reserved field at 0x0C
            _ = first_offset
            data_first = reader.read_u32_le()
            return offsets_end <= data_first <= reader.length
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all audio entries in the 060/POG archive."""
        entries = _parse_pog(reader)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract a raw uncompressed audio entry payload."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")
        if entry.size == 0:
            return b""
        if entry.offset < 0 or entry.offset + entry.size > reader.length:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond 060/POG archive bounds "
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
        """Create a new 060/POG audio archive from the given files."""
        count = len(files)
        if count <= 0 or count >= MAX_POG_ENTRIES:
            raise ValueError(
                f"060/POG entry count must be in 1..{MAX_POG_ENTRIES - 1}, got {count}"
            )

        items: list[tuple[bytes, bytes]] = []
        for rel_path in files:
            entry_name = _normalize_entry_name(rel_path)
            raw_name = entry_name.encode("cp932") + b"\x00"
            if 4 + len(raw_name) > 0x7FFFFFFF:
                raise ValueError(f"Entry name '{entry_name}' exceeds maximum record length")

            full_path = (base_dir / rel_path) if base_dir is not None else Path(rel_path)
            payload = full_path.read_bytes()
            items.append((raw_name, payload))

        data_start = HEADER_SIZE + (count + 1) * OFFSET_RECORD_SIZE
        offsets: list[int] = []
        cursor = data_start
        for _raw_name, payload in items:
            if cursor > MAX_UINT32:
                raise ValueError("060/POG archive exceeds uint32 offset limit")
            offsets.append(cursor)
            cursor += len(payload)

        if cursor > MAX_UINT32:
            raise ValueError("060/POG archive exceeds uint32 offset limit")
        offsets.append(cursor)
        names_offset = cursor

        header = struct.pack("<4sIiI", POG_MAGIC, names_offset, count, 0)
        offset_table = struct.pack(f"<{count + 1}I", *offsets)

        output.write(header)
        output.write(offset_table)
        for _raw_name, payload in items:
            output.write(payload)

        output.write(struct.pack("<i", count))
        for index, (raw_name, _payload) in enumerate(items):
            record_length = 4 + len(raw_name)
            output.write(struct.pack("<ii", record_length, index))
            output.write(raw_name)
