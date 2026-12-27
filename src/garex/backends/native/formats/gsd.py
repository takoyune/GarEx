"""MicroVision GSD (.gsd) audio resource archive format implementation (Pure Python).

Reference:
- Upstream C# implementation: https://github.com/morkt/GARbro/blob/master/ArcFormats/MicroVision/ArcGSD.cs
- Specification: docs/formats/GSD.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_GSD_MAGIC = b"GSD\x00"
_HEADER_SIZE = 0x34
_BASE_OFFSET_POS = 0x08
_COUNT_POS = 0x1C
_INDEX_ENTRY_SIZE = 0x20
_MAX_ENTRY_COUNT = 0x40000
_MAX_UINT32 = 0xFFFFFFFF


@register_format
class GsdFormat(NativeFormat):
    """MicroVision audio resource archive (.gsd) identified by 'GSD\\0' magic."""

    tag: ClassVar[str] = "GSD"
    description: ClassVar[str] = "MicroVision audio resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("gsd",)
    aliases: ClassVar[tuple[str, ...]] = ("MICROVISION/GSD",)
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe stream for 'GSD\\0' magic and valid header/index bounds."""
        if reader.length < _HEADER_SIZE:
            return False

        try:
            reader.seek(0)
            if reader.read_exact(4) != _GSD_MAGIC:
                return False

            reader.seek(_BASE_OFFSET_POS)
            base_offset = reader.read_u32()

            reader.seek(_COUNT_POS)
            count = reader.read_i32()
            if count <= 0 or count > _MAX_ENTRY_COUNT:
                return False

            index_end = _HEADER_SIZE + count * _INDEX_ENTRY_SIZE
            if index_end > reader.length or base_offset > reader.length:
                return False

            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the GSD header and 32-byte index records."""
        if reader.length < _HEADER_SIZE:
            raise CorruptArchiveError(
                f"MicroVision GSD archive '{path.name}' is truncated ({reader.length} bytes)"
            )

        reader.seek(0)
        magic = reader.read_exact(4)
        if magic != _GSD_MAGIC:
            raise CorruptArchiveError(
                f"Invalid MicroVision GSD signature in '{path.name}': {magic!r}"
            )

        reader.seek(_BASE_OFFSET_POS)
        base_offset = reader.read_u32()

        reader.seek(_COUNT_POS)
        count = reader.read_i32()
        if count <= 0 or count > _MAX_ENTRY_COUNT:
            raise CorruptArchiveError(
                f"Invalid entry count in MicroVision GSD archive '{path.name}': {count}"
            )

        index_size = count * _INDEX_ENTRY_SIZE
        index_end = _HEADER_SIZE + index_size
        if index_end > reader.length:
            raise CorruptArchiveError(
                f"MicroVision GSD index table ({index_end}) extends beyond archive size ({reader.length}) in '{path.name}'"
            )

        if base_offset > reader.length:
            raise CorruptArchiveError(
                f"MicroVision GSD base offset ({base_offset}) exceeds archive size ({reader.length}) in '{path.name}'"
            )

        reader.seek(_HEADER_SIZE)
        index_data = reader.read_exact(index_size)

        entries: list[Entry] = []
        for i in range(count):
            rel_offset, size = struct.unpack_from("<II", index_data, i * _INDEX_ENTRY_SIZE)
            offset = base_offset + rel_offset
            if offset < 0 or size < 0 or offset + size > reader.length:
                raise CorruptArchiveError(
                    f"Entry '{i:05d}.wav' ({offset}+{size}) extends beyond MicroVision GSD archive size ({reader.length}) in '{path.name}'"
                )

            entries.append(
                Entry(
                    name=f"{i:05d}.wav",
                    size=size,
                    packed_size=None,
                    offset=offset,
                    type="audio",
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
        """Read a single uncompressed audio payload from a GSD archive."""
        if entry.offset < 0 or entry.size < 0:
            raise CorruptArchiveError(
                f"Invalid negative offset/size for entry '{entry.name}': {entry.offset}/{entry.size}"
            )
        if reader.length >= 0 and entry.offset + entry.size > reader.length:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' ({entry.offset}+{entry.size}) exceeds archive size ({reader.length})"
            )
        if entry.size == 0:
            return b""

        reader.seek(entry.offset)
        return reader.read_exact(entry.size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new MicroVision GSD archive from the provided input files."""
        count = len(files)
        if count <= 0 or count > _MAX_ENTRY_COUNT:
            raise ValueError(f"GSD archive entry count must be between 1 and {_MAX_ENTRY_COUNT}, got {count}")

        payloads: list[bytes] = []
        rel_offset = 0
        index_entries: list[tuple[int, int]] = []
        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            content = full_path.read_bytes()
            size = len(content)
            if size > _MAX_UINT32 or rel_offset > _MAX_UINT32:
                raise ValueError(f"GSD archive entry exceeds uint32 bounds: {rel_path}")
            index_entries.append((rel_offset, size))
            payloads.append(content)
            rel_offset += size

        base_offset = _HEADER_SIZE + count * _INDEX_ENTRY_SIZE
        if base_offset > _MAX_UINT32:
            raise ValueError(f"GSD archive base offset exceeds uint32 bounds: {base_offset}")

        header = bytearray(_HEADER_SIZE)
        header[0:4] = _GSD_MAGIC
        struct.pack_into("<I", header, _BASE_OFFSET_POS, base_offset)
        struct.pack_into("<i", header, _COUNT_POS, count)

        output.seek(0)
        output.write(header)

        reserved = b"\x00" * (_INDEX_ENTRY_SIZE - 8)
        for entry_rel, entry_size in index_entries:
            output.write(struct.pack("<II", entry_rel, entry_size))
            output.write(reserved)

        for content in payloads:
            if content:
                output.write(content)
