"""Morning TTD (.FRC) resource archive implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Morning/ArcTTD.cs
- Specification: docs/formats/TTD.md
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

TTD_MAGIC = b".FRC"
DSFF_MAGIC = b"DSFF"
HEADER_SIZE = 0x14
ENTRY_SIZE = 0x2C
NAME_OFFSET = 0x0C
NAME_SIZE = 0x20
MAX_TTD_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)
MAX_UINT32 = 0xFFFFFFFF

_CACHE_KEY = "ttd_meta"
_HEADER_STRUCT = struct.Struct("<4sIIiI")
_ENTRY_HEAD_STRUCT = struct.Struct("<III")


def _xor_u32_le(data: bytes, key: int) -> bytes:
    """XOR every 4-byte little-endian uint32 word in ``data`` with ``key``."""
    key_u32 = key & MAX_UINT32
    if key_u32 == 0 or len(data) < 4:
        return data
    buf = bytearray(data)
    limit = len(buf) - (len(buf) & 3)
    for off in range(0, limit, 4):
        word = struct.unpack_from("<I", buf, off)[0] ^ key_u32
        struct.pack_into("<I", buf, off, word)
    return bytes(buf)


def _decode_c_string(raw: bytes) -> str:
    """Decode a NUL-terminated CP932/ASCII filename field."""
    null_pos = raw.find(b"\x00")
    if null_pos != -1:
        raw = raw[:null_pos]
    return raw.decode("cp932", errors="replace")


def _parse_index(reader: BinaryReader) -> tuple[list[Entry], dict[tuple[str, int], int]]:
    """Read, decrypt, and strictly validate the TTD header and directory table."""
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"TTD archive header truncated (size={file_size})")

    reader.seek(0)
    magic, key, _reserved1, count, _reserved2 = _HEADER_STRUCT.unpack(
        reader.read_exact(HEADER_SIZE)
    )
    if magic != TTD_MAGIC:
        raise CorruptArchiveError(f"Invalid TTD signature: {magic!r}")
    if count <= 0 or count >= MAX_TTD_ENTRIES:
        raise CorruptArchiveError(f"Invalid TTD entry count: {count}")

    index_size = count * ENTRY_SIZE
    if index_size > file_size - HEADER_SIZE:
        raise CorruptArchiveError(
            f"TTD index table truncated "
            f"(expected {index_size} bytes at offset {HEADER_SIZE}, file_size={file_size})"
        )

    raw_index = reader.read_exact(index_size)
    index_data = _xor_u32_le(raw_index, key)

    entries: list[Entry] = []
    meta: dict[tuple[str, int], int] = {}
    pos = 0

    for i in range(count):
        entry_size, entry_offset, _reserved = _ENTRY_HEAD_STRUCT.unpack_from(index_data, pos)
        name_raw = index_data[pos + NAME_OFFSET : pos + NAME_OFFSET + NAME_SIZE]
        name = _decode_c_string(name_raw)
        if not name or not name.strip():
            raise CorruptArchiveError(f"Empty or whitespace TTD entry name at index {i}")

        if entry_offset > file_size or entry_size > file_size - entry_offset:
            raise CorruptArchiveError(
                f"TTD entry {i} ('{name}') out of bounds "
                f"(offset={entry_offset}, size={entry_size}, file_size={file_size})"
            )
        if entry_size > 0 and entry_offset < HEADER_SIZE:
            raise CorruptArchiveError(
                f"TTD entry {i} ('{name}') payload overlaps header (offset={entry_offset})"
            )

        entries.append(
            Entry(
                name=name,
                size=entry_size,
                packed_size=None,
                offset=entry_offset,
                type="",
            )
        )
        meta[(name, entry_offset)] = entry_size
        pos += ENTRY_SIZE

    return entries, meta


@register_format
class TtdFormat(NativeFormat):
    """Morning resource archive (.FRC / TTD) decoder and creator."""

    tag: ClassVar[str] = "TTD"
    description: ClassVar[str] = "Morning resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("ttd",)
    aliases: ClassVar[tuple[str, ...]] = ("MORNING/TTD",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for '.FRC' magic, valid header fields, and well-formed XOR-decrypted index."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            _parse_index(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse and decrypt the TTD directory table and cache metadata on the reader."""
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
        """Extract a TTD entry, transparently decompressing DSFF LZSS streams."""
        meta = reader.cache.get(_CACHE_KEY)
        if isinstance(meta, dict) and (entry.name, entry.offset) in meta:
            stored_size = meta[(entry.name, entry.offset)]
        else:
            stored_size = entry.size

        if stored_size < 0:
            raise CorruptArchiveError(
                f"Negative size {stored_size} for entry '{entry.name}'"
            )
        if (
            entry.offset < 0
            or entry.offset > reader.length
            or stored_size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond TTD archive bounds "
                f"(offset={entry.offset}, size={stored_size}, file_size={reader.length})"
            )

        if stored_size == 0:
            return b""

        reader.seek(entry.offset)
        raw = reader.read_exact(stored_size)

        if stored_size <= 8 or raw[:4] != DSFF_MAGIC:
            return raw

        return decompress_lzss(
            raw[8:],
            uncompressed_size=None,
            frame_size=0x1000,
            frame_init_pos=0xFF0,
            frame_fill=0,
        )

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create an uncompressed TTD (.FRC) archive from the given sequence of input files."""
        count = len(files)
        if count <= 0 or count >= MAX_TTD_ENTRIES:
            raise ValueError(
                f"TTD archive entry count must be in 1..{MAX_TTD_ENTRIES - 1}, got {count}"
            )

        index_buf = bytearray()
        payload_chunks: list[bytes] = []
        offset = HEADER_SIZE + count * ENTRY_SIZE

        for rel_path in files:
            base_name = os.path.basename(rel_path)
            if not base_name or not base_name.strip():
                raise ValueError(f"Invalid empty TTD entry name for path: {rel_path!r}")
            name_bytes = base_name.encode("cp932")
            if not name_bytes or len(name_bytes) > NAME_SIZE:
                raise ValueError(
                    f"TTD entry name '{base_name}' encoded length {len(name_bytes)} "
                    f"must be in 1..{NAME_SIZE} bytes"
                )

            full_path = (base_dir / rel_path) if base_dir is not None else Path(rel_path)
            content = full_path.read_bytes()
            size = len(content)

            if offset > MAX_UINT32 or size > MAX_UINT32 or offset + size > MAX_UINT32:
                raise ValueError(
                    f"TTD archive exceeds 32-bit offset/size limit at '{rel_path}'"
                )

            index_buf.extend(_ENTRY_HEAD_STRUCT.pack(size, offset, 0))
            index_buf.extend(name_bytes.ljust(NAME_SIZE, b"\x00"))
            payload_chunks.append(content)
            offset += size

        output.seek(0)
        output.write(_HEADER_STRUCT.pack(TTD_MAGIC, 0, 0, count, 0))
        output.write(bytes(index_buf))
        for chunk in payload_chunks:
            if chunk:
                output.write(chunk)
