"""Abel resource archive (DAT/FPK) format implementation (Pure Python).

Reference:
- Upstream C# implementation: https://github.com/morkt/GARbro/blob/master/ArcFormats/Abel/ArcFPK.cs
- Specification: docs/formats/DAT_FPK.md
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_FPK_MAGIC = b"FPK\x00"
_HEADER_SIZE = 12
_INDEX_ENTRY_SIZE = 8
_MAX_ENTRY_COUNT = 0x40000


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("cbf", "bmp", "png", "jpg", "jpeg"):
        return "image"
    if ext in ("wav", "jcp", "ogg", "mp3"):
        return "audio"
    return "unknown"


@register_format
class AbelFpkFormat(NativeFormat):
    """Abel resource archive (.dat) identified by 'FPK\\0' magic."""

    tag: ClassVar[str] = "DAT/FPK"
    description: ClassVar[str] = "Abel resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("dat",)
    aliases: ClassVar[tuple[str, ...]] = ("ABEL/FPK",)
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe stream for 'FPK\\0' magic and valid header/table bounds."""
        if reader.length < _HEADER_SIZE:
            return False

        try:
            reader.seek(0)
            if reader.read_exact(4) != _FPK_MAGIC:
                return False

            count = reader.read_i32()
            if count <= 0 or count > _MAX_ENTRY_COUNT:
                return False

            names_size = reader.read_u32()
            if names_size == 0 or names_size >= reader.length:
                return False

            index_end = _HEADER_SIZE + count * _INDEX_ENTRY_SIZE
            if index_end + names_size > reader.length:
                return False

            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the FPK header, offset/size table, and null-terminated names buffer."""
        if reader.length < _HEADER_SIZE:
            raise CorruptArchiveError(f"Abel FPK archive '{path.name}' is truncated ({reader.length} bytes)")

        reader.seek(0)
        magic = reader.read_exact(4)
        if magic != _FPK_MAGIC:
            raise CorruptArchiveError(f"Invalid Abel FPK signature in '{path.name}': {magic!r}")

        count = reader.read_i32()
        if count <= 0 or count > _MAX_ENTRY_COUNT:
            raise CorruptArchiveError(f"Invalid entry count in Abel FPK archive '{path.name}': {count}")

        names_size = reader.read_u32()
        if names_size == 0 or names_size >= reader.length:
            raise CorruptArchiveError(f"Invalid names table size in Abel FPK archive '{path.name}': {names_size}")

        names_offset = _HEADER_SIZE + count * _INDEX_ENTRY_SIZE
        if names_offset + names_size > reader.length:
            raise CorruptArchiveError(
                f"Abel FPK index/names table extends beyond archive boundary in '{path.name}'"
            )

        index_data = reader.read_exact(count * _INDEX_ENTRY_SIZE)
        names_buf = reader.read_exact(names_size)

        entries: list[Entry] = []
        name_pos = 0
        for i in range(count):
            if name_pos >= names_size:
                raise CorruptArchiveError(f"Names table exhausted early at entry {i} in '{path.name}'")

            null_pos = names_buf.find(b"\x00", name_pos)
            if null_pos == -1:
                raise CorruptArchiveError(
                    f"Missing null terminator for entry {i} name in Abel FPK archive '{path.name}'"
                )
            if null_pos == name_pos:
                raise CorruptArchiveError(
                    f"Empty filename encountered at entry {i} in Abel FPK archive '{path.name}'"
                )

            name = names_buf[name_pos:null_pos].decode("cp932", errors="replace")
            name_pos = null_pos + 1

            rec_off = i * _INDEX_ENTRY_SIZE
            offset = int.from_bytes(index_data[rec_off : rec_off + 4], "little", signed=False)
            size = int.from_bytes(index_data[rec_off + 4 : rec_off + 8], "little", signed=False)

            if offset + size > reader.length:
                raise CorruptArchiveError(
                    f"Entry '{name}' ({offset}+{size}) extends beyond Abel FPK archive size ({reader.length})"
                )

            entries.append(
                Entry(
                    name=name,
                    size=size,
                    packed_size=None,
                    offset=offset,
                    type=_detect_type(name),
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
        """Read a single uncompressed payload from an Abel FPK archive."""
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
