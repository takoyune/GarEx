"""RealLive engine OVK/NWK (.ovk, .nwk) audio archive decoder (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/RealLive/ArcOVK.cs
- Specification: docs/formats/OVK.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

HEADER_SIZE = 4
OVK_ENTRY_SIZE = 0x10
NWK_ENTRY_SIZE = 0x0C
MAX_OVK_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)

_VARIANT_MAP: dict[str, tuple[int, str, str]] = {
    ".ovk": (OVK_ENTRY_SIZE, "ogg", "<IIII"),
    ".nwk": (NWK_ENTRY_SIZE, "nwa", "<III"),
}


def _resolve_variant(name: str | None) -> tuple[int, str, str] | None:
    """Resolve (entry_size, entry_ext, struct_fmt) from an archive filename or path."""
    if not name:
        return None
    suffix = Path(name).suffix.lower()
    return _VARIANT_MAP.get(suffix)


def _read_index(
    reader: BinaryReader,
    entry_size: int,
    struct_fmt: str,
) -> list[tuple[int, int, int]]:
    """Read and strictly validate the OVK/NWK directory table.

    Returns a list of (size, offset, entry_id) tuples.
    Raises CorruptArchiveError on any invalid count, table size, or entry placement.
    """
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"OVK/NWK archive header truncated (size={file_size})")

    reader.seek(0)
    count = reader.read_i32_le()
    if count <= 0 or count >= MAX_OVK_ENTRIES:
        raise CorruptArchiveError(f"Invalid OVK/NWK entry count: {count}")

    table_size = count * entry_size
    data_offset = HEADER_SIZE + table_size
    if data_offset >= file_size:
        raise CorruptArchiveError(
            f"OVK/NWK index table extends beyond file (data_offset={data_offset}, file_size={file_size})"
        )

    raw_table = reader.read_exact(table_size)
    records: list[tuple[int, int, int]] = []
    for unpacked in struct.iter_unpack(struct_fmt, raw_table):
        size, offset, entry_id = unpacked[0], unpacked[1], unpacked[2]
        if offset < data_offset:
            raise CorruptArchiveError(
                f"OVK/NWK entry id={entry_id} offset {offset} overlaps index table (data_offset={data_offset})"
            )
        if offset + size > file_size:
            raise CorruptArchiveError(
                f"OVK/NWK entry id={entry_id} extends beyond file (offset={offset}, size={size}, file_size={file_size})"
            )
        records.append((size, offset, entry_id))

    return records


@register_format
class OvkFormat(NativeFormat):
    """RealLive engine OVK/NWK audio archive decoder."""

    tag: ClassVar[str] = "OVK"
    description: ClassVar[str] = "RealLive engine audio archive"
    extensions: ClassVar[tuple[str, ...]] = ("ovk", "nwk")
    aliases: ClassVar[tuple[str, ...]] = ("OVK/NWK", "REALLIVE/OVK")
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe by extension (.ovk/.nwk) and exact index/placement validation."""
        source_name = reader.stream_name or reader.name
        variant = _resolve_variant(source_name)
        if variant is None:
            return False

        entry_size, _entry_ext, struct_fmt = variant
        try:
            _read_index(reader, entry_size, struct_fmt)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all audio entries in the OVK or NWK archive."""
        variant = _resolve_variant(str(path))
        if variant is None:
            raise CorruptArchiveError(f"Unsupported OVK/NWK extension for '{path.name}'")

        entry_size, entry_ext, struct_fmt = variant
        records = _read_index(reader, entry_size, struct_fmt)
        base_name = path.stem

        entries = [
            Entry(
                name=f"{base_name}#{entry_id:05d}.{entry_ext}",
                size=size,
                packed_size=None,
                offset=offset,
                type="audio",
            )
            for size, offset, entry_id in records
        ]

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
                f"Entry '{entry.name}' extends beyond archive bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )

        reader.seek(entry.offset)
        return reader.read_exact(entry.size)
