"""DxLib archive version 8 (BIN/DXLIB) format stub decoder (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/DxLib/ArcDX8.cs
- Specification: docs/formats/BIN_DXLIB.md

Note: Upstream ``ArcDX8.cs`` stops after header parsing, bounds validation, and
stage-1 XOR decryption of the index buffer (leaving ``// decrypt-2`` and
``// decompress`` unimplemented and returning ``null``). This module mirrors
that exact boundary without fabricating undocumented stages.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError, UnsupportedFormatError
from garex.models import ArchiveInfo, Entry

DX8_SIGNATURE = 0x00085844
DX8_MAGIC = struct.pack("<I", DX8_SIGNATURE)  # b"DX\x08\x00"
HEADER_SIZE = 0x2C
HEADER_STRUCT = struct.Struct("<IIqqqqi")
DEFAULT_KEY = bytes((0xBE, 0xC8, 0x8A, 0xF5, 0x28, 0x50, 0xC9))

CACHE_KEY_HEADER = "dxlib_dx8:header"
CACHE_KEY_STAGE1_INDEX = "dxlib_dx8:stage1_index"

_UNSUPPORTED_MESSAGE = (
    "BIN/DXLIB (DxLib archive version 8) is not fully supported: upstream "
    "GARbro ArcDX8.cs stops after stage-1 XOR index decryption "
    "(missing decrypt-2, decompress, and entry table parsing)."
)


@dataclass(frozen=True, slots=True)
class Dx8Header:
    """Parsed DxLib version 8 archive header (0x2C bytes)."""

    signature: int
    index_size: int
    base_offset: int
    index_offset: int
    file_table: int
    dir_table: int
    code_page: int


def xor_stage1(data: bytes, key: bytes = DEFAULT_KEY, offset: int = 0) -> bytes:
    """Apply repeating-key XOR decryption (stage 1) to ``data``."""
    key_len = len(key)
    if key_len == 0:
        raise ValueError("XOR key must not be empty")
    key_pos = offset % key_len
    return bytes(b ^ key[(key_pos + i) % key_len] for i, b in enumerate(data))


def parse_header(reader: BinaryReader) -> Dx8Header:
    """Parse and strictly validate the 0x2C-byte BIN/DXLIB header."""
    cached = reader.cache.get(CACHE_KEY_HEADER)
    if isinstance(cached, Dx8Header):
        return cached

    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(
            f"BIN/DXLIB header truncated (size={file_size}, expected>={HEADER_SIZE})"
        )

    reader.seek(0)
    raw = reader.read_exact(HEADER_SIZE)
    (
        signature,
        index_size,
        base_offset,
        index_offset,
        file_table,
        dir_table,
        code_page,
    ) = HEADER_STRUCT.unpack(raw)

    if signature != DX8_SIGNATURE:
        raise CorruptArchiveError(
            f"Invalid BIN/DXLIB signature: {signature:#010x} (expected {DX8_SIGNATURE:#010x})"
        )
    if index_size == 0:
        raise CorruptArchiveError("BIN/DXLIB index_size must be greater than zero")
    if base_offset < HEADER_SIZE or base_offset > file_size:
        raise CorruptArchiveError(
            f"BIN/DXLIB base_offset out of bounds "
            f"(base_offset={base_offset}, file_size={file_size})"
        )
    if index_offset < HEADER_SIZE or index_offset > file_size or index_size > file_size - index_offset:
        raise CorruptArchiveError(
            f"BIN/DXLIB index region out of bounds "
            f"(index_offset={index_offset}, index_size={index_size}, file_size={file_size})"
        )
    if dir_table < 0 or dir_table >= index_size:
        raise CorruptArchiveError(
            f"BIN/DXLIB dir_table out of bounds "
            f"(dir_table={dir_table}, index_size={index_size})"
        )
    if file_table < 0 or file_table >= index_size:
        raise CorruptArchiveError(
            f"BIN/DXLIB file_table out of bounds "
            f"(file_table={file_table}, index_size={index_size})"
        )

    header = Dx8Header(
        signature=signature,
        index_size=index_size,
        base_offset=base_offset,
        index_offset=index_offset,
        file_table=file_table,
        dir_table=dir_table,
        code_page=code_page,
    )
    reader.cache[CACHE_KEY_HEADER] = header
    return header


def read_stage1_index(reader: BinaryReader) -> tuple[Dx8Header, bytes]:
    """Validate header, read index region, apply stage-1 XOR decryption, and cache result."""
    header = parse_header(reader)
    cached_index = reader.cache.get(CACHE_KEY_STAGE1_INDEX)
    if isinstance(cached_index, bytes):
        return header, cached_index

    reader.seek(header.index_offset)
    encrypted_index = reader.read_exact(header.index_size)
    decrypted_stage1 = xor_stage1(encrypted_index, DEFAULT_KEY, 0)
    reader.cache[CACHE_KEY_STAGE1_INDEX] = decrypted_stage1
    return header, decrypted_stage1


@register_format
class DxLibDx8Format(NativeFormat):
    """DxLib archive version 8 (BIN/DXLIB) format stub decoder."""

    tag: ClassVar[str] = "BIN/DXLIB"
    description: ClassVar[str] = "DxLib archive version 8"
    extensions: ClassVar[tuple[str, ...]] = ("bin",)
    aliases: ClassVar[tuple[str, ...]] = ()
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with the DX8 signature and fits the header."""
        if reader.length < HEADER_SIZE:
            return False
        pos = reader.tell()
        try:
            reader.seek(0)
            return reader.read_exact(4) == DX8_MAGIC
        except CorruptArchiveError:
            return False
        finally:
            reader.seek(pos)

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Validate header and stage-1 index, then raise UnsupportedFormatError."""
        _ = path
        read_stage1_index(reader)
        raise UnsupportedFormatError(_UNSUPPORTED_MESSAGE)

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Not supported because upstream ArcDX8.cs never returns an archive or entries."""
        _ = (reader, entry)
        raise UnsupportedFormatError(_UNSUPPORTED_MESSAGE)
