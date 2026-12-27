"""Ivory SG/cOBJ multi-frame image container decoder (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Ivory/ArcSG.cs
- Specification: docs/formats/SG_COBJ.md
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

FSGX_MAGIC = b"fSGX"  # 0x58475366 LE
COBJ_MAGIC = b"cOBJ"
FSG_MAGIC = b"fSG "  # 0x20475366 LE

CONTAINER_HEADER_SIZE = 8
COBJ_MIN_HEADER_SIZE = 8
FSG_OFFSET_IN_COBJ = 0x10
FSG_HEADER_MIN_SIZE = 8
MAX_SG_ENTRIES = 0x10000  # 65,536 frames upper bound


def _parse_entries(reader: BinaryReader, base_name: str) -> list[Entry]:
    """Parse sequential cOBJ chunks and collect embedded 'fSG ' entries."""
    cache_key = ("ivory_sg:entries", base_name)
    cached = reader.cache.get(cache_key)
    if cached is not None:
        return cached

    file_size = reader.length
    if file_size < CONTAINER_HEADER_SIZE:
        raise CorruptArchiveError(
            f"SG/cOBJ container header truncated (size={file_size})"
        )

    reader.seek(0)
    magic = reader.read_exact(4)
    if magic != FSGX_MAGIC:
        raise CorruptArchiveError(f"Invalid SG/cOBJ magic: {magic!r}")

    entries: list[Entry] = []
    offset = CONTAINER_HEADER_SIZE

    while offset < file_size:
        remaining = file_size - offset
        if remaining < 4:
            break

        reader.seek(offset)
        if reader.read_exact(4) != COBJ_MAGIC:
            break

        if remaining < COBJ_MIN_HEADER_SIZE:
            raise CorruptArchiveError(
                f"Truncated cOBJ chunk header at offset 0x{offset:X} "
                f"(remaining={remaining})"
            )

        obj_size = reader.read_u32_le()
        if obj_size == 0:
            break

        if obj_size < COBJ_MIN_HEADER_SIZE:
            raise CorruptArchiveError(
                f"Invalid cOBJ chunk size {obj_size} at offset 0x{offset:X} "
                f"(minimum {COBJ_MIN_HEADER_SIZE})"
            )

        if obj_size > remaining:
            raise CorruptArchiveError(
                f"cOBJ chunk at offset 0x{offset:X} extends beyond file "
                f"(obj_size={obj_size}, remaining={remaining})"
            )

        if obj_size >= FSG_OFFSET_IN_COBJ + FSG_HEADER_MIN_SIZE:
            entry_offset = offset + FSG_OFFSET_IN_COBJ
            reader.seek(entry_offset)
            if reader.read_exact(4) == FSG_MAGIC:
                entry_size = reader.read_u32_le()
                max_entry_size = obj_size - FSG_OFFSET_IN_COBJ
                if entry_size > max_entry_size:
                    raise CorruptArchiveError(
                        f"fSG entry #{len(entries)} at offset 0x{entry_offset:X} "
                        f"exceeds enclosing cOBJ chunk "
                        f"(entry_size={entry_size}, max={max_entry_size})"
                    )
                if entry_size > file_size - entry_offset:
                    raise CorruptArchiveError(
                        f"fSG entry #{len(entries)} at offset 0x{entry_offset:X} "
                        f"extends beyond file "
                        f"(entry_size={entry_size}, file_size={file_size})"
                    )
                if len(entries) >= MAX_SG_ENTRIES:
                    raise CorruptArchiveError(
                        f"SG/cOBJ entry count exceeds maximum allowed ({MAX_SG_ENTRIES})"
                    )
                entries.append(
                    Entry(
                        name=f"{base_name}#{len(entries)}",
                        size=entry_size,
                        offset=entry_offset,
                        type="image",
                    )
                )

        offset += obj_size

    if not entries:
        raise CorruptArchiveError("No valid 'fSG ' entries found in SG/cOBJ container")

    reader.cache[cache_key] = entries
    return entries


@register_format
class IvorySgFormat(NativeFormat):
    """Ivory SG/cOBJ multi-frame image container decoder."""

    tag: ClassVar[str] = "SG/cOBJ"
    description: ClassVar[str] = "Ivory multi-frame image"
    extensions: ClassVar[tuple[str, ...]] = ("sg",)
    aliases: ClassVar[tuple[str, ...]] = ()
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for 'fSGX' signature and at least one valid 'cOBJ'/'fSG ' entry."""
        if reader.length < CONTAINER_HEADER_SIZE + FSG_OFFSET_IN_COBJ + FSG_HEADER_MIN_SIZE:
            return False
        try:
            reader.seek(0)
            if reader.read_exact(4) != FSGX_MAGIC:
                return False
            reader.seek(CONTAINER_HEADER_SIZE)
            if reader.read_exact(4) != COBJ_MAGIC:
                return False
            _parse_entries(reader, base_name="probe")
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse cOBJ chunks and return container metadata and frame entries."""
        entries = _parse_entries(reader, base_name=path.stem)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read a single raw 'fSG ' frame payload from the container."""
        if entry.size < 0 or entry.offset < 0:
            raise CorruptArchiveError(
                f"Invalid negative offset/size for SG/cOBJ entry '{entry.name}' "
                f"(offset={entry.offset}, size={entry.size})"
            )
        if entry.offset > reader.length or entry.size > reader.length - entry.offset:
            raise CorruptArchiveError(
                f"SG/cOBJ entry '{entry.name}' extends beyond file bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )
        if entry.size == 0:
            return b""
        reader.seek(entry.offset)
        return reader.read_exact(entry.size)
