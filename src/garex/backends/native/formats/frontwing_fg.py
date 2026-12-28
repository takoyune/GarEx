"""FrontWing FG (.fg) multi-layer image archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/FrontWing/ArcFG.cs
- Specification: docs/formats/FG.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

FG_SIGNATURE = b"FWGI"
HEADER_SIZE = 4
ENTRY_STRIDE = 0x1AC
NAME_OFFSET = 0x20
NAME_FIELD_LEN = 0x104
PLACEMENT_OFFSET = 0x124
_CACHE_KEY = "frontwing_fg_meta"

_MARKER_STRUCT = struct.Struct("<i")
_OFFSETS_STRUCT = struct.Struct("<ii")
_DIMENSIONS_STRUCT = struct.Struct("<II")
_PLACEMENT_STRUCT = struct.Struct("<II")


def _extract_basename(raw_name: bytes) -> str:
    """Decode a null-terminated CP932 path field and return its filename."""
    trimmed = raw_name.split(b"\x00", 1)[0]
    if not trimmed:
        return ""
    try:
        decoded = trimmed.decode("cp932")
    except UnicodeDecodeError:
        decoded = trimmed.decode("utf-8", errors="replace")
    normalized = decoded.replace("\\", "/")
    return normalized.rsplit("/", 1)[-1]


def _parse_directory(
    reader: BinaryReader,
) -> tuple[list[Entry], dict[tuple[int, str], dict[str, int]]]:
    """Read and strictly validate the FG signature and entry table.

    Returns ``(entries, metadata_map)`` where ``metadata_map`` stores layer
    geometry ``{offset_x, offset_y, width, height, bpp}`` keyed by
    ``(entry.offset, entry.name)``.
    Raises ``CorruptArchiveError`` on invalid signature, truncated records,
    empty names, or out-of-bounds offsets/sizes.
    """
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"FG header truncated (size={file_size})")

    reader.seek(0)
    sig = reader.read_exact(HEADER_SIZE)
    if sig != FG_SIGNATURE:
        raise CorruptArchiveError(f"Invalid FG signature: {sig!r}")

    entries: list[Entry] = []
    meta_map: dict[tuple[int, str], dict[str, int]] = {}
    index_offset = HEADER_SIZE

    while index_offset < file_size:
        if index_offset + 4 > file_size:
            if not entries:
                raise CorruptArchiveError(
                    f"FG entry marker truncated at offset 0x{index_offset:X} "
                    f"(file_size={file_size})"
                )
            break

        reader.seek(index_offset)
        (marker,) = _MARKER_STRUCT.unpack(reader.read_exact(4))
        if marker != 1:
            break

        if index_offset + ENTRY_STRIDE > file_size:
            raise CorruptArchiveError(
                f"FG entry record truncated at offset 0x{index_offset:X} "
                f"(need {ENTRY_STRIDE} bytes, file_size={file_size})"
            )

        reader.seek(index_offset)
        record = reader.read_exact(ENTRY_STRIDE)
        offset_x, offset_y = _OFFSETS_STRUCT.unpack_from(record, 0x08)
        width, height = _DIMENSIONS_STRUCT.unpack_from(record, 0x18)
        raw_name = record[NAME_OFFSET : NAME_OFFSET + NAME_FIELD_LEN]
        name = _extract_basename(raw_name)
        if not name:
            raise CorruptArchiveError(
                f"Empty entry name at offset 0x{index_offset:X} in FG archive"
            )

        rel_offset, size = _PLACEMENT_STRUCT.unpack_from(record, PLACEMENT_OFFSET)
        abs_offset = rel_offset + HEADER_SIZE
        if abs_offset < HEADER_SIZE or abs_offset > file_size or abs_offset + size > file_size:
            raise CorruptArchiveError(
                f"FG entry '{name}' extends beyond archive bounds "
                f"(offset={abs_offset}, size={size}, file_size={file_size})"
            )

        entries.append(
            Entry(
                name=name,
                size=size,
                packed_size=None,
                offset=abs_offset,
                type="image",
            )
        )
        meta_map[(abs_offset, name)] = {
            "offset_x": offset_x,
            "offset_y": offset_y,
            "width": width,
            "height": height,
            "bpp": 32,
        }
        index_offset += ENTRY_STRIDE

    if not entries:
        raise CorruptArchiveError("FG archive contains no valid entries")

    return entries, meta_map


@register_format
class FrontWingFgFormat(NativeFormat):
    """FrontWing FG multi-layer image archive decoder."""

    tag: ClassVar[str] = "FG"
    description: ClassVar[str] = "FrontWing multi-layer image"
    extensions: ClassVar[tuple[str, ...]] = ("fg",)
    aliases: ClassVar[tuple[str, ...]] = ()
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for the ``FWGI`` signature and valid entry table bounds."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            _parse_directory(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the FG layer directory table and return archive metadata and entries."""
        entries, meta_map = _parse_directory(reader)
        reader.cache[_CACHE_KEY] = meta_map
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract a raw uncompressed layer payload with strict bounds checks."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")
        if entry.offset < 0 or entry.offset + entry.size > reader.length:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond FG archive bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )
        if entry.size == 0:
            return b""
        reader.seek(entry.offset)
        return reader.read_exact(entry.size)
