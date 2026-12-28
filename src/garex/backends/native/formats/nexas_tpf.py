"""Giga / Nexas TPF resource archive decoder (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Nexas/ArcTPF.cs
- Specification: docs/formats/TPF.md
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

TPF_MAGIC = b"TPF FILE"
HEADER_SIZE = 0x10
ENTRY_SIZE = 0x30
NAME_SIZE = 0x20
OFFSET_FIELD_REL = 0x24
MAX_TPF_ENTRIES = 0x40000  # GARbro IsSaneCount upper bound
_HUFFMAN_TREE_SIZE = 512

_CACHE_KEY_INDEX = "nexas_tpf:index"

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp", "grp", "spm", "mek", "fnt"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "flac", "opus", "m4a", "wma", "mid"})
_SCRIPT_EXTS = frozenset({"txt", "scr", "ks", "xml", "json", "csv", "ini", "lua", "bin", "dat"})


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


class _MsbBitReader:
    """MSB-first bit reader for TPF Huffman-compressed streams."""

    def __init__(self, data: bytes) -> None:
        self._data = data
        self._pos = 0
        self._bits = 0
        self._bit_count = 0

    def get_bits(self, count: int) -> int:
        while self._bit_count < count:
            if self._pos >= len(self._data):
                return -1
            self._bits = (self._bits << 8) | self._data[self._pos]
            self._pos += 1
            self._bit_count += 8
        self._bit_count -= count
        mask = (1 << count) - 1
        return (self._bits >> self._bit_count) & mask


def _decompress_huffman(
    data: bytes,
    *,
    expected_size: int | None = None,
    max_size: int = DEFAULT_MAX_DECOMPRESS_SIZE,
) -> bytes:
    """Decompress a dynamic pre-order MSB Huffman bitstream with strict bounds."""
    if max_size <= 0:
        raise CorruptArchiveError(f"Invalid max_size {max_size} for Huffman decompression")
    if expected_size is not None and (expected_size < 0 or expected_size > max_size):
        raise CorruptArchiveError(
            f"TPF Huffman interim_size {expected_size} exceeds allowed limit ({max_size} bytes)"
        )
    if not data:
        if expected_size:
            raise CorruptArchiveError("Unexpected end of empty Huffman-compressed stream")
        return b""

    bits = _MsbBitReader(data)
    lhs = [0] * _HUFFMAN_TREE_SIZE
    rhs = [0] * _HUFFMAN_TREE_SIZE
    next_token = 256

    def _create_tree() -> int:
        nonlocal next_token
        bit = bits.get_bits(1)
        if bit == -1:
            raise CorruptArchiveError("Unexpected end of Huffman-compressed stream while building tree")
        if bit != 0:
            if next_token >= _HUFFMAN_TREE_SIZE:
                raise CorruptArchiveError("Invalid Huffman-compressed stream: tree token overflow")
            token = next_token
            next_token += 1
            lhs[token] = _create_tree()
            rhs[token] = _create_tree()
            return token
        leaf = bits.get_bits(8)
        if leaf == -1:
            raise CorruptArchiveError("Unexpected end of Huffman-compressed stream while reading leaf")
        return leaf

    root = _create_tree()
    limit = expected_size if expected_size is not None else max_size
    out = bytearray()

    while len(out) < limit:
        symbol = root
        while symbol >= 0x100:
            bit = bits.get_bits(1)
            if bit == -1:
                return bytes(out)
            symbol = rhs[symbol] if bit != 0 else lhs[symbol]
        out.append(symbol)

    return bytes(out)


def _read_header(reader: BinaryReader) -> int:
    """Read and validate the 16-byte TPF header, returning record count."""
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"TPF archive header truncated (size={file_size})")

    reader.seek(0)
    magic, _reserved, count = struct.unpack("<8sIi", reader.read_exact(HEADER_SIZE))
    if magic != TPF_MAGIC:
        raise CorruptArchiveError(f"Invalid TPF magic: {magic!r}")
    if count <= 0 or count >= MAX_TPF_ENTRIES:
        raise CorruptArchiveError(f"Invalid TPF entry count: {count}")
    if HEADER_SIZE + count * ENTRY_SIZE > file_size:
        raise CorruptArchiveError(
            f"TPF index exceeds file length (count={count}, file_size={file_size})"
        )
    return count


def _read_index(
    reader: BinaryReader,
) -> list[tuple[str, int, int, int, int, int]]:
    """Parse and validate TPF directory entries, caching metadata on ``reader.cache``.

    Returns tuples of ``(name, offset, size, interim_size, unpacked_size, compression)``.
    """
    cached = reader.cache.get(_CACHE_KEY_INDEX)
    if cached is not None:
        return cached

    file_size = reader.length
    count = _read_header(reader)
    index_end = HEADER_SIZE + count * ENTRY_SIZE

    records: list[tuple[str, int, int, int, int, int]] = []
    index_offset = HEADER_SIZE

    for idx in range(count):
        if index_offset + ENTRY_SIZE > file_size:
            raise CorruptArchiveError(f"TPF index truncated at entry #{idx}")
        reader.seek(index_offset)
        raw_name, _pad, compression, offset, interim_size, unpacked_size = struct.unpack(
            "<32s3sBIII",
            reader.read_exact(ENTRY_SIZE),
        )
        index_offset += ENTRY_SIZE

        if unpacked_size == 0:
            continue

        name = raw_name.split(b"\x00", 1)[0].decode("cp932", errors="replace").replace("\\", "/")
        if not name:
            raise CorruptArchiveError(f"TPF entry #{idx} has an empty filename")

        next_offset_pos = index_offset + OFFSET_FIELD_REL
        if next_offset_pos + 4 > file_size:
            raise CorruptArchiveError(
                f"TPF missing sentinel offset for entry '{name}' (#{idx}) "
                f"(pos=0x{next_offset_pos:X}, file_size={file_size})"
            )
        reader.seek(next_offset_pos)
        next_offset = reader.read_u32_le()
        if next_offset < offset:
            raise CorruptArchiveError(
                f"TPF entry '{name}' (#{idx}) has negative computed size "
                f"(offset={offset}, next_offset={next_offset})"
            )
        size = next_offset - offset

        if offset > file_size or size > file_size - offset:
            raise CorruptArchiveError(
                f"TPF entry '{name}' (#{idx}) extends beyond file "
                f"(offset={offset}, size={size}, file_size={file_size})"
            )
        if size > 0 and offset < index_end:
            raise CorruptArchiveError(
                f"TPF entry '{name}' (#{idx}) overlaps directory index "
                f"(offset={offset}, size={size}, index_end={index_end})"
            )

        records.append((name, offset, size, interim_size, unpacked_size, compression))

    reader.cache[_CACHE_KEY_INDEX] = records
    return records


@register_format
class TpfFormat(NativeFormat):
    """Native pure-Python decoder for Giga / Nexas TPF resource archives."""

    tag: ClassVar[str] = "TPF"
    description: ClassVar[str] = "Giga resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("tpf",)
    aliases: ClassVar[tuple[str, ...]] = ()
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Check whether the stream starts with a valid TPF FILE header and sane count."""
        file_size = reader.length
        if file_size >= 0 and file_size < HEADER_SIZE:
            return False
        pos = reader.tell()
        try:
            reader.seek(0)
            header = reader.read_exact(HEADER_SIZE)
            magic, _reserved, count = struct.unpack("<8sIi", header)
            if magic != TPF_MAGIC:
                return False
            if count <= 0 or count >= MAX_TPF_ENTRIES:
                return False
            if file_size >= 0 and HEADER_SIZE + count * ENTRY_SIZE > file_size:
                return False
            return True
        except Exception:
            return False
        finally:
            reader.seek(pos)

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the TPF directory table and return archive metadata and entry list."""
        records = _read_index(reader)
        entries = [
            Entry(
                name=name,
                size=unpacked_size,
                packed_size=size if (compression in (1, 2) or size != unpacked_size) else None,
                offset=offset,
                type=_detect_type(name),
            )
            for name, offset, size, _interim_size, unpacked_size, compression in records
        ]
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract and decompress a single TPF archive entry."""
        records = _read_index(reader)
        meta: tuple[str, int, int, int, int, int] | None = None
        for rec in records:
            if rec[0] == entry.name and rec[1] == entry.offset:
                meta = rec
                break
        if meta is None:
            for rec in records:
                if rec[0] == entry.name:
                    meta = rec
                    break
        if meta is None:
            raise CorruptArchiveError(f"TPF entry '{entry.name}' not found in archive index")

        name, offset, size, interim_size, unpacked_size, compression = meta
        file_size = reader.length
        if offset < 0 or size < 0 or offset > file_size or size > file_size - offset:
            raise CorruptArchiveError(
                f"TPF entry '{name}' out of bounds (offset={offset}, size={size}, file_size={file_size})"
            )

        reader.seek(offset)
        raw = reader.read_exact(size)

        if compression == 0 or compression > 2:
            return raw

        if unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"TPF entry '{name}' unpacked_size {unpacked_size} exceeds allowed limit "
                f"({DEFAULT_MAX_DECOMPRESS_SIZE} bytes)"
            )

        if compression == 2:
            lzss_data = _decompress_huffman(
                raw,
                expected_size=interim_size if interim_size > 0 else None,
                max_size=DEFAULT_MAX_DECOMPRESS_SIZE,
            )
        else:
            lzss_data = raw

        return decompress_lzss(
            lzss_data,
            uncompressed_size=unpacked_size,
            frame_size=0x1000,
            frame_init_pos=0xFEE,
            frame_fill=0,
            max_size=DEFAULT_MAX_DECOMPRESS_SIZE,
        )
