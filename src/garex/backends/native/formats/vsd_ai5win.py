"""AI5WIN engine VSD (.vsd) video container decoder (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/elf/ArcVSD.cs
- Specification: docs/formats/VSD_AI5WIN.md
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_VSD_MAGIC = b"VSD1"
_HEADER_SIZE = 8


def _parse_header(reader: BinaryReader) -> tuple[int, int]:
    """Validate the VSD1 header and return (data_offset, data_size).

    Raises:
        CorruptArchiveError: If magic, size, or skip offset is invalid.
    """
    file_size = reader.length
    if file_size < _HEADER_SIZE:
        raise CorruptArchiveError(f"VSD/AI5WIN header truncated (size={file_size})")

    reader.seek(0)
    magic = reader.read_exact(4)
    if magic != _VSD_MAGIC:
        raise CorruptArchiveError(f"Invalid VSD/AI5WIN magic: {magic!r}")

    skip = reader.read_u32_le()
    data_offset = _HEADER_SIZE + skip
    if data_offset >= file_size:
        raise CorruptArchiveError(
            f"VSD/AI5WIN skip offset out of bounds "
            f"(skip={skip}, data_offset={data_offset}, file_size={file_size})"
        )

    data_size = file_size - data_offset
    return data_offset, data_size


@register_format
class VsdAi5WinFormat(NativeFormat):
    """AI5WIN engine VSD1 video container (.vsd)."""

    tag: ClassVar[str] = "VSD/AI5WIN"
    description: ClassVar[str] = "AI5WIN engine video file"
    extensions: ClassVar[tuple[str, ...]] = ("vsd",)
    aliases: ClassVar[tuple[str, ...]] = ("VSD1", "AI5WIN/VSD")
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for the VSD1 magic signature and valid header/skip bounds."""
        if reader.length <= _HEADER_SIZE:
            return False

        try:
            _parse_header(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Validate the VSD1 header and return the single embedded MPG entry."""
        data_offset, data_size = _parse_header(reader)
        entry = Entry(
            name=f"{path.stem}.mpg",
            size=data_size,
            packed_size=None,
            offset=data_offset,
            type="video",
        )
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=1,
            backend="native",
        )
        return info, [entry]

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read the embedded uncompressed MPG video payload."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")
        if entry.offset < 0 or entry.offset + entry.size > reader.length:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond archive bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )
        if entry.size == 0:
            return b""

        reader.seek(entry.offset)
        return reader.read_exact(entry.size)
