"""X[iks] resource archive (IKS / NPSR) decoder (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/ArcIKS.cs
- Specification: docs/formats/IKS.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

IKS_MAGIC = b"NPSR"  # 0x5253504E LE
HEADER_SIZE = 0x10
ENTRY_RECORD_SIZE = 0x28
MAX_IKS_ENTRIES = 0xFFFFF
MAX_NAME_LENGTH = 0x17
DEFAULT_XOR_KEY = 0x66

KNOWN_KEYS: dict[str, int] = {
    "Shikkan ~Hazukashimerareta Karada, Oreta Kokoro~": 0x66,
}

_XOR_TABLE = bytes(i ^ DEFAULT_XOR_KEY for i in range(256))
_CACHE_KEY_INDEX = "iks:index"


def _read_index(reader: BinaryReader) -> list[Entry]:
    """Read and strictly validate the IKS (NPSR) header and index table.

    Caches the parsed entry list in ``reader.cache`` so the format class
    remains completely stateless. Raises ``CorruptArchiveError`` on any
    invalid magic, count, or entry placement violation.
    """
    cached = reader.cache.get(_CACHE_KEY_INDEX)
    if cached is not None:
        return cached

    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"IKS archive header truncated (size={file_size})")

    reader.seek(0)
    magic = reader.read_exact(4)
    if magic != IKS_MAGIC:
        raise CorruptArchiveError(f"Invalid IKS magic: {magic!r}")

    count = reader.read_i32_le()
    if count <= 0 or count > MAX_IKS_ENTRIES:
        raise CorruptArchiveError(f"Invalid IKS entry count: {count}")

    index_size = count * ENTRY_RECORD_SIZE
    data_offset = HEADER_SIZE + index_size
    if data_offset > file_size:
        raise CorruptArchiveError(
            f"IKS index table extends beyond file "
            f"(data_offset={data_offset}, file_size={file_size})"
        )

    reader.seek(HEADER_SIZE)
    raw_index = reader.read_exact(index_size)

    entries: list[Entry] = []
    for i in range(count):
        rec_off = i * ENTRY_RECORD_SIZE
        name_length = min(MAX_NAME_LENGTH, raw_index[rec_off])
        raw_name = raw_index[rec_off + 1 : rec_off + 1 + name_length]
        name = raw_name.decode("cp932", errors="replace")

        size, offset = struct.unpack_from("<II", raw_index, rec_off + 0x1C)
        if offset < data_offset:
            raise CorruptArchiveError(
                f"IKS entry '{name}' (index {i}) offset {offset} overlaps index table "
                f"(data_offset={data_offset})"
            )
        if offset + size > file_size:
            raise CorruptArchiveError(
                f"IKS entry '{name}' (index {i}) extends beyond file "
                f"(offset={offset}, size={size}, file_size={file_size})"
            )
        entries.append(
            Entry(
                name=name,
                size=size,
                packed_size=None,
                offset=offset,
                type="unknown",
            )
        )

    reader.cache[_CACHE_KEY_INDEX] = entries
    return entries


@register_format
class IksFormat(NativeFormat):
    """X[iks] resource archive (NPSR) decoder."""

    tag: ClassVar[str] = "IKS"
    description: ClassVar[str] = "X[iks] resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("iks",)
    aliases: ClassVar[tuple[str, ...]] = ()
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for NPSR signature, sane count, and in-bounds index table."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            reader.seek(0)
            if reader.read_exact(4) != IKS_MAGIC:
                return False
            count = reader.read_i32_le()
            if count <= 0 or count > MAX_IKS_ENTRIES:
                return False
            data_offset = HEADER_SIZE + count * ENTRY_RECORD_SIZE
            return data_offset <= reader.length
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the IKS index table and return archive metadata and entries."""
        entries = list(_read_index(reader))
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read and single-byte XOR-decrypt an entry payload with strict bounds checks."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")
        if entry.size == 0:
            return b""
        if entry.offset < HEADER_SIZE or entry.offset + entry.size > reader.length:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond archive bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )

        reader.seek(entry.offset)
        encrypted = reader.read_exact(entry.size)
        return encrypted.translate(_XOR_TABLE)
