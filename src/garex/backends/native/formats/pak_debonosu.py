"""PAK/Debonosu archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Debonosu/ArcPAK.cs
- Specification: docs/formats/PAK_DEBONOSU.md
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE, BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_MAGIC = b"PAK\x00"
_MIN_HEADER_SIZE = 12
_INFO_HEADER_SIZE = 0x14  # 20 bytes
_ENTRY_META_SIZE = 0x34  # 52 bytes: <qqqIQQQ
_DIR_FLAG = 0x10
_MAX_ENTRIES = 0x100000
_MAX_DIR_DEPTH = 64
_MAX_NAME_LENGTH = 1024
_DEFAULT_INDEX_OFFSET = 12

_CACHE_KEY_INDEX = "pak_debonosu:index"

_IMAGE_EXTS = frozenset({"png", "bmp", "jpg", "jpeg", "tga", "dds", "gif", "webp"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "flac", "opus", "m4a", "wma", "mid"})
_SCRIPT_EXTS = frozenset({"txt", "scr", "bin", "xml", "json", "csv", "ini", "dat", "lua"})


def _get_entry_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


def _raw_deflate_decompress(data: bytes, max_size: int = DEFAULT_MAX_DECOMPRESS_SIZE) -> bytes:
    """Decompress a raw deflate (-15) stream with strict upper output bound."""
    if max_size < 0 or max_size > DEFAULT_MAX_DECOMPRESS_SIZE:
        raise CorruptArchiveError(
            f"Invalid raw deflate max_size {max_size} (limit {DEFAULT_MAX_DECOMPRESS_SIZE})"
        )
    limit = max_size if max_size > 0 else 1
    try:
        decompressor = zlib.decompressobj(-zlib.MAX_WBITS)
        out = decompressor.decompress(data, max_length=limit)
        if decompressor.unconsumed_tail:
            raise CorruptArchiveError(
                f"Decompressed raw deflate payload exceeds maximum allowed size ({max_size} bytes)"
            )
        tail = decompressor.flush()
        result = out + tail
        if len(result) > max_size:
            raise CorruptArchiveError(
                f"Decompressed raw deflate payload exceeds maximum allowed size ({max_size} bytes)"
            )
        return result
    except zlib.error as exc:
        raise CorruptArchiveError(f"Failed to decompress raw deflate stream: {exc}") from exc


def _raw_deflate_compress(data: bytes) -> bytes:
    """Compress bytes using raw deflate (-15)."""
    compressor = zlib.compressobj(level=6, method=zlib.DEFLATED, wbits=-zlib.MAX_WBITS)
    return compressor.compress(data) + compressor.flush()


def _decode_name(raw: bytes) -> str:
    try:
        return raw.decode("cp932")
    except UnicodeDecodeError:
        return raw.decode("utf-8", errors="replace")


def _read_header(reader: BinaryReader, label: str) -> tuple[int, int, int, int, int, int]:
    """Read and validate the PAK/Debonosu header and index info block.

    Returns ``(index_offset, info_size, root_count, unpacked_size, packed_size, base_offset)``.
    """
    file_size = reader.length
    if file_size < _MIN_HEADER_SIZE:
        raise CorruptArchiveError(f"File too small for PAK/Debonosu header in '{label}'")

    reader.seek(0)
    magic = reader.read_bytes(4)
    if magic != _MAGIC:
        raise CorruptArchiveError(
            f"Invalid PAK/Debonosu magic {magic!r} in '{label}' (expected {_MAGIC!r})"
        )

    index_offset = reader.read_u16()
    reader.read_u32()  # unknown/reserved bytes at 0x06..0x0A
    reserved_u16 = reader.read_u16()
    if reserved_u16 != 0:
        raise CorruptArchiveError(
            f"Invalid reserved uint16 at offset 0x0A ({reserved_u16}) in PAK/Debonosu '{label}'"
        )
    if index_offset < _MIN_HEADER_SIZE or index_offset > file_size:
        raise CorruptArchiveError(
            f"Invalid index_offset {index_offset} in PAK/Debonosu '{label}' (file_size={file_size})"
        )
    if index_offset + _INFO_HEADER_SIZE > file_size:
        raise CorruptArchiveError(
            f"Truncated PAK/Debonosu index info block at offset {index_offset} in '{label}'"
        )

    reader.seek(index_offset)
    info_size, _unknown, root_count, unpacked_size, packed_size = struct.unpack(
        "<IIiII", reader.read_bytes(_INFO_HEADER_SIZE)
    )
    if info_size < _INFO_HEADER_SIZE:
        raise CorruptArchiveError(
            f"Invalid PAK/Debonosu info_size {info_size} (< {_INFO_HEADER_SIZE}) in '{label}'"
        )
    if root_count < 0 or root_count > _MAX_ENTRIES:
        raise CorruptArchiveError(
            f"Invalid PAK/Debonosu root_count {root_count} in '{label}'"
        )
    if unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
        raise CorruptArchiveError(
            f"PAK/Debonosu index unpacked_size {unpacked_size} exceeds limit "
            f"({DEFAULT_MAX_DECOMPRESS_SIZE}) in '{label}'"
        )

    packed_start = index_offset + info_size
    if packed_start > file_size or packed_size > file_size - packed_start:
        raise CorruptArchiveError(
            f"PAK/Debonosu compressed index out of bounds "
            f"(start={packed_start}, size={packed_size}, file_size={file_size}) in '{label}'"
        )

    base_offset = packed_start + packed_size
    return index_offset, info_size, root_count, unpacked_size, packed_size, base_offset


def _read_cstring(buf: bytes, pos: int, label: str) -> tuple[str, int]:
    """Read a null-terminated CP932 string from an in-memory index buffer."""
    end = buf.find(b"\x00", pos)
    if end == -1:
        raise CorruptArchiveError(
            f"Unterminated filename in PAK/Debonosu index at offset {pos} in '{label}'"
        )
    name_len = end - pos
    if name_len > _MAX_NAME_LENGTH:
        raise CorruptArchiveError(
            f"Filename exceeds {_MAX_NAME_LENGTH} bytes in PAK/Debonosu index in '{label}'"
        )
    return _decode_name(buf[pos:end]), end + 1


def _parse_index_entries(
    index_bytes: bytes,
    root_count: int,
    base_offset: int,
    file_size: int,
    label: str,
) -> list[Entry]:
    """Recursively parse the decompressed PAK/Debonosu index tree."""
    entries: list[Entry] = []
    pos = 0
    buf_len = len(index_bytes)
    total_seen = 0

    def _read_dir(prefix: str, count: int, depth: int) -> None:
        nonlocal pos, total_seen
        if depth > _MAX_DIR_DEPTH:
            raise CorruptArchiveError(
                f"Directory nesting depth exceeds {_MAX_DIR_DEPTH} in PAK/Debonosu '{label}'"
            )
        if count < 0 or count > _MAX_ENTRIES:
            raise CorruptArchiveError(
                f"Invalid directory entry count {count} in PAK/Debonosu '{label}'"
            )
        for _ in range(count):
            total_seen += 1
            if total_seen > _MAX_ENTRIES:
                raise CorruptArchiveError(
                    f"Entry count exceeds {_MAX_ENTRIES} in PAK/Debonosu '{label}'"
                )
            if pos + _ENTRY_META_SIZE > buf_len:
                raise CorruptArchiveError(
                    f"Truncated directory record in PAK/Debonosu index at offset {pos} in '{label}'"
                )
            offset, unpacked, packed, flags, _ctime, _atime, _mtime = struct.unpack_from(
                "<qqqIQQQ", index_bytes, pos
            )
            pos += _ENTRY_META_SIZE
            name, pos = _read_cstring(index_bytes, pos, label)
            if not name:
                raise CorruptArchiveError(
                    f"Empty filename in PAK/Debonosu index in '{label}'"
                )
            full_name = f"{prefix}/{name}" if prefix else name

            if flags & _DIR_FLAG:
                _read_dir(full_name, int(unpacked), depth + 1)
            else:
                if offset < 0 or packed < 0 or unpacked < 0:
                    raise CorruptArchiveError(
                        f"Negative entry metadata for '{full_name}' in PAK/Debonosu '{label}'"
                    )
                if unpacked > DEFAULT_MAX_DECOMPRESS_SIZE:
                    raise CorruptArchiveError(
                        f"Entry '{full_name}' unpacked_size {unpacked} exceeds limit "
                        f"({DEFAULT_MAX_DECOMPRESS_SIZE}) in PAK/Debonosu '{label}'"
                    )
                abs_offset = base_offset + offset
                if abs_offset < base_offset or abs_offset > file_size or packed > file_size - abs_offset:
                    raise CorruptArchiveError(
                        f"Entry '{full_name}' out of bounds "
                        f"(offset={abs_offset}, packed={packed}, file_size={file_size}) "
                        f"in PAK/Debonosu '{label}'"
                    )
                entries.append(
                    Entry(
                        name=full_name,
                        size=int(unpacked),
                        packed_size=int(packed),
                        offset=int(abs_offset),
                        type=_get_entry_type(full_name),
                    )
                )

    _read_dir("", root_count, 0)
    return entries


@register_format
class PakDebonosuFormat(NativeFormat):
    """Debonosu Works PAK resource archive decoder and creator."""

    tag: ClassVar[str] = "PAK/Debonosu"
    description: ClassVar[str] = "Debonosu Works resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("pak",)
    aliases: ClassVar[tuple[str, ...]] = ("DEBONOSU/PAK", "DEBONOSU")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Strictly probe for a valid PAK/Debonosu header and compressed index bounds."""
        if reader.length < _MIN_HEADER_SIZE:
            return False
        try:
            _idx_off, _info_sz, root_count, _unpacked_sz, packed_sz, _base_off = _read_header(
                reader, reader.name
            )
            return root_count > 0 and packed_sz > 0
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Decompress and parse the hierarchical PAK/Debonosu directory index."""
        cached: list[Entry] | None = reader.cache.get(_CACHE_KEY_INDEX)
        if cached is not None:
            info = ArchiveInfo(
                format=self.tag,
                description=self.description,
                count=len(cached),
                backend="native",
            )
            return info, list(cached)

        index_offset, info_size, root_count, unpacked_size, packed_size, base_offset = _read_header(
            reader, path.name
        )
        reader.seek(index_offset + info_size)
        packed_index = reader.read_bytes(packed_size)
        max_index_size = unpacked_size if unpacked_size > 0 else DEFAULT_MAX_DECOMPRESS_SIZE
        raw_index = _raw_deflate_decompress(packed_index, max_size=max_index_size)
        if unpacked_size > 0 and len(raw_index) != unpacked_size:
            raise CorruptArchiveError(
                f"PAK/Debonosu index size mismatch in '{path.name}': "
                f"expected {unpacked_size}, got {len(raw_index)}"
            )

        entries = _parse_index_entries(
            raw_index, root_count, base_offset, reader.length, path.name
        )
        reader.cache[_CACHE_KEY_INDEX] = entries

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, list(entries)

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read and raw-deflate decompress a single entry from a PAK/Debonosu archive."""
        packed_size = entry.packed_size if entry.packed_size is not None else entry.size
        if entry.offset < 0 or packed_size < 0 or entry.offset + packed_size > reader.length:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' out of bounds "
                f"(offset={entry.offset}, packed={packed_size}, file_size={reader.length}) "
                f"in PAK/Debonosu '{reader.name}'"
            )
        if entry.size < 0 or entry.size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' unpacked size {entry.size} exceeds limit "
                f"({DEFAULT_MAX_DECOMPRESS_SIZE}) in PAK/Debonosu '{reader.name}'"
            )

        reader.seek(entry.offset)
        compressed = reader.read_bytes(packed_size)
        data = _raw_deflate_decompress(compressed, max_size=entry.size)
        if len(data) != entry.size:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' unpacked size mismatch in PAK/Debonosu '{reader.name}': "
                f"expected {entry.size}, got {len(data)}"
            )
        return data

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a hierarchical PAK/Debonosu archive using raw deflate compression."""
        if not files or len(files) > _MAX_ENTRIES:
            raise ValueError(f"PAK/Debonosu file count must be between 1 and {_MAX_ENTRIES}")

        root: dict[str, dict | bytes] = {}
        for rel_path in files:
            clean = rel_path.replace("\\", "/").lstrip("/")
            if not clean or "\x00" in clean:
                raise ValueError(f"Invalid PAK/Debonosu entry name: {clean!r}")
            parts = [p for p in clean.split("/") if p]
            if not parts:
                raise ValueError(f"Invalid PAK/Debonosu entry name: {clean!r}")
            for part in parts:
                try:
                    encoded = part.encode("cp932")
                except UnicodeEncodeError as exc:
                    raise ValueError(
                        f"PAK/Debonosu entry name is not encodable as cp932: {clean!r}"
                    ) from exc
                if len(encoded) > _MAX_NAME_LENGTH:
                    raise ValueError(
                        f"PAK/Debonosu path component exceeds {_MAX_NAME_LENGTH} bytes: {part!r}"
                    )

            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > DEFAULT_MAX_DECOMPRESS_SIZE:
                raise ValueError(
                    f"PAK/Debonosu entry '{clean}' exceeds maximum size ({DEFAULT_MAX_DECOMPRESS_SIZE})"
                )

            node = root
            for folder in parts[:-1]:
                existing = node.get(folder)
                if existing is None:
                    new_dir: dict[str, dict | bytes] = {}
                    node[folder] = new_dir
                    node = new_dir
                elif isinstance(existing, dict):
                    node = existing
                else:
                    raise ValueError(f"Path conflict between file and directory at '{folder}'")
            leaf = parts[-1]
            if leaf in node:
                raise ValueError(f"Duplicate PAK/Debonosu entry path: '{clean}'")
            node[leaf] = payload

        index_buf = bytearray()
        payload_buf = bytearray()

        def _emit(tree: dict[str, dict | bytes]) -> None:
            for name, value in tree.items():
                name_bytes = name.encode("cp932") + b"\x00"
                if isinstance(value, dict):
                    index_buf.extend(
                        struct.pack("<qqqIQQQ", 0, len(value), 0, _DIR_FLAG, 0, 0, 0)
                    )
                    index_buf.extend(name_bytes)
                    _emit(value)
                else:
                    compressed = _raw_deflate_compress(value)
                    offset = len(payload_buf)
                    index_buf.extend(
                        struct.pack(
                            "<qqqIQQQ",
                            offset,
                            len(value),
                            len(compressed),
                            0,
                            0,
                            0,
                            0,
                        )
                    )
                    index_buf.extend(name_bytes)
                    payload_buf.extend(compressed)

        _emit(root)

        raw_index = bytes(index_buf)
        packed_index = _raw_deflate_compress(raw_index)

        header = struct.pack("<4sH4sH", _MAGIC, _DEFAULT_INDEX_OFFSET, b"\x00\x00\x00\x00", 0)
        info = struct.pack(
            "<IIiII",
            _INFO_HEADER_SIZE,
            0,
            len(root),
            len(raw_index),
            len(packed_index),
        )

        output.seek(0)
        output.write(header)
        output.write(info)
        output.write(packed_index)
        output.write(payload_buf)
