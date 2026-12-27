"""CIRCUS PCK archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Circus/ArcPCK.cs
- Specification: docs/formats/CIRCUS_PCK.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry


def _get_entry_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("crx", "bmp", "png", "jpg", "jpeg"):
        return "image"
    if ext in ("wav", "ogg", "mp3"):
        return "audio"
    if ext in ("txt", "mes", "dat"):
        return "script"
    return "unknown"


@register_format
class CircusPckFormat(NativeFormat):
    """CIRCUS PCK archive decoder and creator."""

    tag: ClassVar[str] = "PCK/CIRCUS"
    description: ClassVar[str] = "Circus resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("pck", "dat")
    aliases: ClassVar[tuple[str, ...]] = ("PCK",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for Circus PCK archive structure."""
        if reader.length < 0x4C:
            return False
        try:
            reader.seek(0)
            count = reader.read_i32()
            if count <= 0 or count > 500000:
                return False
            index_size = count * 0x48 + 4
            first_offset = reader.read_u32()
            if first_offset < index_size or first_offset >= reader.length:
                return False

            index_offset = 4 + count * 8
            if index_offset + count * 0x40 > reader.length:
                return False

            reader.seek(index_offset + 0x38)
            table2_first_offset = reader.read_u32()
            return first_offset == table2_first_offset
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse directory index of Circus PCK archive."""
        reader.seek(0)
        count = reader.read_i32()
        if count <= 0 or count > 500000:
            raise CorruptArchiveError(f"Invalid entry count in Circus PCK '{path.name}'")

        index_size = count * 0x48 + 4
        first_offset = reader.read_u32()
        if first_offset < index_size or first_offset >= reader.length:
            raise CorruptArchiveError(f"Invalid first offset in Circus PCK '{path.name}'")

        index_offset = 4 + count * 8
        if index_offset + count * 0x40 > reader.length:
            raise CorruptArchiveError(f"Directory index exceeds file length in Circus PCK '{path.name}'")

        reader.seek(index_offset + 0x38)
        if first_offset != reader.read_u32():
            raise CorruptArchiveError(f"Index mismatch between lookup tables in Circus PCK '{path.name}'")

        reader.seek(index_offset)
        entries: list[Entry] = []
        for _ in range(count):
            name_raw = reader.read_bytes(0x38)
            null_idx = name_raw.find(b"\x00")
            if null_idx != -1:
                name_raw = name_raw[:null_idx]
            if not name_raw:
                raise CorruptArchiveError(f"Empty filename entry in Circus PCK '{path.name}'")

            try:
                name = name_raw.decode("cp932")
            except UnicodeDecodeError:
                name = name_raw.decode("utf-8", errors="replace")

            offset = reader.read_u32()
            size = reader.read_u32()

            if offset + size > reader.length:
                raise CorruptArchiveError(f"Entry '{name}' extends beyond file length in Circus PCK '{path.name}'")

            entries.append(
                Entry(
                    name=name,
                    size=size,
                    packed_size=None,
                    offset=offset,
                    type=_get_entry_type(name),
                )
            )

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract uncompressed entry bytes from Circus PCK archive."""
        reader.seek(entry.offset)
        return reader.read_bytes(entry.size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new Circus PCK archive."""
        count = len(files)
        index_size = 4 + count * 0x48
        first_offset = max(0x800, (index_size + 0x7FF) & ~0x7FF)

        entries_data: list[tuple[str, bytes, int, int, bytes]] = []
        curr_offset = first_offset
        for rel_path in files:
            norm_name = rel_path.replace("/", "\\").lstrip("\\")
            try:
                name_bytes = norm_name.encode("cp932")
            except UnicodeEncodeError:
                name_bytes = norm_name.encode("utf-8")

            if len(name_bytes) > 55:
                raise ValueError(f"Filename too long for Circus PCK format (max 55 bytes): '{rel_path}'")

            full_path = (Path(base_dir) / rel_path) if base_dir else Path(rel_path)
            raw_data = full_path.read_bytes()
            size = len(raw_data)

            entries_data.append((norm_name, name_bytes, curr_offset, size, raw_data))
            curr_offset += size

        output.seek(0)
        output.write(struct.pack("<i", count))

        # Table 1: offset (4 bytes), size (4 bytes)
        for _, _, off, sz, _ in entries_data:
            output.write(struct.pack("<II", off, sz))

        # Table 2: name (56 bytes), offset (4 bytes), size (4 bytes)
        for _, name_bytes, off, sz, _ in entries_data:
            output.write(name_bytes.ljust(56, b"\x00"))
            output.write(struct.pack("<II", off, sz))

        # Pad to first_offset
        curr_pos = output.tell()
        if curr_pos < first_offset:
            output.write(b"\x00" * (first_offset - curr_pos))

        # Write payloads
        for _, _, _, _, raw_data in entries_data:
            output.write(raw_data)

