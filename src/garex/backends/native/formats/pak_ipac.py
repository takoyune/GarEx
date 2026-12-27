"""PAK/IPAC archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Ipac/ArcIPAC.cs
- Specification: docs/formats/PAK_IPAC.md
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE, BinaryReader
from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_MAGIC = b"IPAC"
_PACK_MAGIC = b"IEL1"
_HEADER_SIZE = 8
_ENTRY_SIZE = 0x2C
_NAME_SIZE = 0x20
_IEL1_HEADER_SIZE = 8
_CACHE_KEY = "pak_ipac_pack_map"


def _get_entry_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("png", "bmp", "jpg", "jpeg", "tga", "dds", "ies", "iei"):
        return "image"
    if ext in ("wav", "ogg", "mp3", "flac"):
        return "audio"
    if ext in ("txt", "scr", "bin", "xml", "ini", "dat"):
        return "script"
    return "unknown"


def _decode_name(raw: bytes) -> str:
    trimmed = raw.split(b"\x00", 1)[0]
    try:
        return trimmed.decode("cp932")
    except UnicodeDecodeError:
        return trimmed.decode("utf-8", errors="replace")


@register_format
class PakIpacFormat(NativeFormat):
    """BaseUnit IPAC resource archive decoder."""

    tag: ClassVar[str] = "PAK/IPAC"
    description: ClassVar[str] = "IPAC resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("pak",)
    aliases: ClassVar[tuple[str, ...]] = ("IPAC",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Strictly probe for a valid PAK/IPAC header and directory bounds."""
        if reader.length < _HEADER_SIZE:
            return False
        try:
            reader.seek(0)
            if reader.read_bytes(4) != _MAGIC:
                return False
            count = reader.read_i16()
            if count <= 0:
                return False
            index_end = _HEADER_SIZE + count * _ENTRY_SIZE
            if index_end > reader.length:
                return False

            # Validate every directory entry stays within [index_end, file_length].
            reader.seek(_HEADER_SIZE)
            for i in range(count):
                reader.seek(_HEADER_SIZE + i * _ENTRY_SIZE + _NAME_SIZE + 4)
                offset = reader.read_u32()
                size = reader.read_u32()
                if offset < index_end or offset > reader.length or offset + size > reader.length:
                    return False
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the fixed-size PAK/IPAC directory index and inspect IEL1 headers."""
        if reader.length < _HEADER_SIZE:
            raise CorruptArchiveError(f"File too small for PAK/IPAC header in '{path.name}'")

        reader.seek(0)
        magic = reader.read_bytes(4)
        if magic != _MAGIC:
            raise CorruptArchiveError(
                f"Invalid PAK/IPAC magic {magic!r} in '{path.name}' (expected {_MAGIC!r})"
            )

        count = reader.read_i16()
        if count <= 0:
            raise CorruptArchiveError(f"Invalid entry count {count} in PAK/IPAC '{path.name}'")

        index_end = _HEADER_SIZE + count * _ENTRY_SIZE
        if index_end > reader.length:
            raise CorruptArchiveError(
                f"Truncated PAK/IPAC directory ({index_end} > {reader.length}) in '{path.name}'"
            )

        raw_entries: list[tuple[str, int, int]] = []
        reader.seek(_HEADER_SIZE)
        for i in range(count):
            name_raw = reader.read_bytes(_NAME_SIZE)
            reader.read_u32()  # unused/reserved
            offset = reader.read_u32()
            size = reader.read_u32()
            name = _decode_name(name_raw)

            if offset < index_end or offset > reader.length or offset + size > reader.length:
                raise CorruptArchiveError(
                    f"Entry {i} ('{name}') out of bounds (offset=0x{offset:X}, size={size}, "
                    f"index_end=0x{index_end:X}, file_size={reader.length}) in PAK/IPAC '{path.name}'"
                )
            raw_entries.append((name, offset, size))

        entries: list[Entry] = []
        pack_map: dict[tuple[int, str], tuple[bool, int]] = {}
        for name, offset, stored_size in raw_entries:
            is_packed = False
            unpacked_size = stored_size

            if stored_size >= 4:
                reader.seek(offset)
                prefix = reader.read_bytes(4)
                if prefix == _PACK_MAGIC:
                    if stored_size < _IEL1_HEADER_SIZE:
                        raise CorruptArchiveError(
                            f"Truncated IEL1 header ({stored_size} bytes) for entry '{name}' "
                            f"in PAK/IPAC '{path.name}'"
                        )
                    unpacked_size = reader.read_u32()
                    if unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
                        raise CorruptArchiveError(
                            f"IEL1 unpacked size {unpacked_size} for entry '{name}' exceeds limit "
                            f"({DEFAULT_MAX_DECOMPRESS_SIZE} bytes) in PAK/IPAC '{path.name}'"
                        )
                    is_packed = True

            entries.append(
                Entry(
                    name=name,
                    size=unpacked_size,
                    packed_size=stored_size if is_packed else None,
                    offset=offset,
                    type=_get_entry_type(name),
                )
            )
            pack_map[(offset, name)] = (is_packed, stored_size)

        reader.cache[_CACHE_KEY] = pack_map

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read and optionally IEL1/LZSS-decompress an entry from a PAK/IPAC archive."""
        pack_map: dict[tuple[int, str], tuple[bool, int]] | None = reader.cache.get(_CACHE_KEY)
        if pack_map is not None and (entry.offset, entry.name) in pack_map:
            is_packed, stored_size = pack_map[(entry.offset, entry.name)]
        else:
            is_packed = entry.is_packed
            stored_size = entry.packed_size if is_packed and entry.packed_size is not None else entry.size

        if entry.offset < 0 or stored_size < 0 or entry.offset + stored_size > reader.length:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' out of bounds (offset=0x{entry.offset:X}, size={stored_size}, "
                f"file_size={reader.length}) in PAK/IPAC '{reader.name}'"
            )

        reader.seek(entry.offset)
        raw = reader.read_bytes(stored_size)

        if is_packed or (len(raw) >= 4 and raw[:4] == _PACK_MAGIC):
            if len(raw) < _IEL1_HEADER_SIZE or raw[:4] != _PACK_MAGIC:
                raise CorruptArchiveError(
                    f"Invalid or truncated IEL1 header for entry '{entry.name}' in PAK/IPAC '{reader.name}'"
                )
            unpacked_size = int.from_bytes(raw[4:8], "little")
            return decompress_lzss(raw[_IEL1_HEADER_SIZE:], unpacked_size)

        return raw
