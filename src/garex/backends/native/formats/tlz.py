"""Otemoto TLZ1 (.tlz) resource archive implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Otemoto/ArcTLZ.cs
- Specification: docs/formats/TLZ.md
"""

from __future__ import annotations

import os
import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

TLZ_MAGIC = b"TLZ1"
HEADER_SIZE = 0x10
ENTRY_HEADER_SIZE = 0x10
MAX_NAME_LENGTH = 0x100
MAX_TLZ_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)
MAX_UINT32 = 0xFFFFFFFF

_CACHE_KEY = "tlz_meta"
_HEADER_STRUCT = struct.Struct("<4sIIi")
_ENTRY_HEADER_STRUCT = struct.Struct("<IIII")


def _classify_entry_type(name: str) -> str:
    """Map contained Otemoto extensions to Garex entry types."""
    ext = os.path.splitext(name)[1].lower()
    if ext == ".bmp":
        return "image"
    if ext in (".scr", ".snr"):
        return "script"
    return ""


def _parse_index(reader: BinaryReader) -> tuple[list[Entry], dict[tuple[str, int], tuple[int, bool]]]:
    """Read and strictly validate the TLZ1 header and variable-length directory."""
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"TLZ archive header truncated (size={file_size})")

    reader.seek(0)
    magic, index_offset, _reserved, count = _HEADER_STRUCT.unpack(
        reader.read_exact(HEADER_SIZE)
    )
    if magic != TLZ_MAGIC:
        raise CorruptArchiveError(f"Invalid TLZ signature: {magic!r}")
    if count <= 0 or count >= MAX_TLZ_ENTRIES:
        raise CorruptArchiveError(f"Invalid TLZ entry count: {count}")
    if index_offset < HEADER_SIZE or index_offset >= file_size:
        raise CorruptArchiveError(
            f"Invalid TLZ index_offset {index_offset} for file_size {file_size}"
        )

    entries: list[Entry] = []
    meta: dict[tuple[str, int], tuple[int, bool]] = {}
    pos = index_offset

    for i in range(count):
        if pos > file_size - ENTRY_HEADER_SIZE:
            raise CorruptArchiveError(
                f"TLZ index entry {i} header truncated at offset {pos} (file_size={file_size})"
            )

        reader.seek(pos)
        unpacked_size, packed_size, entry_offset, name_length = _ENTRY_HEADER_STRUCT.unpack(
            reader.read_exact(ENTRY_HEADER_SIZE)
        )
        pos += ENTRY_HEADER_SIZE

        if entry_offset > file_size or packed_size > file_size - entry_offset:
            raise CorruptArchiveError(
                f"TLZ entry {i} out of bounds "
                f"(offset={entry_offset}, packed_size={packed_size}, file_size={file_size})"
            )
        if packed_size > 0 and entry_offset < HEADER_SIZE:
            raise CorruptArchiveError(
                f"TLZ entry {i} payload overlaps header (offset={entry_offset})"
            )

        if name_length == 0 or name_length > MAX_NAME_LENGTH:
            raise CorruptArchiveError(
                f"Invalid TLZ entry {i} name_length {name_length} (must be 1..{MAX_NAME_LENGTH})"
            )
        if name_length > file_size - pos:
            raise CorruptArchiveError(
                f"TLZ entry {i} name truncated at offset {pos} "
                f"(name_length={name_length}, file_size={file_size})"
            )

        raw_name = reader.read_exact(name_length)
        pos += name_length

        null_pos = raw_name.find(b"\x00")
        if null_pos != -1:
            raw_name = raw_name[:null_pos]
        name = raw_name.decode("cp932", errors="replace")
        if not name:
            raise CorruptArchiveError(f"Empty TLZ entry name at index {i}")

        is_packed = unpacked_size != packed_size
        entries.append(
            Entry(
                name=name,
                size=unpacked_size,
                packed_size=packed_size if is_packed else None,
                offset=entry_offset,
                type=_classify_entry_type(name),
            )
        )
        meta[(name, entry_offset)] = (packed_size, is_packed)

    return entries, meta


@register_format
class TlzFormat(NativeFormat):
    """Otemoto resource archive (TLZ1) decoder and creator."""

    tag: ClassVar[str] = "TLZ"
    description: ClassVar[str] = "Otemoto resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("tlz",)
    aliases: ClassVar[tuple[str, ...]] = ("TLZ1", "OTEMOTO/TLZ")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for 'TLZ1' magic, valid header fields, and well-formed directory."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            _parse_index(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the TLZ1 directory table and cache per-entry metadata on the reader."""
        entries, meta = _parse_index(reader)
        reader.cache[_CACHE_KEY] = meta
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract and optionally LZSS-decompress a single TLZ1 entry."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")

        meta = reader.cache.get(_CACHE_KEY)
        if isinstance(meta, dict) and (entry.name, entry.offset) in meta:
            stored_size, is_packed = meta[(entry.name, entry.offset)]
        elif entry.packed_size is not None:
            stored_size = entry.packed_size
            is_packed = entry.packed_size != entry.size
        else:
            stored_size = entry.size
            is_packed = False

        if stored_size < 0:
            raise CorruptArchiveError(
                f"Negative stored size {stored_size} for entry '{entry.name}'"
            )
        if (
            entry.offset < 0
            or entry.offset > reader.length
            or stored_size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond TLZ archive bounds "
                f"(offset={entry.offset}, stored_size={stored_size}, file_size={reader.length})"
            )

        if stored_size == 0:
            if is_packed and entry.size > 0:
                raise CorruptArchiveError(
                    f"Compressed TLZ entry '{entry.name}' has zero stored size "
                    f"but expects {entry.size} unpacked bytes"
                )
            return b""

        reader.seek(entry.offset)
        raw = reader.read_exact(stored_size)

        if not is_packed:
            return raw

        decompressed = decompress_lzss(
            raw,
            uncompressed_size=entry.size,
            frame_size=0x1000,
            frame_init_pos=0xFEE,
            frame_fill=0,
        )
        if len(decompressed) != entry.size:
            raise CorruptArchiveError(
                f"Decompressed TLZ entry '{entry.name}' size mismatch "
                f"(expected {entry.size}, got {len(decompressed)})"
            )
        return decompressed

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create an uncompressed TLZ1 archive from the given sequence of input files."""
        count = len(files)
        if count <= 0 or count >= MAX_TLZ_ENTRIES:
            raise ValueError(
                f"TLZ1 archive entry count must be in 1..{MAX_TLZ_ENTRIES - 1}, got {count}"
            )

        payload_chunks: list[bytes] = []
        index_chunks: list[bytes] = []
        offset = HEADER_SIZE

        for rel_path in files:
            base_name = os.path.basename(rel_path)
            if not base_name:
                raise ValueError(f"Invalid empty TLZ1 entry name for path: {rel_path!r}")
            name_bytes = base_name.encode("cp932")
            if not name_bytes or len(name_bytes) > MAX_NAME_LENGTH:
                raise ValueError(
                    f"TLZ1 entry name '{base_name}' encoded length {len(name_bytes)} "
                    f"must be in 1..{MAX_NAME_LENGTH} bytes"
                )

            full_path = (base_dir / rel_path) if base_dir is not None else Path(rel_path)
            content = full_path.read_bytes()
            size = len(content)

            if offset > MAX_UINT32 or size > MAX_UINT32 or offset + size > MAX_UINT32:
                raise ValueError(
                    f"TLZ1 archive exceeds 32-bit offset/size limit at '{rel_path}'"
                )

            index_chunks.append(
                _ENTRY_HEADER_STRUCT.pack(size, size, offset, len(name_bytes)) + name_bytes
            )
            payload_chunks.append(content)
            offset += size

        index_offset = offset
        if index_offset > MAX_UINT32:
            raise ValueError("TLZ1 archive index_offset exceeds 32-bit limit")

        output.seek(0)
        output.write(_HEADER_STRUCT.pack(TLZ_MAGIC, index_offset, 0, count))
        for chunk in payload_chunks:
            if chunk:
                output.write(chunk)
        for rec in index_chunks:
            output.write(rec)
