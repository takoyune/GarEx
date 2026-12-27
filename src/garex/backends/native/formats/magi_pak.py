"""MAGI PAK archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/NitroPlus/ArcPAK.cs
- Specification: docs/formats/PAK_MAGI.md
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader, safe_zlib_decompress
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_HEADER_SIZE = 0x118
_SUPPORTED_VERSIONS = (3, 4)
_MAX_ENTRY_COUNT = 500_000
_MAX_NAME_LENGTH = 65_536
_V4_DIR_SKIP_BYTES = 20  # int64 + int32 + int64
_FILE_RECORD_SIZE = 20  # 5 * uint32
_CACHE_KEY = "pak_magi_pack_map"


def _is_valid_zlib_header(header: bytes) -> bool:
    """Validate RFC 1950 zlib stream header (CMF, FLG)."""
    if len(header) < 2:
        return False
    cmf, flg = header[0], header[1]
    if (cmf & 0x0F) != 8:  # deflate method
        return False
    if (cmf >> 4) > 7:  # window size <= 32 KiB
        return False
    if ((cmf << 8) | flg) % 31 != 0:  # FCHECK
        return False
    return True


def _get_entry_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("png", "bmp", "jpg", "jpeg", "tga", "dds", "npa"):
        return "image"
    if ext in ("wav", "ogg", "mp3", "flac"):
        return "audio"
    if ext in ("txt", "nss", "bin", "xml", "ini", "scr"):
        return "script"
    return "unknown"


@register_format
class MagiPakFormat(NativeFormat):
    """MAGI PAK (v3/v4) resource archive decoder."""

    tag: ClassVar[str] = "PAK/MAGI"
    description: ClassVar[str] = "MAGI resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("pak",)
    aliases: ClassVar[tuple[str, ...]] = ("MAGI/PAK",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for MAGI PAK v3/v4 archive header and zlib index signature."""
        if reader.length < _HEADER_SIZE + 2:
            return False
        try:
            reader.seek(0)
            version = reader.read_i32()
            if version not in _SUPPORTED_VERSIONS:
                return False
            count = reader.read_i32()
            if count <= 0 or count > _MAX_ENTRY_COUNT:
                return False
            reader.seek(0x0C)
            index_size = reader.read_u32()
            if index_size < 2 or _HEADER_SIZE + index_size > reader.length:
                return False
            reader.seek(_HEADER_SIZE)
            zlib_header = reader.read_bytes(2)
            return _is_valid_zlib_header(zlib_header)
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse zlib-compressed directory index of a MAGI PAK v3/v4 archive."""
        if reader.length < _HEADER_SIZE + 2:
            raise CorruptArchiveError(f"File too small for PAK/MAGI header in '{path.name}'")

        reader.seek(0)
        version = reader.read_i32()
        if version not in _SUPPORTED_VERSIONS:
            raise CorruptArchiveError(
                f"Unsupported PAK/MAGI version {version} in '{path.name}' (expected 3 or 4)"
            )

        count = reader.read_i32()
        if count <= 0 or count > _MAX_ENTRY_COUNT:
            raise CorruptArchiveError(f"Invalid entry count {count} in PAK/MAGI '{path.name}'")

        reader.seek(0x0C)
        index_size = reader.read_u32()
        if index_size < 2 or _HEADER_SIZE + index_size > reader.length:
            raise CorruptArchiveError(
                f"Invalid index size {index_size} in PAK/MAGI '{path.name}'"
            )

        base_offset = _HEADER_SIZE + index_size
        reader.seek(_HEADER_SIZE)
        compressed_index = reader.read_bytes(index_size)
        index_data = safe_zlib_decompress(compressed_index)
        idx = BinaryReader(index_data, name=f"{path.name}#index")

        entries: list[Entry] = []
        pack_map: dict[tuple[int, str], tuple[bool, int]] = {}
        cur_dir = ""

        for i in range(count):
            if idx.remaining() < 4:
                raise CorruptArchiveError(
                    f"Truncated index entry {i} (name length) in PAK/MAGI '{path.name}'"
                )
            name_length = idx.read_i32()
            if name_length <= 0 or name_length > _MAX_NAME_LENGTH or name_length > idx.remaining():
                raise CorruptArchiveError(
                    f"Invalid name length {name_length} at entry {i} in PAK/MAGI '{path.name}'"
                )
            name_raw = idx.read_bytes(name_length).split(b"\x00", 1)[0]
            try:
                name = name_raw.decode("cp932")
            except UnicodeDecodeError:
                name = name_raw.decode("utf-8", errors="replace")

            if version > 3:
                if idx.remaining() < 4:
                    raise CorruptArchiveError(
                        f"Truncated index entry {i} (dir flag) in PAK/MAGI '{path.name}'"
                    )
                is_dir = idx.read_i32() != 0
                if is_dir:
                    if idx.remaining() < _V4_DIR_SKIP_BYTES:
                        raise CorruptArchiveError(
                            f"Truncated directory entry {i} in PAK/MAGI '{path.name}'"
                        )
                    cur_dir = name.replace("\\", "/").strip("/")
                    idx.read_bytes(_V4_DIR_SKIP_BYTES)
                    continue
                if cur_dir:
                    name = f"{cur_dir}/{name.replace(chr(92), '/').lstrip('/')}"

            if idx.remaining() < _FILE_RECORD_SIZE:
                raise CorruptArchiveError(
                    f"Truncated index entry {i} (metadata) in PAK/MAGI '{path.name}'"
                )
            rel_offset = idx.read_u32()
            unpacked_size = idx.read_u32()
            idx.read_u32()  # reserved
            is_packed_flag = idx.read_u32()
            packed_size_raw = idx.read_u32()

            offset = base_offset + rel_offset
            is_packed = is_packed_flag != 0 and packed_size_raw != 0
            stored_size = packed_size_raw if is_packed else unpacked_size

            if offset < base_offset or offset > reader.length or offset + stored_size > reader.length:
                raise CorruptArchiveError(
                    f"Entry '{name}' out of bounds (offset=0x{offset:X}, size={stored_size}, "
                    f"file_size={reader.length}) in PAK/MAGI '{path.name}'"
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
        """Extract and optionally zlib-decompress a single entry from a PAK/MAGI archive."""
        pack_map: dict[tuple[int, str], tuple[bool, int]] | None = reader.cache.get(_CACHE_KEY)
        if pack_map is not None and (entry.offset, entry.name) in pack_map:
            is_packed, stored_size = pack_map[(entry.offset, entry.name)]
        else:
            is_packed = entry.is_packed
            stored_size = entry.packed_size if is_packed and entry.packed_size is not None else entry.size

        if entry.offset < 0 or stored_size < 0 or entry.offset + stored_size > reader.length:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' out of bounds (offset=0x{entry.offset:X}, size={stored_size}, "
                f"file_size={reader.length}) in PAK/MAGI '{reader.name}'"
            )

        reader.seek(entry.offset)
        raw = reader.read_bytes(stored_size)
        if is_packed:
            return safe_zlib_decompress(raw)
        return raw
