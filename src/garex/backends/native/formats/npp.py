"""Nitro+ NPP (.npp) resource archive decoder (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/NitroPlus/ArcNPP.cs
- Specification: docs/formats/NPP.md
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

NPP_MAGIC = b"nitP"  # 0x5074696E uint32 LE
NPP_HEADER_SIZE = 8
NPP_ENTRY_SIZE = 0x90
MAX_NPP_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)
_CACHE_KEY = "npp_entry_meta"

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "flac", "wma", "mid"})
_SCRIPT_EXTS = frozenset({"nss", "nsb", "txt", "ini", "xml", "json", "cfg"})


def _detect_type(name: str) -> str:
    """Classify an entry type heuristically from its filename extension."""
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return ""


def _decode_fixed_cstr(raw: bytes, encoding: str = "cp932") -> str:
    """Decode a null-terminated fixed-length string buffer."""
    null_pos = raw.find(b"\x00")
    if null_pos != -1:
        raw = raw[:null_pos]
    return raw.decode(encoding, errors="replace")


def _combine_path(subdir: str, name: str) -> str:
    """Combine subdirectory and filename into a normalized POSIX-style entry path."""
    clean_subdir = subdir.replace("\\", "/").strip("/")
    clean_name = name.replace("\\", "/").lstrip("/")
    if not clean_name:
        raise CorruptArchiveError("NPP entry has an empty filename")
    return f"{clean_subdir}/{clean_name}" if clean_subdir else clean_name


def _read_index(reader: BinaryReader) -> list[tuple[str, int, int, int, bool]]:
    """Read and strictly validate the NPP header and directory table.

    Returns a list of ``(full_name, offset, size, unpacked_size, is_packed)`` tuples.
    Raises ``CorruptArchiveError`` on invalid magic, counts, or entry bounds.
    """
    file_size = reader.length
    if file_size < NPP_HEADER_SIZE:
        raise CorruptArchiveError(f"NPP archive header truncated (size={file_size})")

    reader.seek(0)
    magic = reader.read_exact(4)
    if magic != NPP_MAGIC:
        raise CorruptArchiveError(f"Invalid NPP archive signature: {magic!r}")

    count = reader.read_i32_le()
    if count <= 0 or count >= MAX_NPP_ENTRIES:
        raise CorruptArchiveError(f"Invalid NPP entry count: {count}")

    table_size = count * NPP_ENTRY_SIZE
    data_offset = NPP_HEADER_SIZE + table_size
    if data_offset > file_size:
        raise CorruptArchiveError(
            f"NPP index table extends beyond file (data_offset={data_offset}, file_size={file_size})"
        )

    raw_table = reader.read_exact(table_size)
    records: list[tuple[str, int, int, int, bool]] = []
    for idx in range(count):
        base = idx * NPP_ENTRY_SIZE
        offset, size, unpacked_size, flags = struct.unpack_from("<IIIh", raw_table, base)
        is_packed = flags != 0

        if offset < data_offset or offset + size > file_size:
            raise CorruptArchiveError(
                f"NPP entry #{idx} out of bounds "
                f"(offset={offset}, size={size}, data_offset={data_offset}, file_size={file_size})"
            )
        if is_packed and unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"NPP entry #{idx} unpacked_size {unpacked_size} exceeds limit ({DEFAULT_MAX_DECOMPRESS_SIZE} bytes)"
            )

        subdir = _decode_fixed_cstr(raw_table[base + 0x10 : base + 0x50])
        name = _decode_fixed_cstr(raw_table[base + 0x50 : base + 0x90])
        full_name = _combine_path(subdir, name)
        records.append((full_name, offset, size, unpacked_size, is_packed))

    return records


def _get_entry_meta(reader: BinaryReader) -> dict[tuple[str, int], tuple[int, int, int, bool]]:
    """Retrieve or populate per-reader NPP entry metadata cache."""
    cached = reader.cache.get(_CACHE_KEY)
    if isinstance(cached, dict):
        return cached
    records = _read_index(reader)
    meta = {
        (full_name, offset): (offset, size, unpacked_size, is_packed)
        for full_name, offset, size, unpacked_size, is_packed in records
    }
    reader.cache[_CACHE_KEY] = meta
    return meta


@register_format
class NppFormat(NativeFormat):
    """Nitro+ NPP resource archive decoder."""

    tag: ClassVar[str] = "NPP"
    description: ClassVar[str] = "Nitro+ resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("npp",)
    aliases: ClassVar[tuple[str, ...]] = ("NITRO/NPP",)
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for 'nitP' magic, sane entry count, and valid entry placement."""
        if reader.length < NPP_HEADER_SIZE:
            return False
        try:
            _read_index(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all entries in the NPP archive and cache packing metadata on reader."""
        records = _read_index(reader)
        reader.cache[_CACHE_KEY] = {
            (full_name, offset): (offset, size, unpacked_size, is_packed)
            for full_name, offset, size, unpacked_size, is_packed in records
        }

        entries = [
            Entry(
                name=full_name,
                size=unpacked_size if is_packed else size,
                packed_size=size if is_packed else None,
                offset=offset,
                type=_detect_type(full_name),
            )
            for full_name, offset, size, unpacked_size, is_packed in records
        ]

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract and optionally LZSS-decompress an NPP archive entry."""
        meta_map = _get_entry_meta(reader)
        meta = meta_map.get((entry.name, entry.offset))
        if meta is None:
            raise CorruptArchiveError(f"NPP entry '{entry.name}' not found in archive index")

        offset, packed_size, unpacked_size, is_packed = meta
        if offset < 0 or packed_size < 0 or offset + packed_size > reader.length:
            raise CorruptArchiveError(
                f"NPP entry '{entry.name}' extends beyond archive bounds "
                f"(offset={offset}, size={packed_size}, file_size={reader.length})"
            )

        if not is_packed:
            if packed_size == 0:
                return b""
            reader.seek(offset)
            return reader.read_exact(packed_size)

        if unpacked_size == 0:
            return b""
        reader.seek(offset)
        raw = reader.read_exact(packed_size)
        return decompress_lzss(raw, uncompressed_size=unpacked_size)
