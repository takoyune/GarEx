"""Entertainment Executive Engine resource archive (CAB/PackDat3) decoder and creator.

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/EntExec/ArcCAB.cs
- Specification: docs/formats/CAB_PACKDAT3.md
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

PACKDAT3_MAGIC = b"PackDat3"
HEADER_SIZE = 0x0C
ENTRY_RECORD_SIZE = 0x10C
NAME_FIELD_SIZE = 0x100
MAX_PACKDAT3_ENTRIES = 0x40000  # 262,144 entries (IsSaneCount upper bound)
UINT32_MAX = 0xFFFFFFFF

_CACHE_KEY_INDEX = "packdat3:index"
_CACHE_KEY_META = "packdat3:meta"

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "flac", "opus", "m4a", "wma", "mid"})
_SCRIPT_EXTS = frozenset({"txt", "scr", "ks", "xml", "json", "csv", "ini", "lua"})


@dataclass(frozen=True)
class _PackDat3EntryMeta:
    name: str
    offset: int
    size: int
    unpacked_size: int


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


def _read_header(reader: BinaryReader) -> tuple[int, int]:
    """Read and validate the PackDat3 header, returning (count, index_end)."""
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"CAB/PackDat3 header truncated (size={file_size})")

    reader.seek(0)
    magic = reader.read_exact(8)
    if magic != PACKDAT3_MAGIC:
        raise CorruptArchiveError(f"Invalid CAB/PackDat3 magic: {magic!r}")

    count = reader.read_i32_le()
    if count <= 0 or count >= MAX_PACKDAT3_ENTRIES:
        raise CorruptArchiveError(f"Invalid CAB/PackDat3 entry count: {count}")

    index_end = HEADER_SIZE + count * ENTRY_RECORD_SIZE
    if index_end > file_size:
        raise CorruptArchiveError(
            f"CAB/PackDat3 index exceeds file length "
            f"(count={count}, index_end={index_end}, file_size={file_size})"
        )
    return count, index_end


def _validate_placement(
    offset: int,
    size: int,
    index_end: int,
    file_size: int,
    label: str,
) -> None:
    if offset < 0 or size < 0 or offset > file_size or size > file_size - offset:
        raise CorruptArchiveError(
            f"CAB/PackDat3 {label} extends beyond file "
            f"(offset={offset}, size={size}, file_size={file_size})"
        )
    if size > 0 and offset < index_end:
        raise CorruptArchiveError(
            f"CAB/PackDat3 {label} overlaps header/index table "
            f"(offset={offset}, size={size}, index_end={index_end})"
        )


def _parse_entry_record(
    raw_record: bytes,
    idx: int,
    index_end: int,
    file_size: int,
) -> _PackDat3EntryMeta:
    name_bytes = raw_record[:NAME_FIELD_SIZE].split(b"\x00", 1)[0]
    if not name_bytes:
        raise CorruptArchiveError(f"CAB/PackDat3 entry #{idx} has an empty filename")

    name = name_bytes.decode("cp932", errors="replace")
    if not name.strip():
        raise CorruptArchiveError(f"CAB/PackDat3 entry #{idx} has a blank filename")

    offset, size, unpacked_size = struct.unpack_from("<III", raw_record, NAME_FIELD_SIZE)
    _validate_placement(offset, size, index_end, file_size, f"entry '{name}' (#{idx})")

    return _PackDat3EntryMeta(
        name=name,
        offset=offset,
        size=size,
        unpacked_size=unpacked_size,
    )


def _read_index(
    reader: BinaryReader,
) -> tuple[list[_PackDat3EntryMeta], dict[tuple[str, int], _PackDat3EntryMeta]]:
    """Parse and validate the PackDat3 directory table, caching on ``reader.cache``."""
    cached_index = reader.cache.get(_CACHE_KEY_INDEX)
    cached_meta = reader.cache.get(_CACHE_KEY_META)
    if cached_index is not None and cached_meta is not None:
        return cached_index, cached_meta

    file_size = reader.length
    count, index_end = _read_header(reader)

    reader.seek(HEADER_SIZE)
    index_bytes = reader.read_exact(count * ENTRY_RECORD_SIZE)

    records: list[_PackDat3EntryMeta] = []
    meta_map: dict[tuple[str, int], _PackDat3EntryMeta] = {}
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
class EntExecPackDat3Format(NativeFormat):
    """Entertainment Executive Engine CAB/PackDat3 resource archive decoder and creator."""

    tag: ClassVar[str] = "CAB/PackDat3"
    description: ClassVar[str] = "Entertainment Executive Engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("cab",)
    aliases: ClassVar[tuple[str, ...]] = ()
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for PackDat3 magic, sane count, index bounds, and valid first entry."""
        if reader.length < HEADER_SIZE + ENTRY_RECORD_SIZE:
            return False
        try:
            _count, index_end = _read_header(reader)
            reader.seek(HEADER_SIZE)
            first_record = reader.read_exact(ENTRY_RECORD_SIZE)
            _parse_entry_record(first_record, 0, index_end, reader.length)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the PackDat3 directory table and return archive metadata and entries."""
        records, _meta_map = _read_index(reader)
        entries = [
            Entry(
                name=meta.name,
                size=meta.unpacked_size if meta.unpacked_size > 0 and meta.unpacked_size != meta.size else meta.size,
                packed_size=meta.size if meta.unpacked_size > 0 and meta.unpacked_size != meta.size else None,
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
        """Read raw entry bytes from the archive (upstream performs no decompression)."""
        _records, meta_map = _read_index(reader)
        meta = meta_map.get((entry.name, entry.offset))
        if meta is None:
            raise CorruptArchiveError(
                f"CAB/PackDat3 entry metadata not found for '{entry.name}' at offset {entry.offset}"
            )

        if meta.size == 0:
            return b""

        if meta.offset < 0 or meta.offset > reader.length or meta.size > reader.length - meta.offset:
            raise CorruptArchiveError(
                f"Entry '{meta.name}' extends beyond CAB/PackDat3 archive bounds "
                f"(offset={meta.offset}, size={meta.size}, file_size={reader.length})"
            )

        reader.seek(meta.offset)
        return reader.read_exact(meta.size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new uncompressed Entertainment Executive Engine CAB/PackDat3 archive."""
        count = len(files)
        if count <= 0 or count >= MAX_PACKDAT3_ENTRIES:
            raise ValueError(
                f"CAB/PackDat3 entry count must be between 1 and {MAX_PACKDAT3_ENTRIES - 1}"
            )

        encoded_items: list[tuple[bytes, bytes]] = []
        cursor = HEADER_SIZE + count * ENTRY_RECORD_SIZE
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name.strip() or "\x00" in clean_name:
                raise ValueError(f"Invalid CAB/PackDat3 entry name: {clean_name!r}")
            raw_name = clean_name.encode("cp932")
            if len(raw_name) > NAME_FIELD_SIZE - 1:
                raise ValueError(
                    f"CAB/PackDat3 entry name exceeds {NAME_FIELD_SIZE - 1} bytes in CP932: "
                    f"{clean_name!r}"
                )

            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > UINT32_MAX:
                raise ValueError(f"CAB/PackDat3 entry '{clean_name}' exceeds uint32 size limit")
            if cursor + len(payload) > UINT32_MAX:
                raise ValueError("CAB/PackDat3 archive exceeds uint32 offset limit")

            encoded_items.append((raw_name, payload))
            cursor += len(payload)

        header = struct.pack("<8si", PACKDAT3_MAGIC, count)
        index = bytearray()
        offset = HEADER_SIZE + count * ENTRY_RECORD_SIZE
        for raw_name, payload in encoded_items:
            size = len(payload)
            rec = bytearray(ENTRY_RECORD_SIZE)
            rec[0 : len(raw_name)] = raw_name
            struct.pack_into("<III", rec, NAME_FIELD_SIZE, offset, size, size)
            index.extend(rec)
            offset += size

        output.seek(0)
        output.write(header)
        output.write(index)
        for _raw_name, payload in encoded_items:
            output.write(payload)
