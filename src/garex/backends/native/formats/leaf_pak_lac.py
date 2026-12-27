"""Leaf PAK/LAC resource archive decoder (Pure Python).

Reference:
- Upstream C# implementation: https://github.com/morkt/GARbro/blob/master/ArcFormats/Leaf/ArcLAC.cs
- Specification: docs/formats/PAK_LAC.md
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
_ENTRY_SIZE = 0x28  # 40 bytes per directory record
_NAME_LIMIT = 0x1F  # 31 bytes XOR-0xFF CP932 name
_NAME_FIELD_SIZE = 0x20  # 31 name bytes + 1 packed flag byte
_MAX_ENTRIES = 0x40000
_LZSS_FRAME_FILL = 0x00


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("bmp", "png", "jpg", "jpeg", "tga", "lf3", "lfg", "g00"):
        return "image"
    if ext in ("wav", "ogg", "mp3", "mid", "wma"):
        return "audio"
    if ext in ("txt", "scr", "sdt", "dat", "cfg", "ini", "lua"):
        return "script"
    return "unknown"


def _decode_xor_name(raw_field: bytes) -> tuple[str, bool]:
    """Decode the 0x20-byte PAK/LAC name+flags field.

    Bytes up to the first 0x00 terminator (max 0x1F bytes) are XORed with 0xFF
    and decoded as CP932. Byte 0x1F is the ``is_packed`` flag.
    """
    decoded = bytearray()
    for i in range(_NAME_LIMIT):
        b = raw_field[i]
        if b == 0:
            break
        decoded.append(b ^ 0xFF)
    name = decoded.decode("cp932", errors="replace") if decoded else ""
    is_packed = raw_field[_NAME_LIMIT] != 0
    return name, is_packed


def _parse_packed_header(
    reader: BinaryReader,
    offset: int,
    stored_size: int,
    entry_name: str,
) -> tuple[int, int, int]:
    """Parse inline header for a packed PAK/LAC entry with stored_size > 4.

    Returns ``(payload_offset, payload_size, unpacked_size)``.
    """
    if stored_size < 4:
        raise CorruptArchiveError(
            f"PAK/LAC packed entry '{entry_name}' too small ({stored_size} bytes) for header"
        )

    reader.seek(offset)
    first_u32 = reader.read_u32_le()
    payload_offset = offset
    payload_size = stored_size

    if first_u32 == stored_size:
        if payload_size < 8:
            raise CorruptArchiveError(
                f"PAK/LAC packed entry '{entry_name}' declares 8-byte header but stored_size is {stored_size}"
            )
        payload_offset += 4
        payload_size -= 4
        unpacked_size = reader.read_u32_le()
    else:
        unpacked_size = first_u32

    payload_offset += 4
    payload_size -= 4
    if unpacked_size == 0:
        unpacked_size = 1

    if unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
        raise CorruptArchiveError(
            f"PAK/LAC entry '{entry_name}' unpacked_size {unpacked_size} exceeds limit "
            f"({DEFAULT_MAX_DECOMPRESS_SIZE} bytes)"
        )

    return payload_offset, payload_size, unpacked_size


@register_format
class PakLacFormat(NativeFormat):
    """Leaf PAK/LAC resource archive (.pak)."""

    tag: ClassVar[str] = "PAK/LAC"
    description: ClassVar[str] = "Leaf resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("pak",)
    aliases: ClassVar[tuple[str, ...]] = ("LEAF/PAK_LAC",)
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
            name, _ = _decode_xor_name(first_record[:_NAME_FIELD_SIZE])
            if not name:
                return False

            stored_size, offset = struct.unpack_from("<II", first_record, _NAME_FIELD_SIZE)
            if offset < index_end or offset > reader.length or stored_size > reader.length - offset:
                return False

            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the PAK/LAC directory table and return metadata plus entries."""
        if reader.length < _HEADER_SIZE:
            raise CorruptArchiveError(f"PAK/LAC archive '{path.name}' is truncated before header")

        reader.seek(0)
        sig = reader.read_u32_le()
        if sig != _SIGNATURE:
            raise CorruptArchiveError(
                f"Invalid PAK/LAC signature 0x{sig:08X} in '{path.name}' (expected 0x{_SIGNATURE:08X})"
            )

        count = reader.read_i32_le()
        if count <= 0 or count >= _MAX_ENTRIES:
            raise CorruptArchiveError(f"Invalid PAK/LAC entry count {count} in '{path.name}'")

        index_end = _HEADER_SIZE + count * _ENTRY_SIZE
        if index_end > reader.length:
            raise CorruptArchiveError(
                f"PAK/LAC directory table ({index_end} bytes) exceeds file size ({reader.length}) in '{path.name}'"
            )

        records = reader.read_exact(count * _ENTRY_SIZE)
        entries: list[Entry] = []

        for idx in range(count):
            rec_off = idx * _ENTRY_SIZE
            record = records[rec_off : rec_off + _ENTRY_SIZE]
            name, is_packed = _decode_xor_name(record[:_NAME_FIELD_SIZE])
            if not name:
                raise CorruptArchiveError(
                    f"Empty entry name at index {idx} in PAK/LAC archive '{path.name}'"
                )

            stored_size, offset = struct.unpack_from("<II", record, _NAME_FIELD_SIZE)
            if offset < index_end or offset > reader.length or stored_size > reader.length - offset:
                raise CorruptArchiveError(
                    f"PAK/LAC entry '{name}' (offset={offset}, size={stored_size}) out of bounds "
                    f"(file size {reader.length})"
                )

            if is_packed and stored_size > 4:
                _, _, unpacked_size = _parse_packed_header(reader, offset, stored_size, name)
                entry_size = unpacked_size
            else:
                entry_size = stored_size

            entries.append(
                Entry(
                    name=name,
                    size=entry_size,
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
        """Read and optionally LZSS-decompress a single PAK/LAC archive entry."""
        is_packed = entry.packed_size is not None
        stored_size = entry.packed_size if entry.packed_size is not None else entry.size

        if stored_size < 0:
            raise CorruptArchiveError(f"Negative stored size {stored_size} for PAK/LAC entry '{entry.name}'")
        if entry.offset < 0:
            raise CorruptArchiveError(f"Negative offset {entry.offset} for PAK/LAC entry '{entry.name}'")
        if reader.length >= 0 and (entry.offset > reader.length or stored_size > reader.length - entry.offset):
            raise CorruptArchiveError(
                f"PAK/LAC entry '{entry.name}' (offset={entry.offset}, size={stored_size}) extends beyond "
                f"archive bounds ({reader.length} bytes)"
            )

        if is_packed and entry.size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"PAK/LAC entry '{entry.name}' unpacked size {entry.size} exceeds allowed limit "
                f"({DEFAULT_MAX_DECOMPRESS_SIZE} bytes)"
            )

        if stored_size == 0:
            return b""

        if not is_packed or stored_size <= 4:
            reader.seek(entry.offset)
            return reader.read_exact(stored_size)

        payload_offset, payload_size, unpacked_size = _parse_packed_header(
            reader, entry.offset, stored_size, entry.name
        )
        if payload_size == 0:
            return b""

        reader.seek(payload_offset)
        raw = reader.read_exact(payload_size)

        return decompress_lzss(
            raw,
            uncompressed_size=unpacked_size,
            frame_fill=_LZSS_FRAME_FILL,
            max_size=DEFAULT_MAX_DECOMPRESS_SIZE,
        )
