"""Mirai ACV resource archive (.dat) decoder (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/NonColor/ArcACV.cs
- Specification: docs/formats/ACV.md
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import (
    DEFAULT_MAX_DECOMPRESS_SIZE,
    BinaryReader,
    safe_zlib_decompress,
)
from garex.errors import CorruptArchiveError, EncryptedArchiveError
from garex.models import ArchiveInfo, Entry

ACV_MAGIC = b"ACV1"  # 0x31564341
ACV_MASTER_KEY = 0x8B6A4E5F
HEADER_SIZE = 8
ENTRY_RECORD_SIZE = 21  # uint64 hash + uint8 flags + 3 * uint32 (offset, size, unpacked_size)
MAX_ACV_ENTRIES = 0x40000  # 262,144 entries (IsSaneCount upper bound)

_FLAG_PACKED = 2
_FLAG_HASH_XOR = 6

_CACHE_KEY_INDEX = "acv:index"
_CACHE_KEY_META = "acv:meta"


@dataclass(frozen=True)
class _AcvEntryMeta:
    name: str
    hash_value: int
    flags: int
    offset: int
    size: int
    unpacked_size: int
    is_packed: bool


def _to_i32(value: int) -> int:
    value &= 0xFFFFFFFF
    return value - 0x100000000 if value >= 0x80000000 else value


def _decrypt_data_u32(data: bytes, key: int) -> bytes:
    """XOR 32-bit LE words with ``key``, leaving any trailing 1-3 bytes untouched."""
    key_u32 = key & 0xFFFFFFFF
    dword_count = len(data) // 4
    if dword_count == 0:
        return data

    out = bytearray(data)
    key_bytes = struct.pack("<I", key_u32)
    full_len = dword_count * 4
    for i in range(0, full_len, 4):
        out[i] ^= key_bytes[0]
        out[i + 1] ^= key_bytes[1]
        out[i + 2] ^= key_bytes[2]
        out[i + 3] ^= key_bytes[3]
    return bytes(out)


def _read_header(reader: BinaryReader) -> tuple[int, int]:
    """Read and validate the ACV header, returning ``(count, index_end)``."""
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"ACV archive header truncated (size={file_size})")

    reader.seek(0)
    magic = reader.read_exact(4)
    if magic != ACV_MAGIC:
        raise CorruptArchiveError(f"Invalid ACV signature: {magic!r}")

    count = _to_i32(reader.read_u32_le() ^ ACV_MASTER_KEY)
    if count <= 0 or count >= MAX_ACV_ENTRIES:
        raise CorruptArchiveError(f"Invalid ACV entry count: {count}")

    index_end = HEADER_SIZE + count * ENTRY_RECORD_SIZE
    if index_end > file_size:
        raise CorruptArchiveError(
            f"ACV index exceeds file length (count={count}, index_end={index_end}, file_size={file_size})"
        )
    return count, index_end


def _read_index(reader: BinaryReader) -> tuple[list[_AcvEntryMeta], dict[tuple[str, int], _AcvEntryMeta]]:
    """Parse and validate the ACV directory table, caching results on ``reader.cache``."""
    cached_index = reader.cache.get(_CACHE_KEY_INDEX)
    cached_meta = reader.cache.get(_CACHE_KEY_META)
    if cached_index is not None and cached_meta is not None:
        return cached_index, cached_meta

    file_size = reader.length
    count, index_end = _read_header(reader)

    reader.seek(HEADER_SIZE)
    index_bytes = reader.read_exact(count * ENTRY_RECORD_SIZE)

    records: list[_AcvEntryMeta] = []
    meta_map: dict[tuple[str, int], _AcvEntryMeta] = {}
    for idx in range(count):
        base = idx * ENTRY_RECORD_SIZE
        hash_val, raw_flags, raw_offset, raw_size, raw_unpacked = struct.unpack_from(
            "<QBIII", index_bytes, base
        )
        hash_lo32 = hash_val & 0xFFFFFFFF
        flags = raw_flags ^ (hash_val & 0xFF)
        is_packed = (flags & _FLAG_PACKED) != 0

        if not is_packed:
            raise EncryptedArchiveError(
                "ACV archive contains unpacked entries whose metadata requires "
                "an external 'non color' filename map (NCFileMap.dat / game scheme)"
            )

        offset = (raw_offset ^ hash_lo32 ^ ACV_MASTER_KEY) & 0xFFFFFFFF
        size = (raw_size ^ hash_lo32) & 0xFFFFFFFF
        unpacked_size = (raw_unpacked ^ hash_lo32) & 0xFFFFFFFF

        if offset > file_size or size > file_size - offset:
            raise CorruptArchiveError(
                f"ACV entry #{idx} extends beyond file "
                f"(offset={offset}, size={size}, file_size={file_size})"
            )
        if size > 0 and offset < index_end:
            raise CorruptArchiveError(
                f"ACV entry #{idx} overlaps header/index table "
                f"(offset={offset}, size={size}, index_end={index_end})"
            )

        name = f"{idx:05d}#{hash_val:08X}"
        meta = _AcvEntryMeta(
            name=name,
            hash_value=hash_val,
            flags=flags,
            offset=offset,
            size=size,
            unpacked_size=unpacked_size,
            is_packed=is_packed,
        )
        records.append(meta)
        meta_map[(name, offset)] = meta

    reader.cache[_CACHE_KEY_INDEX] = records
    reader.cache[_CACHE_KEY_META] = meta_map
    return records, meta_map


@register_format
class MiraiAcvFormat(NativeFormat):
    """Mirai ACV resource archive (.dat) decoder."""

    tag: ClassVar[str] = "ACV"
    description: ClassVar[str] = "Mirai resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("dat",)
    aliases: ClassVar[tuple[str, ...]] = ()
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for ACV1 magic, sane XOR-decoded count, and complete index table."""
        if reader.length < HEADER_SIZE + ENTRY_RECORD_SIZE:
            return False
        try:
            _read_header(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the ACV directory table and return archive metadata and entries."""
        records, _meta_map = _read_index(reader)
        entries = [
            Entry(
                name=meta.name,
                size=meta.unpacked_size if meta.is_packed else meta.size,
                packed_size=meta.size if meta.is_packed else None,
                offset=meta.offset,
                type="unknown",
            )
            for meta in records
        ]
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read, optionally XOR-decrypt, and zlib-decompress a packed ACV entry."""
        _records, meta_map = _read_index(reader)
        meta = meta_map.get((entry.name, entry.offset))
        if meta is None:
            raise CorruptArchiveError(
                f"ACV entry metadata not found for '{entry.name}' at offset {entry.offset}"
            )

        if not meta.is_packed:
            raise EncryptedArchiveError(
                f"ACV entry '{meta.name}' is unpacked and requires an external filename map"
            )

        if meta.size == 0:
            return b""

        if meta.offset < 0 or meta.offset > reader.length or meta.size > reader.length - meta.offset:
            raise CorruptArchiveError(
                f"Entry '{meta.name}' extends beyond ACV archive bounds "
                f"(offset={meta.offset}, size={meta.size}, file_size={reader.length})"
            )

        reader.seek(meta.offset)
        data = reader.read_exact(meta.size)

        if meta.flags == _FLAG_HASH_XOR:
            data = _decrypt_data_u32(data, meta.hash_value & 0xFFFFFFFF)

        if meta.unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"ACV entry '{meta.name}' declared unpacked size "
                f"({meta.unpacked_size}) exceeds maximum allowed ({DEFAULT_MAX_DECOMPRESS_SIZE})"
            )
        max_out = meta.unpacked_size if meta.unpacked_size > 0 else DEFAULT_MAX_DECOMPRESS_SIZE
        return safe_zlib_decompress(data, max_size=max_out)
