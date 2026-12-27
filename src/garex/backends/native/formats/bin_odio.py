"""Hexenhaus BIN/ODIO (.bin) audio archive codec (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Hexenhaus/ArcODIO.cs
- Specification: docs/formats/BIN_ODIO.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

ODIO_MAGIC = b"ODIO"
ODIO_MARKER = 0xCCAE01FF
HEADER_SIZE = 0x12
INDEX_ENTRY_SIZE = 6
MIN_FILE_SIZE = HEADER_SIZE + INDEX_ENTRY_SIZE
ONCE_MAGIC = b"ONCE"
ONCE_HEADER_SIZE = 0x2C
MAX_ODIO_ENTRIES = 0x40000  # GARbro IsSaneCount upper bound
MAX_U32 = 0xFFFFFFFF

_ROR4_TABLE = bytes(((b >> 4) | ((b << 4) & 0xF0)) for b in range(256))


def _read_index(reader: BinaryReader) -> list[tuple[int, int]]:
    """Read and strictly validate the BIN/ODIO header and index table.

    Returns a list of ``(offset, size)`` tuples.
    Raises ``CorruptArchiveError`` on any invalid header, count, or bounds.
    """
    file_size = reader.length
    if file_size < MIN_FILE_SIZE:
        raise CorruptArchiveError(f"BIN/ODIO archive truncated (size={file_size})")

    reader.seek(0)
    magic, reserved0, _unk0, marker, _unk1 = struct.unpack("<4sIHII", reader.read_exact(HEADER_SIZE))
    if magic != ODIO_MAGIC:
        raise CorruptArchiveError(f"Invalid BIN/ODIO magic: {magic!r}")
    if reserved0 != 0:
        raise CorruptArchiveError(f"Invalid BIN/ODIO reserved field at 0x04: {reserved0:#x}")
    if marker != ODIO_MARKER:
        raise CorruptArchiveError(f"Invalid BIN/ODIO marker at 0x0A: {marker:#x}")

    first_offset = reader.read_u32_le()
    if first_offset < MIN_FILE_SIZE:
        raise CorruptArchiveError(
            f"BIN/ODIO first offset {first_offset:#x} precedes minimum index end {MIN_FILE_SIZE:#x}"
        )
    if first_offset > file_size:
        raise CorruptArchiveError(
            f"BIN/ODIO first offset {first_offset:#x} exceeds file size {file_size:#x}"
        )
    index_span = first_offset - HEADER_SIZE
    if index_span % INDEX_ENTRY_SIZE != 0:
        raise CorruptArchiveError(
            f"BIN/ODIO index span {index_span} is not aligned to {INDEX_ENTRY_SIZE}-byte records"
        )

    count = index_span // INDEX_ENTRY_SIZE
    if count <= 0 or count >= MAX_ODIO_ENTRIES:
        raise CorruptArchiveError(f"Invalid BIN/ODIO entry count: {count}")

    reader.seek(HEADER_SIZE)
    raw_index = reader.read_exact(index_span)
    offsets = [offset for offset, _reserved in struct.iter_unpack("<IH", raw_index)]

    records: list[tuple[int, int]] = []
    for i, offset in enumerate(offsets):
        if offset < first_offset:
            raise CorruptArchiveError(
                f"BIN/ODIO entry #{i:04d} offset {offset:#x} overlaps index table "
                f"(first_offset={first_offset:#x})"
            )
        next_offset = file_size if i + 1 == count else offsets[i + 1]
        if next_offset < offset:
            raise CorruptArchiveError(
                f"BIN/ODIO entry #{i:04d} has decreasing offset range "
                f"({offset:#x} -> {next_offset:#x})"
            )
        if next_offset > file_size:
            raise CorruptArchiveError(
                f"BIN/ODIO entry #{i:04d} extends beyond file "
                f"(end={next_offset:#x}, file_size={file_size:#x})"
            )
        records.append((offset, next_offset - offset))

    return records


@register_format
class HexenhausOdioFormat(NativeFormat):
    """Hexenhaus BIN/ODIO audio archive decoder and creator."""

    tag: ClassVar[str] = "BIN/ODIO"
    description: ClassVar[str] = "Hexenhaus audio archive"
    extensions: ClassVar[tuple[str, ...]] = ("bin",)
    aliases: ClassVar[tuple[str, ...]] = ("ODIO", "HEXENHAUS/ODIO")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Tightly probe for ODIO signature, marker, aligned index, and valid bounds."""
        if reader.length < MIN_FILE_SIZE:
            return False
        try:
            _read_index(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the BIN/ODIO index table and return archive metadata and entries."""
        records = _read_index(reader)
        base_name = path.stem

        entries = [
            Entry(
                name=f"{base_name}#{i:04d}.ogg",
                size=size,
                packed_size=None,
                offset=offset,
                type="audio",
            )
            for i, (offset, size) in enumerate(records)
        ]

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract an entry, stripping ONCE header and applying ROR4 when present."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")
        if entry.size == 0:
            return b""
        if entry.offset < 0 or entry.offset + entry.size > reader.length:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond BIN/ODIO archive bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )

        reader.seek(entry.offset)
        raw = reader.read_exact(entry.size)
        if len(raw) >= ONCE_HEADER_SIZE and raw[:4] == ONCE_MAGIC:
            return raw[ONCE_HEADER_SIZE:].translate(_ROR4_TABLE)
        return raw

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a BIN/ODIO audio archive from the given input files."""
        count = len(files)
        if count <= 0:
            raise CorruptArchiveError("Cannot create an empty BIN/ODIO archive")
        if count >= MAX_ODIO_ENTRIES:
            raise CorruptArchiveError(
                f"BIN/ODIO entry count {count} exceeds maximum {MAX_ODIO_ENTRIES - 1}"
            )

        payloads: list[bytes] = []
        first_offset = HEADER_SIZE + count * INDEX_ENTRY_SIZE
        cursor = first_offset
        offsets: list[int] = []

        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            content = full_path.read_bytes()
            if cursor > MAX_U32 or cursor + len(content) > MAX_U32:
                raise CorruptArchiveError("BIN/ODIO archive exceeds 4 GiB offset limit")
            offsets.append(cursor)
            payloads.append(content)
            cursor += len(content)

        output.seek(0)
        output.write(struct.pack("<4sIHII", ODIO_MAGIC, 0, 0, ODIO_MARKER, 0))
        for offset in offsets:
            output.write(struct.pack("<IH", offset, 0))
        for content in payloads:
            output.write(content)
