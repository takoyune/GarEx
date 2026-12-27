"""Silky's IFLS archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Silky/ArcIFL.cs
- Specification: docs/formats/IFL.md
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE, BinaryReader
from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_MAGIC = b"IFLS"
_CMP_MAGIC = b"CMP_"
_HEADER_SIZE = 12
_ENTRY_SIZE = 0x18
_NAME_FIELD_LEN = 0x10
_CMP_HEADER_SIZE = 12
_MAX_ENTRY_COUNT = 0x40000
_CACHE_KEY = "silky_ifl_pack_map"


def _is_sane_count(count: int) -> bool:
    return 0 < count <= _MAX_ENTRY_COUNT


def _get_entry_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("grd", "bmp", "png", "jpg", "jpeg", "tga", "akb", "g00"):
        return "image"
    if ext in ("ogg", "wav", "mp3", "flac", "mid"):
        return "audio"
    if ext in ("mes", "scr", "sdt", "txt", "ini"):
        return "script"
    return "unknown"


def _decode_name(raw: bytes) -> str:
    trimmed = raw.split(b"\x00", 1)[0]
    try:
        return trimmed.decode("cp932")
    except UnicodeDecodeError:
        return trimmed.decode("utf-8", errors="replace")


def _parse_header(reader: BinaryReader) -> tuple[int, int] | None:
    """Validate the 12-byte IFLS header and return ``(data_offset, count)``."""
    if reader.length < _HEADER_SIZE:
        return None
    reader.seek(0)
    if reader.read_bytes(4) != _MAGIC:
        return None
    data_offset = reader.read_u32()
    count = reader.read_i32()
    if not _is_sane_count(count):
        return None
    if data_offset <= _HEADER_SIZE or data_offset >= reader.length:
        return None
    if _HEADER_SIZE + count * _ENTRY_SIZE > data_offset:
        return None
    return (data_offset, count)


@register_format
class SilkyIflFormat(NativeFormat):
    """Silky's engine resource archive (.ifl) decoder."""

    tag: ClassVar[str] = "IFL"
    description: ClassVar[str] = "Silky's engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("ifl",)
    aliases: ClassVar[tuple[str, ...]] = ("SILKY/IFL",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for IFLS magic and valid header bounds."""
        try:
            return _parse_header(reader) is not None
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the flat directory table of a Silky's IFLS archive."""
        header = _parse_header(reader)
        if header is None:
            raise CorruptArchiveError(f"Invalid IFLS header in '{path.name}'")

        _data_offset, count = header
        index_end = _HEADER_SIZE + count * _ENTRY_SIZE
        if index_end > reader.length:
            raise CorruptArchiveError(
                f"IFL index table exceeds file size (end=0x{index_end:X}, "
                f"file_size={reader.length}) in '{path.name}'"
            )

        entries: list[Entry] = []
        pack_map: dict[tuple[int, str], tuple[bool, int, int]] = {}

        for i in range(count):
            entry_pos = _HEADER_SIZE + i * _ENTRY_SIZE
            reader.seek(entry_pos)
            name = _decode_name(reader.read_bytes(_NAME_FIELD_LEN))
            if not name:
                raise CorruptArchiveError(
                    f"Empty entry name at index {i} in IFL archive '{path.name}'"
                )
            offset = reader.read_u32()
            stored_size = reader.read_u32()
            if offset > reader.length or offset + stored_size > reader.length:
                raise CorruptArchiveError(
                    f"Entry '{name}' out of bounds (offset=0x{offset:X}, size={stored_size}, "
                    f"file_size={reader.length}) in IFL archive '{path.name}'"
                )

            is_packed = False
            unpacked_size = stored_size
            if stored_size > _CMP_HEADER_SIZE and not name.lower().endswith(".grd"):
                reader.seek(offset)
                if reader.read_bytes(4) == _CMP_MAGIC:
                    is_packed = True
                    unpacked_size = reader.read_u32()
                    if unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
                        raise CorruptArchiveError(
                            f"Entry '{name}' unpacked_size {unpacked_size} exceeds maximum "
                            f"allowed limit ({DEFAULT_MAX_DECOMPRESS_SIZE} bytes) in '{path.name}'"
                        )

            entries.append(
                Entry(
                    name=name,
                    size=unpacked_size,
                    packed_size=stored_size if is_packed else None,
                    offset=offset,
                    type=_get_entry_type(name),
                )
            )
            pack_map[(offset, name)] = (is_packed, stored_size, unpacked_size)

        reader.cache[_CACHE_KEY] = pack_map

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract and optionally CMP_/LZSS-decompress an entry from an IFL archive."""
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
                f"file_size={reader.length}) in IFL archive '{reader.name}'"
            )

        if not is_packed:
            if (
                stored_size > _CMP_HEADER_SIZE
                and not entry.name.lower().endswith(".grd")
            ):
                reader.seek(entry.offset)
                if reader.read_bytes(4) == _CMP_MAGIC:
                    is_packed = True
                    unpacked_size = reader.read_u32()

        if not is_packed:
            reader.seek(entry.offset)
            return reader.read_bytes(stored_size)

        if stored_size <= _CMP_HEADER_SIZE:
            raise CorruptArchiveError(
                f"Packed entry '{entry.name}' too small for CMP_ header "
                f"(size={stored_size}) in '{reader.name}'"
            )

        reader.seek(entry.offset)
        if reader.read_bytes(4) != _CMP_MAGIC:
            raise CorruptArchiveError(
                f"Missing CMP_ magic for packed entry '{entry.name}' in '{reader.name}'"
            )
        header_unpacked = reader.read_u32()
        target_size = unpacked_size if unpacked_size > 0 else header_unpacked
        if target_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' unpacked_size {target_size} exceeds maximum "
                f"allowed limit ({DEFAULT_MAX_DECOMPRESS_SIZE} bytes) in '{reader.name}'"
            )
        reader.read_u32()  # reserved/packed-size field skipped
        compressed = reader.read_bytes(stored_size - _CMP_HEADER_SIZE)
        return decompress_lzss(compressed, target_size, frame_fill=0x20)
