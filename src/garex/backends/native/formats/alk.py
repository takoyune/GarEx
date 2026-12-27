"""AliceSoft System 4 ALK (.alk) archive decoder (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/AliceSoft/ArcALK.cs
- Specification: docs/formats/ALK.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

ALK_MAGIC = b"ALK0"
HEADER_SIZE = 8
ENTRY_RECORD_SIZE = 8
MAX_ALK_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)


def _read_index(reader: BinaryReader) -> list[tuple[int, int, int]]:
    """Read and strictly validate the ALK0 header and index table.

    Returns a list of ``(slot_index, offset, size)`` tuples for non-empty slots.
    Raises ``CorruptArchiveError`` on any invalid magic, count, or entry bounds.
    """
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"ALK archive header truncated (size={file_size})")

    reader.seek(0)
    magic = reader.read_exact(4)
    if magic != ALK_MAGIC:
        raise CorruptArchiveError(f"Invalid ALK magic: {magic!r}")

    count = reader.read_i32_le()
    if count <= 0 or count >= MAX_ALK_ENTRIES:
        raise CorruptArchiveError(f"Invalid ALK entry count: {count}")

    index_size = count * ENTRY_RECORD_SIZE
    data_start = HEADER_SIZE + index_size
    if data_start > file_size:
        raise CorruptArchiveError(
            f"ALK index table extends beyond file (data_start={data_start}, file_size={file_size})"
        )

    raw_index = reader.read_exact(index_size)
    records: list[tuple[int, int, int]] = []
    for slot_index, (offset, size) in enumerate(struct.iter_unpack("<II", raw_index)):
        if size == 0:
            continue
        if offset < data_start:
            raise CorruptArchiveError(
                f"ALK entry #{slot_index:04d} offset {offset} overlaps index table (data_start={data_start})"
            )
        if offset + size > file_size:
            raise CorruptArchiveError(
                f"ALK entry #{slot_index:04d} extends beyond file "
                f"(offset={offset}, size={size}, file_size={file_size})"
            )
        records.append((slot_index, offset, size))

    return records


@register_format
class AliceSoftAlkFormat(NativeFormat):
    """AliceSoft System 4 ALK archive decoder."""

    tag: ClassVar[str] = "ALK"
    description: ClassVar[str] = "AliceSoft System 4 resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("alk",)
    aliases: ClassVar[tuple[str, ...]] = ("ALICESOFT/ALK", "ALK0")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for ALK0 magic, sane count, and in-bounds index table."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            reader.seek(0)
            if reader.read_exact(4) != ALK_MAGIC:
                return False
            count = reader.read_i32_le()
            if count <= 0 or count >= MAX_ALK_ENTRIES:
                return False
            data_start = HEADER_SIZE + count * ENTRY_RECORD_SIZE
            return data_start <= reader.length
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the ALK0 index table and return archive metadata and entries."""
        records = _read_index(reader)
        base_name = path.stem

        entries = [
            Entry(
                name=f"{base_name}#{slot_index:04d}",
                size=size,
                packed_size=None,
                offset=offset,
                type="unknown",
            )
            for slot_index, offset, size in records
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
        if entry.offset < 0 or entry.offset + entry.size > reader.length:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond archive bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )

        reader.seek(entry.offset)
        return reader.read_exact(entry.size)
