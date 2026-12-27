"""Leaf KCAP PAK archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Leaf/ArcPAK.cs
- Specification: docs/formats/PAK_KCAP.md
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE, BinaryReader
from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_MAGIC = b"KCAP"
_NAME_FIELD_LEN = 0x18
_ENTRY_SIZE_V0 = 0x20
_ENTRY_SIZE_V1 = 0x24
_ENTRY_SIZE_V2 = 0x2C
_PACKED_HEADER_SIZE = 8
_MAX_ENTRY_COUNT = 0x40000
_MIN_HEADER_SIZE = 0x38  # covers largest probe read (offset 0x34 + uint32)
_CACHE_KEY = "pak_kcap_pack_map"


def _is_sane_count(count: int) -> bool:
    return 0 < count <= _MAX_ENTRY_COUNT


def _get_entry_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("tga", "bjr", "bmp", "png", "jpg", "jpeg"):
        return "image"
    if ext in ("ogg", "wav", "mp3", "flac"):
        return "audio"
    if ext in ("scr", "sdt", "txt", "amp"):
        return "script"
    return "unknown"


def _decode_name(raw: bytes) -> str:
    trimmed = raw.split(b"\x00", 1)[0]
    try:
        return trimmed.decode("cp932")
    except UnicodeDecodeError:
        return trimmed.decode("utf-8", errors="replace")


def _detect_layout(reader: BinaryReader) -> tuple[int, int, int] | None:
    """Detect (version, count, index_offset) from a KCAP header.

    Returns ``None`` if magic or index layout validation fails.
    """
    if reader.length < 0x28:
        return None
    reader.seek(0)
    if reader.read_bytes(4) != _MAGIC:
        return None

    # Attempt v0 (index_offset=0x08, entry_size=0x20) or v1 (index_offset=0x08, entry_size=0x24)
    count = reader.read_i32()
    if _is_sane_count(count):
        if reader.length >= 0x24:
            reader.seek(0x20)
            first_offset = reader.read_u32()
            expected = count * _ENTRY_SIZE_V0 + 0x08
            if expected == first_offset and first_offset <= reader.length:
                return (0, count, 0x08)
        if reader.length >= 0x28:
            reader.seek(0x24)
            first_offset = reader.read_u32()
            expected = count * _ENTRY_SIZE_V1 + 0x08
            if expected == first_offset and first_offset <= reader.length:
                return (1, count, 0x08)

    # Attempt v1 with extended header (count at 0x08, index_offset=0x0C, entry_size=0x24)
    if reader.length >= 0x2C:
        reader.seek(0x08)
        count = reader.read_i32()
        if _is_sane_count(count):
            reader.seek(0x28)
            first_offset = reader.read_u32()
            expected = count * _ENTRY_SIZE_V1 + 0x0C
            if expected == first_offset and first_offset <= reader.length:
                return (1, count, 0x0C)

    # Attempt v2 (count at 0x0C, index_offset=0x10, entry_size=0x2C)
    if reader.length >= _MIN_HEADER_SIZE:
        reader.seek(0x0C)
        count = reader.read_i32()
        if _is_sane_count(count):
            reader.seek(0x34)
            first_offset = reader.read_u32()
            expected = count * _ENTRY_SIZE_V2 + 0x10
            if expected == first_offset and first_offset <= reader.length:
                return (2, count, 0x10)

    return None


@register_format
class LeafKcapFormat(NativeFormat):
    """Leaf KCAP resource archive (.pak) decoder (versions 0, 1, and 2)."""

    tag: ClassVar[str] = "PAK/KCAP"
    description: ClassVar[str] = "Leaf resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("pak",)
    aliases: ClassVar[tuple[str, ...]] = ("KCAP", "LEAF/KCAP")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for Leaf KCAP magic and a valid index layout header."""
        try:
            return _detect_layout(reader) is not None
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the directory table of a Leaf KCAP v0/v1/v2 archive."""
        layout = _detect_layout(reader)
        if layout is None:
            raise CorruptArchiveError(f"Invalid or unsupported PAK/KCAP header in '{path.name}'")

        version, count, index_offset = layout
        if version == 0:
            entry_size = _ENTRY_SIZE_V0
        elif version == 1:
            entry_size = _ENTRY_SIZE_V1
        else:
            entry_size = _ENTRY_SIZE_V2

        index_end = index_offset + count * entry_size
        if index_end > reader.length:
            raise CorruptArchiveError(
                f"PAK/KCAP index exceeds file size (end=0x{index_end:X}, "
                f"file_size={reader.length}) in '{path.name}'"
            )

        entries: list[Entry] = []
        pack_map: dict[tuple[int, str], tuple[bool, int, int]] = {}
        reader.seek(index_offset)

        for i in range(count):
            entry_pos = index_offset + i * entry_size
            reader.seek(entry_pos)

            if version == 0:
                is_packed = True
                name = _decode_name(reader.read_bytes(_NAME_FIELD_LEN))
                offset = reader.read_u32()
                stored_size = reader.read_u32()
                unpacked_size = 0
            elif version == 1:
                is_packed = reader.read_i32() != 0
                name = _decode_name(reader.read_bytes(_NAME_FIELD_LEN))
                offset = reader.read_u32()
                stored_size = reader.read_u32()
                unpacked_size = 0
            else:
                is_packed = reader.read_i32() != 0
                name = _decode_name(reader.read_bytes(_NAME_FIELD_LEN))
                reader.read_u32()  # crc32 (not validated)
                unpacked_size = reader.read_u32()
                offset = reader.read_u32()
                stored_size = reader.read_u32()

            if stored_size == 0:
                continue

            if offset > reader.length or offset + stored_size > reader.length:
                raise CorruptArchiveError(
                    f"Entry '{name}' out of bounds (offset=0x{offset:X}, size={stored_size}, "
                    f"file_size={reader.length}) in PAK/KCAP '{path.name}'"
                )

            if is_packed:
                if stored_size < _PACKED_HEADER_SIZE:
                    raise CorruptArchiveError(
                        f"Packed entry '{name}' too small for KCAP header "
                        f"(size={stored_size}) in '{path.name}'"
                    )
                if unpacked_size == 0:
                    reader.seek(offset + 4)
                    unpacked_size = reader.read_u32()
                if unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
                    raise CorruptArchiveError(
                        f"Entry '{name}' unpacked_size {unpacked_size} exceeds maximum "
                        f"allowed limit ({DEFAULT_MAX_DECOMPRESS_SIZE} bytes) in '{path.name}'"
                    )
                display_size = unpacked_size
            else:
                display_size = stored_size

            entries.append(
                Entry(
                    name=name,
                    size=display_size,
                    packed_size=stored_size if is_packed else None,
                    offset=offset,
                    type=_get_entry_type(name),
                )
            )
            pack_map[(offset, name)] = (is_packed, stored_size, display_size)

        reader.cache[_CACHE_KEY] = pack_map

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract and optionally LZSS-decompress an entry from a Leaf KCAP archive."""
        pack_map: dict[tuple[int, str], tuple[bool, int, int]] | None = reader.cache.get(_CACHE_KEY)
        if pack_map is not None and (entry.offset, entry.name) in pack_map:
            is_packed, stored_size, unpacked_size = pack_map[(entry.offset, entry.name)]
        else:
            is_packed = entry.is_packed
            stored_size = entry.packed_size if is_packed and entry.packed_size is not None else entry.size
            unpacked_size = entry.size

        if entry.offset < 0 or stored_size < 0 or entry.offset + stored_size > reader.length:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' out of bounds (offset=0x{entry.offset:X}, size={stored_size}, "
                f"file_size={reader.length}) in PAK/KCAP '{reader.name}'"
            )

        if not is_packed:
            reader.seek(entry.offset)
            return reader.read_bytes(stored_size)

        if stored_size < _PACKED_HEADER_SIZE:
            raise CorruptArchiveError(
                f"Packed entry '{entry.name}' too small for KCAP header "
                f"(size={stored_size}) in '{reader.name}'"
            )

        reader.seek(entry.offset + 4)
        header_unpacked = reader.read_u32()
        target_size = unpacked_size if unpacked_size > 0 else header_unpacked
        if target_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' unpacked_size {target_size} exceeds maximum "
                f"allowed limit ({DEFAULT_MAX_DECOMPRESS_SIZE} bytes) in '{reader.name}'"
            )

        compressed = reader.read_bytes(stored_size - _PACKED_HEADER_SIZE)
        return decompress_lzss(compressed, target_size)
