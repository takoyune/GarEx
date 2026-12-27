"""Leaf LAC resource archive decoder (Pure Python).

Reference:
- Upstream C# implementation: https://github.com/morkt/GARbro/blob/master/ArcFormats/Leaf/ArcLAC.cs
- Specification: docs/formats/LAC.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE, BinaryReader
from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_SIGNATURE = 0x0043414C  # 'LAC\0'
_HEADER_SIZE = 8
_ENTRY_SIZE = 0x78  # 120 bytes per directory record
_NAME_SIZE = 0x3E  # 62 bytes CP932/Shift-JIS null-padded name
_MAX_ENTRIES = 0x40000
_LZSS_FRAME_FILL = 0x20


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("bmp", "png", "jpg", "jpeg", "tga", "lf3", "lfg", "g00"):
        return "image"
    if ext in ("wav", "ogg", "mp3", "mid", "wma"):
        return "audio"
    if ext in ("txt", "scr", "sdt", "dat", "cfg", "ini", "lua"):
        return "script"
    return "unknown"


def _decode_name(raw_name: bytes) -> str:
    trimmed = raw_name.split(b"\x00", 1)[0]
    if not trimmed:
        return ""
    return trimmed.decode("cp932", errors="replace")


@register_format
class LacFormat(NativeFormat):
    """Leaf resource archive (.lac)."""

    tag: ClassVar[str] = "LAC"
    description: ClassVar[str] = "Leaf resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("lac",)
    aliases: ClassVar[tuple[str, ...]] = ("LEAF/LAC",)
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Check for LAC magic, sane entry count, full index bounds, and valid first entry."""
        if reader.length < _HEADER_SIZE + _ENTRY_SIZE:
            return False

        try:
            reader.seek(0)
            sig = reader.read_u32_le()
            if sig != _SIGNATURE:
                return False

            count = reader.read_i32_le()
            if count <= 0 or count >= _MAX_ENTRIES:
                return False

            index_end = _HEADER_SIZE + count * _ENTRY_SIZE
            if index_end > reader.length:
                return False

            first_record = reader.read(_ENTRY_SIZE)
            if not _decode_name(first_record[:_NAME_SIZE]):
                return False

            stored_size = struct.unpack_from("<I", first_record, 0x4C)[0]
            offset = struct.unpack_from("<q", first_record, 0x58)[0]
            if offset < index_end or offset > reader.length or stored_size > reader.length - offset:
                return False

            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the LAC directory table and return metadata plus entries."""
        if reader.length < _HEADER_SIZE:
            raise CorruptArchiveError(f"LAC archive '{path.name}' is truncated before header")

        reader.seek(0)
        sig = reader.read_u32_le()
        if sig != _SIGNATURE:
            raise CorruptArchiveError(
                f"Invalid LAC signature 0x{sig:08X} in '{path.name}' (expected 0x{_SIGNATURE:08X})"
            )

        count = reader.read_i32_le()
        if count <= 0 or count >= _MAX_ENTRIES:
            raise CorruptArchiveError(f"Invalid LAC entry count {count} in '{path.name}'")

        index_end = _HEADER_SIZE + count * _ENTRY_SIZE
        if index_end > reader.length:
            raise CorruptArchiveError(
                f"LAC directory table ({index_end} bytes) exceeds file size ({reader.length}) in '{path.name}'"
            )

        entries: list[Entry] = []
        for idx in range(count):
            record = reader.read(_ENTRY_SIZE)
            name = _decode_name(record[:_NAME_SIZE])
            if not name:
                raise CorruptArchiveError(f"Empty entry name at index {idx} in LAC archive '{path.name}'")

            is_packed = record[_NAME_SIZE] != 0
            stored_size, unpacked_size = struct.unpack_from("<II", record, 0x4C)
            offset = struct.unpack_from("<q", record, 0x58)[0]

            if offset < index_end or offset > reader.length or stored_size > reader.length - offset:
                raise CorruptArchiveError(
                    f"LAC entry '{name}' (offset={offset}, size={stored_size}) out of bounds "
                    f"(file size {reader.length})"
                )

            if is_packed and unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
                raise CorruptArchiveError(
                    f"LAC entry '{name}' unpacked_size {unpacked_size} exceeds limit "
                    f"({DEFAULT_MAX_DECOMPRESS_SIZE} bytes)"
                )

            entries.append(
                Entry(
                    name=name,
                    size=unpacked_size if is_packed else stored_size,
                    packed_size=stored_size if is_packed else None,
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
        """Read and optionally LZSS-decompress a single LAC archive entry."""
        is_packed = entry.packed_size is not None
        stored_size = entry.packed_size if entry.packed_size is not None else entry.size

        if stored_size < 0:
            raise CorruptArchiveError(f"Negative stored size {stored_size} for LAC entry '{entry.name}'")
        if entry.offset < 0:
            raise CorruptArchiveError(f"Negative offset {entry.offset} for LAC entry '{entry.name}'")
        if reader.length >= 0 and (entry.offset > reader.length or stored_size > reader.length - entry.offset):
            raise CorruptArchiveError(
                f"LAC entry '{entry.name}' (offset={entry.offset}, size={stored_size}) extends beyond "
                f"archive bounds ({reader.length} bytes)"
            )

        if is_packed and entry.size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"LAC entry '{entry.name}' unpacked size {entry.size} exceeds allowed limit "
                f"({DEFAULT_MAX_DECOMPRESS_SIZE} bytes)"
            )

        if stored_size == 0:
            return b""

        reader.seek(entry.offset)
        raw = reader.read_exact(stored_size)

        if not is_packed:
            return raw

        return decompress_lzss(
            raw,
            uncompressed_size=entry.size,
            frame_fill=_LZSS_FRAME_FILL,
            max_size=DEFAULT_MAX_DECOMPRESS_SIZE,
        )
