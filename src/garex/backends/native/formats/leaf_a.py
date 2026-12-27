"""Leaf A resource archive decoder (Pure Python).

Reference:
- Upstream C# implementation: https://github.com/morkt/GARbro/blob/master/ArcFormats/Leaf/ArcA.cs
- Specification: docs/formats/A_LEAF.md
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

_SIGNATURE = 0xAF1E
_HEADER_SIZE = 4
_ENTRY_SIZE = 0x20  # 32 bytes per directory record
_NAME_SIZE = 0x17  # 23 bytes CP932/Shift-JIS null-terminated name
_MAX_ENTRIES = 0x40000
_PACKED_HEADER_SIZE = 4
_CACHE_KEY = "a_leaf_key_map"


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


def _decrypt_image(data: bytes, key_nibble: int) -> bytes:
    """Apply Leaf A/Leaf post-LZSS delta decryption for 32-bit type=1 images."""
    if len(data) <= 0x20:
        return data
    width, height = struct.unpack_from("<II", data, 0x00)
    img_type, bits = struct.unpack_from("<HH", data, 0x10)
    image_size = width * height
    if img_type != 1 or bits != 0x20 or image_size <= 0 or (0x20 + image_size * 4) > len(data):
        return data

    buf = bytearray(data)
    r = 0
    g = 0
    b = 0
    dst = 0x20
    for _ in range(image_size):
        a = buf[dst + 3]
        b = (b + buf[dst] + a - key_nibble) & 0xFF
        g = (g + buf[dst + 1] + a - key_nibble) & 0xFF
        r = (r + buf[dst + 2] + a - key_nibble) & 0xFF
        buf[dst] = b
        buf[dst + 1] = g
        buf[dst + 2] = r
        buf[dst + 3] = 0
        dst += 4
    return bytes(buf)


@register_format
class ALeafFormat(NativeFormat):
    """Leaf resource archive (.a)."""

    tag: ClassVar[str] = "A/Leaf"
    description: ClassVar[str] = "Leaf resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("a",)
    aliases: ClassVar[tuple[str, ...]] = ("LEAF/A",)
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Check optional .a extension, 0xAF1E signature, directory bounds, and first entry."""
        stream_name = reader.stream_name
        if stream_name:
            suffix = Path(stream_name).suffix.lower()
            if suffix and suffix != ".a":
                return False

        if reader.length < _HEADER_SIZE + _ENTRY_SIZE:
            return False

        try:
            reader.seek(0)
            sig = reader.read_u16_le()
            if sig != _SIGNATURE:
                return False

            count = reader.read_u16_le()
            if count <= 0 or count >= _MAX_ENTRIES:
                return False

            base_offset = _HEADER_SIZE + count * _ENTRY_SIZE
            if base_offset > reader.length:
                return False

            first = reader.read(_ENTRY_SIZE)
            if not _decode_name(first[:_NAME_SIZE]):
                return False

            key = first[0x17]
            stored_size, rel_offset = struct.unpack_from("<II", first, 0x18)
            offset = base_offset + rel_offset
            if offset > reader.length or stored_size > reader.length - offset:
                return False
            if key != 0 and stored_size < _PACKED_HEADER_SIZE:
                return False

            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the A/Leaf directory table and return metadata plus entries."""
        if reader.length < _HEADER_SIZE:
            raise CorruptArchiveError(f"A/Leaf archive '{path.name}' is truncated before header")

        reader.seek(0)
        sig = reader.read_u16_le()
        if sig != _SIGNATURE:
            raise CorruptArchiveError(
                f"Invalid A/Leaf signature 0x{sig:04X} in '{path.name}' (expected 0x{_SIGNATURE:04X})"
            )

        count = reader.read_u16_le()
        if count <= 0 or count >= _MAX_ENTRIES:
            raise CorruptArchiveError(f"Invalid A/Leaf entry count {count} in '{path.name}'")

        base_offset = _HEADER_SIZE + count * _ENTRY_SIZE
        if base_offset > reader.length:
            raise CorruptArchiveError(
                f"A/Leaf directory table ({base_offset} bytes) exceeds file size ({reader.length}) in '{path.name}'"
            )

        index_data = reader.read(count * _ENTRY_SIZE)
        key_map: dict[tuple[str, int], int] = {}
        entries: list[Entry] = []

        for idx in range(count):
            pos = idx * _ENTRY_SIZE
            record = index_data[pos : pos + _ENTRY_SIZE]
            name = _decode_name(record[:_NAME_SIZE])
            if not name:
                raise CorruptArchiveError(f"Empty entry name at index {idx} in A/Leaf archive '{path.name}'")

            key = record[0x17]
            is_packed = key != 0
            stored_size, rel_offset = struct.unpack_from("<II", record, 0x18)
            offset = base_offset + rel_offset

            if offset > reader.length or stored_size > reader.length - offset:
                raise CorruptArchiveError(
                    f"A/Leaf entry '{name}' (offset={offset}, size={stored_size}) out of bounds "
                    f"(file size {reader.length})"
                )

            if is_packed:
                if stored_size < _PACKED_HEADER_SIZE:
                    raise CorruptArchiveError(
                        f"Packed A/Leaf entry '{name}' stored size {stored_size} is smaller than 4-byte header"
                    )
                reader.seek(offset)
                unpacked_size = reader.read_u32_le()
                if unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
                    raise CorruptArchiveError(
                        f"A/Leaf entry '{name}' unpacked_size {unpacked_size} exceeds limit "
                        f"({DEFAULT_MAX_DECOMPRESS_SIZE} bytes)"
                    )
                key_map[(name, offset)] = key
                entry_size = unpacked_size
                packed_size: int | None = stored_size
            else:
                entry_size = stored_size
                packed_size = None

            entries.append(
                Entry(
                    name=name,
                    size=entry_size,
                    packed_size=packed_size,
                    offset=offset,
                    type=_detect_type(name),
                )
            )

        reader.cache[_CACHE_KEY] = key_map

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read and optionally LZSS-decompress and decrypt a single A/Leaf archive entry."""
        is_packed = entry.packed_size is not None
        stored_size = entry.packed_size if entry.packed_size is not None else entry.size

        if stored_size < 0:
            raise CorruptArchiveError(f"Negative stored size {stored_size} for A/Leaf entry '{entry.name}'")
        if entry.offset < 0:
            raise CorruptArchiveError(f"Negative offset {entry.offset} for A/Leaf entry '{entry.name}'")
        if reader.length >= 0 and (entry.offset > reader.length or stored_size > reader.length - entry.offset):
            raise CorruptArchiveError(
                f"A/Leaf entry '{entry.name}' (offset={entry.offset}, size={stored_size}) extends beyond "
                f"archive bounds ({reader.length} bytes)"
            )

        if not is_packed:
            if stored_size == 0:
                return b""
            reader.seek(entry.offset)
            return reader.read_exact(stored_size)

        if stored_size < _PACKED_HEADER_SIZE:
            raise CorruptArchiveError(
                f"Packed A/Leaf entry '{entry.name}' stored size {stored_size} is smaller than 4-byte header"
            )

        reader.seek(entry.offset)
        unpacked_size = reader.read_u32_le()
        if unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"A/Leaf entry '{entry.name}' unpacked size {unpacked_size} exceeds allowed limit "
                f"({DEFAULT_MAX_DECOMPRESS_SIZE} bytes)"
            )

        compressed = reader.read_exact(stored_size - _PACKED_HEADER_SIZE)
        data = decompress_lzss(
            compressed,
            uncompressed_size=unpacked_size,
            max_size=DEFAULT_MAX_DECOMPRESS_SIZE,
        )

        key_map = reader.cache.get(_CACHE_KEY, {})
        key = key_map.get((entry.name, entry.offset), 0)
        if 0x7F <= key <= 0x89 and unpacked_size > 0x20:
            data = _decrypt_image(data, key & 0x0F)

        return data
