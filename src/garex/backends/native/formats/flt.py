"""FrontWing resource archive (.flt) decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/FrontWing/ArcFLT.cs
- Specification: docs/formats/FLT.md
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import (
    DEFAULT_MAX_DECOMPRESS_SIZE,
    BinaryReader,
    safe_zlib_decompress,
)
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

FLT_MAGIC = b"LIB_PACKDATA0000"
HEADER_SIZE = 0x100
ENTRY_RECORD_SIZE = 0x100
NAME_FIELD_SIZE = 0xE8
MAX_FLT_ENTRIES = 0x40000  # 262,144 entries (IsSaneCount upper bound)
UINT32_MAX = 0xFFFFFFFF

_CACHE_KEY_INDEX = "flt:index"
_CACHE_KEY_META = "flt:meta"

_DEFAULT_NAME_KEY = bytes(
    [
        0x00, 0x16, 0xC9, 0x4A, 0x91, 0x04, 0x5E, 0x20, 0x33, 0x14, 0x4B, 0x8A, 0x0A, 0x70, 0x9F, 0x36,
        0xAF, 0x0D, 0x93, 0xB0, 0x2B, 0xFE, 0x29, 0x72, 0x94, 0x99, 0x9B, 0xED, 0xCE, 0xC4, 0xF1, 0xF4,
        0x9C, 0x1B, 0xE0, 0x02, 0x87, 0x82, 0x47, 0xDF, 0xF3, 0xA9, 0xDC, 0xEF, 0x3B, 0xB9, 0xC5, 0x83,
        0xD8, 0x0F, 0x9A, 0xE2, 0xBD, 0x28, 0x9E, 0xAB, 0xB7, 0x3F, 0x75, 0x63, 0x2A, 0x5D, 0x05, 0x4E,
        0x1F, 0xCF, 0x61, 0xAA, 0x10, 0x77, 0xCC, 0x90, 0xD5, 0x43, 0xA6, 0xEC, 0x88, 0x08, 0x97, 0x7A,
        0xF5, 0x42, 0xBA, 0x3A, 0xF6, 0x7D, 0x8F, 0xB5, 0x18, 0x76, 0x40, 0x6D, 0xAC, 0x19, 0x1D, 0x4D,
        0x38, 0x03, 0x8C, 0x01, 0x7B, 0xE7, 0xB3, 0x2F, 0x67, 0xF8, 0x6A, 0x13, 0xAD, 0xF0, 0x5B, 0x7C,
        0x24, 0x6B, 0xC6, 0xC0, 0x06, 0x89, 0x71, 0xDD, 0x23, 0x11, 0x09, 0x1A, 0xF9, 0xC2, 0x31, 0xB1,
        0xBE, 0x8B, 0x6E, 0xFA, 0x48, 0x52, 0xDA, 0x17, 0x21, 0xD9, 0x60, 0x78, 0xA4, 0xA8, 0x26, 0x79,
        0x5C, 0x41, 0xBF, 0xD4, 0x3C, 0x1E, 0x86, 0xA7, 0x6F, 0xB8, 0x2C, 0xD2, 0x57, 0x56, 0x58, 0x66,
        0xE4, 0xCA, 0x55, 0x44, 0xE8, 0x85, 0x53, 0x96, 0x7F, 0x68, 0xC7, 0x73, 0x4C, 0xE6, 0x12, 0xB6,
        0x98, 0xBC, 0xAE, 0xEE, 0xA0, 0xFC, 0x69, 0x62, 0xC1, 0xE3, 0xB2, 0x95, 0xE9, 0x46, 0xCD, 0xD0,
        0x50, 0x15, 0x9D, 0x51, 0x30, 0x5A, 0x64, 0xF7, 0x8E, 0x07, 0xBB, 0xC8, 0xA2, 0x3E, 0xD3, 0x39,
        0xA5, 0x49, 0x5F, 0x3D, 0xD1, 0xCB, 0x0E, 0x54, 0xC3, 0x4F, 0x8D, 0x84, 0xDB, 0x2D, 0x0B, 0xD7,
        0x92, 0x7E, 0xE1, 0xEB, 0x81, 0xFD, 0x25, 0xEA, 0x2E, 0xB4, 0xD6, 0x37, 0xA1, 0xE5, 0x6C, 0x1C,
        0x22, 0x45, 0xF2, 0x65, 0x74, 0x34, 0x35, 0xDE, 0x59, 0x27, 0xA3, 0xFB, 0x0C, 0x80, 0x32, 0xFF,
    ]
)

_XOR_TABLES: tuple[bytes, ...] = tuple(
    bytes(b ^ k for b in range(256)) for k in range(256)
)

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp", "fwgi", "fg"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "flac", "opus", "m4a", "wma", "mid"})
_SCRIPT_EXTS = frozenset({"txt", "scr", "ks", "xml", "json", "csv", "ini", "lua", "csf"})


@dataclass(frozen=True)
class _FltEntryMeta:
    name: str
    offset: int
    size: int
    unpacked_size: int
    is_packed: bool
    is_encrypted: bool


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


def _entry_xor_key(offset: int) -> int:
    """Derive the 8-bit XOR key by folding all 8 bytes of the 64-bit entry offset."""
    key = offset & 0xFFFFFFFFFFFFFFFF
    return (
        key
        ^ (key >> 8)
        ^ (key >> 16)
        ^ (key >> 24)
        ^ (key >> 32)
        ^ (key >> 40)
        ^ (key >> 48)
        ^ (key >> 56)
    ) & 0xFF


def _read_header(reader: BinaryReader) -> tuple[int, bool, int]:
    """Read and validate the FLT header, returning (count, is_encrypted, index_end)."""
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"FLT archive header truncated (size={file_size})")

    reader.seek(0)
    magic = reader.read_exact(16)
    if magic != FLT_MAGIC:
        raise CorruptArchiveError(f"Invalid FLT magic: {magic!r}")

    reader.seek(0x14)
    count = reader.read_i32_le()
    if count <= 0 or count >= MAX_FLT_ENTRIES:
        raise CorruptArchiveError(f"Invalid FLT entry count: {count}")

    reader.seek(0x1C)
    is_encrypted = reader.read_i32_le() == 1

    index_end = HEADER_SIZE + count * ENTRY_RECORD_SIZE
    if index_end > file_size:
        raise CorruptArchiveError(
            f"FLT index exceeds file length (count={count}, index_end={index_end}, file_size={file_size})"
        )
    return count, is_encrypted, index_end


def _validate_placement(
    offset: int,
    size: int,
    index_end: int,
    file_size: int,
    label: str,
) -> None:
    if offset < 0 or size < 0 or offset > file_size or size > file_size - offset:
        raise CorruptArchiveError(
            f"FLT {label} extends beyond file "
            f"(offset={offset}, size={size}, file_size={file_size})"
        )
    if size > 0 and offset < index_end:
        raise CorruptArchiveError(
            f"FLT {label} overlaps header/index table "
            f"(offset={offset}, size={size}, index_end={index_end})"
        )


def _parse_entry_record(
    raw_record: bytes,
    idx: int,
    index_end: int,
    file_size: int,
) -> _FltEntryMeta:
    name_len = 0
    while name_len < NAME_FIELD_SIZE:
        if raw_record[name_len] == 0 and raw_record[name_len + 1] == 0:
            break
        name_len += 2
    if name_len == 0:
        raise CorruptArchiveError(f"FLT entry #{idx} has an empty filename")

    try:
        name = raw_record[:name_len].decode("utf-16-le")
    except UnicodeDecodeError as exc:
        raise CorruptArchiveError(
            f"FLT entry #{idx} has invalid UTF-16LE filename bytes"
        ) from exc

    if not name.strip():
        raise CorruptArchiveError(f"FLT entry #{idx} has a blank filename")

    compression = raw_record[0xEA]
    is_encrypted = raw_record[0xEB] == 1
    size, unpacked_size, offset = struct.unpack_from("<IIq", raw_record, 0xF0)
    is_packed = compression == 1

    _validate_placement(offset, size, index_end, file_size, f"entry '{name}' (#{idx})")

    return _FltEntryMeta(
        name=name,
        offset=offset,
        size=size,
        unpacked_size=unpacked_size,
        is_packed=is_packed,
        is_encrypted=is_encrypted,
    )


def _read_index(reader: BinaryReader) -> tuple[list[_FltEntryMeta], dict[tuple[str, int], _FltEntryMeta]]:
    """Parse and validate the FLT directory table, caching results on ``reader.cache``."""
    cached_index = reader.cache.get(_CACHE_KEY_INDEX)
    cached_meta = reader.cache.get(_CACHE_KEY_META)
    if cached_index is not None and cached_meta is not None:
        return cached_index, cached_meta

    file_size = reader.length
    count, is_encrypted, index_end = _read_header(reader)

    reader.seek(HEADER_SIZE)
    index_bytes = reader.read_exact(count * ENTRY_RECORD_SIZE)
    if is_encrypted:
        index_bytes = index_bytes.translate(_DEFAULT_NAME_KEY)

    records: list[_FltEntryMeta] = []
    meta_map: dict[tuple[str, int], _FltEntryMeta] = {}
    for idx in range(count):
        start = idx * ENTRY_RECORD_SIZE
        meta = _parse_entry_record(
            index_bytes[start : start + ENTRY_RECORD_SIZE],
            idx,
            index_end,
            file_size,
        )
        records.append(meta)
        meta_map[(meta.name, meta.offset)] = meta

    reader.cache[_CACHE_KEY_INDEX] = records
    reader.cache[_CACHE_KEY_META] = meta_map
    return records, meta_map


@register_format
class FrontWingFltFormat(NativeFormat):
    """FrontWing resource archive (.flt) decoder and creator."""

    tag: ClassVar[str] = "FLT"
    description: ClassVar[str] = "FrontWing resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("flt",)
    aliases: ClassVar[tuple[str, ...]] = ("FRONTWING/FLT",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for LIB_PACKDATA0000 magic, sane count, index bounds, and valid first entry."""
        if reader.length < HEADER_SIZE + ENTRY_RECORD_SIZE:
            return False
        try:
            _count, is_encrypted, index_end = _read_header(reader)
            reader.seek(HEADER_SIZE)
            first_record = reader.read_exact(ENTRY_RECORD_SIZE)
            if is_encrypted:
                first_record = first_record.translate(_DEFAULT_NAME_KEY)
            _parse_entry_record(first_record, 0, index_end, reader.length)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the FLT directory table and return archive metadata and entries."""
        records, _meta_map = _read_index(reader)
        entries = [
            Entry(
                name=meta.name,
                size=meta.unpacked_size if meta.is_packed else meta.size,
                packed_size=meta.size if meta.is_packed else None,
                offset=meta.offset,
                type=_detect_type(meta.name),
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
        """Read, optionally XOR-decrypt, and optionally zlib-decompress an FLT entry."""
        _records, meta_map = _read_index(reader)
        meta = meta_map.get((entry.name, entry.offset))
        if meta is None:
            raise CorruptArchiveError(
                f"FLT entry metadata not found for '{entry.name}' at offset {entry.offset}"
            )

        if meta.size == 0:
            return b""

        if meta.offset < 0 or meta.offset > reader.length or meta.size > reader.length - meta.offset:
            raise CorruptArchiveError(
                f"Entry '{meta.name}' extends beyond FLT archive bounds "
                f"(offset={meta.offset}, size={meta.size}, file_size={reader.length})"
            )

        reader.seek(meta.offset)
        data = reader.read_exact(meta.size)

        if meta.is_encrypted:
            key = _entry_xor_key(meta.offset)
            data = data.translate(_XOR_TABLES[key])

        if meta.is_packed:
            if meta.unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
                raise CorruptArchiveError(
                    f"FLT entry '{meta.name}' declared unpacked size "
                    f"({meta.unpacked_size}) exceeds maximum allowed ({DEFAULT_MAX_DECOMPRESS_SIZE})"
                )
            max_out = meta.unpacked_size if meta.unpacked_size > 0 else DEFAULT_MAX_DECOMPRESS_SIZE
            data = safe_zlib_decompress(data, max_size=max_out)

        return data

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new unencrypted, uncompressed FrontWing FLT archive."""
        count = len(files)
        if count <= 0 or count >= MAX_FLT_ENTRIES:
            raise ValueError(f"FLT entry count must be between 1 and {MAX_FLT_ENTRIES - 1}")

        encoded_items: list[tuple[bytes, bytes]] = []
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name.strip() or "\x00" in clean_name:
                raise ValueError(f"Invalid FLT entry name: {clean_name!r}")
            raw_name = clean_name.encode("utf-16-le")
            if len(raw_name) > NAME_FIELD_SIZE - 2:
                raise ValueError(
                    f"FLT entry name exceeds {NAME_FIELD_SIZE - 2} bytes in UTF-16LE: {clean_name!r}"
                )

            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > UINT32_MAX:
                raise ValueError(f"FLT entry '{clean_name}' exceeds uint32 size limit")
            encoded_items.append((raw_name, payload))

        data_start = HEADER_SIZE + count * ENTRY_RECORD_SIZE
        header = bytearray(HEADER_SIZE)
        header[0:16] = FLT_MAGIC
        struct.pack_into("<i", header, 0x14, count)
        struct.pack_into("<i", header, 0x1C, 0)

        index = bytearray()
        cursor = data_start
        for raw_name, payload in encoded_items:
            size = len(payload)
            rec = bytearray(ENTRY_RECORD_SIZE)
            rec[0 : len(raw_name)] = raw_name
            rec[0xEA] = 0
            rec[0xEB] = 0
            struct.pack_into("<IIq", rec, 0xF0, size, size, cursor)
            index.extend(rec)
            cursor += size

        output.seek(0)
        output.write(header)
        output.write(index)
        for _raw_name, payload in encoded_items:
            output.write(payload)
