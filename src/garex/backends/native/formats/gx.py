"""Scoop resource archive (.gx, .fx, .vx) decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Scoop/ArcGX.cs
- Specification: docs/formats/GX.md
"""

from __future__ import annotations

import struct
import zlib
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

GX_MAGIC = b"PARROT1.0"
GX_MAGIC_LEN = len(GX_MAGIC)  # 9 bytes
HEADER_SIZE = 0x10  # 9B magic + 1B pad + int16 count + uint32 index_size
ENTRY_RECORD_SIZE = 0x12  # 18 bytes: <HIIII
MAX_GX_ENTRIES = 0x7FFF  # int16 signed max (32,767)
UINT32_MAX = 0xFFFFFFFF

COMPRESSION_STORED = 0
COMPRESSION_ZLIB = 2

_CACHE_KEY_INDEX = "gx:index"
_CACHE_KEY_META = "gx:meta"

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "flac", "opus", "m4a", "wma", "mid"})
_SCRIPT_EXTS = frozenset({"txt", "scr", "ks", "xml", "json", "csv", "ini", "lua"})


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


def _read_header(reader: BinaryReader) -> tuple[int, int, int]:
    """Read and validate the 16-byte GX header, returning ``(count, index_size, table_end)``."""
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"GX archive header truncated (size={file_size})")

    reader.seek(0)
    raw_header = reader.read_exact(HEADER_SIZE)
    if raw_header[:GX_MAGIC_LEN] != GX_MAGIC:
        raise CorruptArchiveError(f"Invalid GX magic: {raw_header[:GX_MAGIC_LEN]!r}")

    count, index_size = struct.unpack_from("<hI", raw_header, 0x0A)
    if count <= 0 or count > MAX_GX_ENTRIES:
        raise CorruptArchiveError(f"Invalid GX entry count: {count}")

    table_end = HEADER_SIZE + count * ENTRY_RECORD_SIZE
    if index_size < table_end or index_size > file_size:
        raise CorruptArchiveError(
            f"Invalid GX index_size={index_size} (table_end={table_end}, file_size={file_size})"
        )
    return count, index_size, table_end


def _read_entry_name(
    index_buf: bytes,
    name_offset: int,
    table_end: int,
    index_size: int,
    entry_index: int,
) -> str:
    """Decode a null-terminated CP932 filename located within ``[table_end, index_size)``."""
    if name_offset < table_end or name_offset >= index_size:
        raise CorruptArchiveError(
            f"GX entry #{entry_index} name_offset {name_offset} out of bounds "
            f"[{table_end}, {index_size})"
        )

    nul_pos = index_buf.find(b"\x00", name_offset, index_size)
    if nul_pos == -1:
        raw_name = index_buf[name_offset:index_size]
    else:
        raw_name = index_buf[name_offset:nul_pos]

    try:
        name = raw_name.decode("cp932")
    except UnicodeDecodeError as exc:
        raise CorruptArchiveError(
            f"GX entry #{entry_index} has invalid CP932 filename bytes"
        ) from exc

    if not name.strip():
        raise CorruptArchiveError(f"GX entry #{entry_index} has an empty or blank filename")
    return name


def _validate_entry_placement(
    offset: int,
    size: int,
    unpacked_size: int,
    is_packed: bool,
    index_size: int,
    file_size: int,
    label: str,
) -> None:
    """Validate entry bounds against archive size, index region, and decompression cap."""
    if offset < 0 or size < 0 or offset > file_size or size > file_size - offset:
        raise CorruptArchiveError(
            f"GX {label} extends beyond file "
            f"(offset={offset}, size={size}, file_size={file_size})"
        )
    if size > 0 and offset < index_size:
        raise CorruptArchiveError(
            f"GX {label} overlaps header/index table "
            f"(offset={offset}, size={size}, index_size={index_size})"
        )
    if is_packed and unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
        raise CorruptArchiveError(
            f"GX {label} unpacked_size {unpacked_size} exceeds maximum allowed size "
            f"({DEFAULT_MAX_DECOMPRESS_SIZE} bytes)"
        )


def _read_index(
    reader: BinaryReader,
) -> list[tuple[str, int, int, int, bool]]:
    """Parse and validate the GX directory and name table, caching on ``reader.cache``.

    Returns tuples of ``(name, offset, packed_size, unpacked_size, is_packed)``.
    """
    cached = reader.cache.get(_CACHE_KEY_INDEX)
    if cached is not None:
        return cached

    file_size = reader.length
    count, index_size, table_end = _read_header(reader)

    reader.seek(0)
    index_buf = reader.read_exact(index_size)

    records: list[tuple[str, int, int, int, bool]] = []
    meta_map: dict[tuple[str, int], tuple[int, int, bool]] = {}
    pos = HEADER_SIZE

    for idx in range(count):
        compression, name_offset, offset, size, unpacked_size = struct.unpack_from(
            "<HIIII", index_buf, pos
        )
        pos += ENTRY_RECORD_SIZE
        name = _read_entry_name(index_buf, name_offset, table_end, index_size, idx)
        is_packed = compression > 1
        _validate_entry_placement(
            offset,
            size,
            unpacked_size,
            is_packed,
            index_size,
            file_size,
            f"entry '{name}' (#{idx})",
        )
        records.append((name, offset, size, unpacked_size, is_packed))
        meta_map[(name, offset)] = (size, unpacked_size, is_packed)

    reader.cache[_CACHE_KEY_INDEX] = records
    reader.cache[_CACHE_KEY_META] = meta_map
    return records


@register_format
class ScoopGxFormat(NativeFormat):
    """Scoop resource archive (.gx, .fx, .vx) decoder and creator."""

    tag: ClassVar[str] = "GX"
    description: ClassVar[str] = "Scoop resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("gx", "fx", "vx")
    aliases: ClassVar[tuple[str, ...]] = ("SCOOP/GX",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for PARROT1.0 header, sane count, index bounds, and valid first entry."""
        if reader.length < HEADER_SIZE + ENTRY_RECORD_SIZE:
            return False
        try:
            _count, index_size, table_end = _read_header(reader)
            reader.seek(0)
            index_buf = reader.read_exact(index_size)
            compression, name_offset, offset, size, unpacked_size = struct.unpack_from(
                "<HIIII", index_buf, HEADER_SIZE
            )
            name = _read_entry_name(index_buf, name_offset, table_end, index_size, 0)
            _validate_entry_placement(
                offset,
                size,
                unpacked_size,
                compression > 1,
                index_size,
                reader.length,
                f"entry '{name}' (#0)",
            )
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the GX directory table and return archive metadata and entries."""
        records = _read_index(reader)
        entries = [
            Entry(
                name=name,
                size=unpacked_size if is_packed else packed_size,
                packed_size=packed_size if is_packed else None,
                offset=offset,
                type=_detect_type(name),
            )
            for name, offset, packed_size, unpacked_size, is_packed in records
        ]
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read and optionally zlib-decompress a GX entry with strict bounds checks."""
        meta_map: dict[tuple[str, int], tuple[int, int, bool]] | None = reader.cache.get(
            _CACHE_KEY_META
        )
        if meta_map is None:
            _read_index(reader)
            meta_map = reader.cache.get(_CACHE_KEY_META)

        meta = meta_map.get((entry.name, entry.offset)) if meta_map is not None else None
        if meta is not None:
            packed_size, unpacked_size, is_packed = meta
        else:
            is_packed = entry.is_packed
            packed_size = entry.packed_size if entry.packed_size is not None else entry.size
            unpacked_size = entry.size

        if packed_size < 0 or unpacked_size < 0:
            raise CorruptArchiveError(f"Negative size for GX entry '{entry.name}'")
        if packed_size == 0:
            if unpacked_size != 0:
                raise CorruptArchiveError(
                    f"GX entry '{entry.name}' has zero packed_size but unpacked_size={unpacked_size}"
                )
            return b""
        if (
            entry.offset < HEADER_SIZE + ENTRY_RECORD_SIZE
            or entry.offset > reader.length
            or packed_size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond GX archive bounds "
                f"(offset={entry.offset}, packed_size={packed_size}, file_size={reader.length})"
            )

        reader.seek(entry.offset)
        raw = reader.read_exact(packed_size)
        if not is_packed:
            return raw

        if unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"GX entry '{entry.name}' unpacked_size {unpacked_size} exceeds maximum allowed size "
                f"({DEFAULT_MAX_DECOMPRESS_SIZE} bytes)"
            )
        max_out = max(unpacked_size, 1) if unpacked_size == 0 else unpacked_size
        decompressed = safe_zlib_decompress(raw, max_size=max_out)
        if len(decompressed) != unpacked_size:
            raise CorruptArchiveError(
                f"GX decompressed size mismatch for entry '{entry.name}': "
                f"expected {unpacked_size}, got {len(decompressed)}"
            )
        return decompressed

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new Scoop GX (PARROT1.0) archive with automatic zlib compression."""
        count = len(files)
        if count <= 0 or count > MAX_GX_ENTRIES:
            raise ValueError(f"GX entry count must be between 1 and {MAX_GX_ENTRIES}")

        table_end = HEADER_SIZE + count * ENTRY_RECORD_SIZE
        name_table = bytearray()
        prepared: list[tuple[int, int, bytes, int]] = []

        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name.strip() or "\x00" in clean_name:
                raise ValueError(f"Invalid GX entry name: {clean_name!r}")
            try:
                raw_name = clean_name.encode("cp932")
            except UnicodeEncodeError as exc:
                raise ValueError(
                    f"GX entry name is not encodable as cp932: {clean_name!r}"
                ) from exc

            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            raw_payload = full_path.read_bytes()
            unpacked_size = len(raw_payload)
            if unpacked_size > UINT32_MAX:
                raise ValueError(f"GX entry '{clean_name}' exceeds uint32 size limit")

            if unpacked_size > 0:
                compressed = zlib.compress(raw_payload)
                if len(compressed) < unpacked_size:
                    comp_flag = COMPRESSION_ZLIB
                    stored = compressed
                else:
                    comp_flag = COMPRESSION_STORED
                    stored = raw_payload
            else:
                comp_flag = COMPRESSION_STORED
                stored = b""

            if len(stored) > UINT32_MAX:
                raise ValueError(f"GX entry '{clean_name}' exceeds uint32 packed size limit")

            name_offset = table_end + len(name_table)
            name_table.extend(raw_name + b"\x00")
            prepared.append((comp_flag, name_offset, stored, unpacked_size))

        index_size = table_end + len(name_table)
        if index_size > UINT32_MAX:
            raise ValueError("GX index table exceeds uint32 size limit")

        index = bytearray()
        cursor = index_size
        for comp_flag, name_offset, stored, unpacked_size in prepared:
            size = len(stored)
            if cursor + size > UINT32_MAX:
                raise ValueError("GX archive exceeds uint32 offset limit")
            index.extend(struct.pack("<HIIII", comp_flag, name_offset, cursor, size, unpacked_size))
            cursor += size

        output.seek(0)
        output.write(GX_MAGIC + b"\x00" + struct.pack("<hI", count, index_size))
        output.write(index)
        output.write(name_table)
        for _comp_flag, _name_offset, stored, _unpacked_size in prepared:
            if stored:
                output.write(stored)
