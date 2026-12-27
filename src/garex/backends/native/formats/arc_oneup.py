"""One-up ARC/ONE-UP (.arc) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/OneUp/ArcARC.cs
- Specification: docs/formats/ARC_ONEUP.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_MAGIC = b"\x00ARC"
_HEADER_SIZE = 0x0C
_MAX_ENTRIES = 0x40000
_MAX_NAME_BYTES = 0x400
_MAX_U32 = 0xFFFFFFFF

_IMAGE_EXTS = frozenset(("bmp", "png", "jpg", "jpeg", "tga", "gif"))
_AUDIO_EXTS = frozenset(("wav", "ogg", "mp3", "mid", "midi"))
_SCRIPT_EXTS = frozenset(("txt", "scr", "scb", "scp"))


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


def _parse_header(reader: BinaryReader) -> tuple[int, int]:
    """Read and validate the 12-byte ARC/ONE-UP header, returning (data_offset, count)."""
    file_size = reader.length
    if file_size >= 0 and file_size < _HEADER_SIZE:
        raise CorruptArchiveError(
            f"ARC/ONE-UP archive '{reader.name}' is too small ({file_size} bytes)"
        )

    reader.seek(0)
    magic = reader.read_exact(4)
    if magic != _MAGIC:
        raise CorruptArchiveError(
            f"Invalid ARC/ONE-UP signature in '{reader.name}': expected {_MAGIC!r}, got {magic!r}"
        )

    data_offset = reader.read_u32_le()
    count = reader.read_i32_le()

    if count <= 0 or count > _MAX_ENTRIES:
        raise CorruptArchiveError(
            f"Invalid ARC/ONE-UP entry count {count} in '{reader.name}'"
        )

    if data_offset < _HEADER_SIZE or (file_size >= 0 and data_offset >= file_size):
        raise CorruptArchiveError(
            f"Invalid ARC/ONE-UP data offset 0x{data_offset:X} in '{reader.name}'"
        )

    return data_offset, count


def _read_index_record(
    reader: BinaryReader,
    index_offset: int,
    index_limit: int,
    entry_index: int,
) -> tuple[str, int, int]:
    """Read and validate one variable-length directory record.

    Returns (name, size, next_index_offset).
    """
    if index_offset > index_limit or index_limit - index_offset < 4:
        raise CorruptArchiveError(
            f"ARC/ONE-UP entry {entry_index} name length truncated at 0x{index_offset:X} in '{reader.name}'"
        )

    reader.seek(index_offset)
    name_length = reader.read_u32_le()
    if name_length > _MAX_NAME_BYTES or (name_length & 1) != 0:
        raise CorruptArchiveError(
            f"Invalid ARC/ONE-UP entry {entry_index} name length {name_length} in '{reader.name}'"
        )

    name_start = index_offset + 4
    if name_length > index_limit - name_start or 4 > index_limit - name_start - name_length:
        raise CorruptArchiveError(
            f"ARC/ONE-UP entry {entry_index} record exceeds index bounds in '{reader.name}'"
        )

    name_raw = reader.read_exact(name_length)
    name = name_raw.decode("utf-16-le", errors="replace")
    size = reader.read_u32_le()
    return name, size, name_start + name_length + 4


@register_format
class OneUpArcFormat(NativeFormat):
    """One-up ARC/ONE-UP resource archive format handler."""

    tag: ClassVar[str] = "ARC/ONE-UP"
    description: ClassVar[str] = "One-up resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("arc",)
    aliases: ClassVar[tuple[str, ...]] = ("ONE-UP", "ONEUP")
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Verify magic, header bounds, count, first index record, and first entry placement."""
        file_size = reader.length
        if file_size >= 0 and file_size < _HEADER_SIZE:
            return False

        try:
            data_offset, count = _parse_header(reader)
            index_limit = data_offset if file_size < 0 else min(data_offset, file_size)
            _, first_size, _ = _read_index_record(reader, _HEADER_SIZE, index_limit, 0)

            if file_size >= 0 and first_size > file_size - data_offset:
                return False

            return count > 0
        except (CorruptArchiveError, struct.error, OSError):
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the ARC/ONE-UP directory index table and return archive info and entries."""
        del path
        file_size = reader.length
        data_offset, count = _parse_header(reader)
        index_limit = data_offset if file_size < 0 else min(data_offset, file_size)

        entries: list[Entry] = []
        index_offset = _HEADER_SIZE
        curr_data_offset = data_offset

        for i in range(count):
            name, size, index_offset = _read_index_record(reader, index_offset, index_limit, i)

            if file_size >= 0 and (curr_data_offset > file_size or size > file_size - curr_data_offset):
                raise CorruptArchiveError(
                    f"ARC/ONE-UP entry {i} ('{name}') placement [0x{curr_data_offset:X}, +0x{size:X}] "
                    f"exceeds file size {file_size} in '{reader.name}'"
                )

            entries.append(
                Entry(
                    name=name,
                    size=size,
                    packed_size=None,
                    offset=curr_data_offset,
                    type=_detect_type(name),
                )
            )
            curr_data_offset += size

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read an uncompressed entry payload from the ARC/ONE-UP archive."""
        if entry.offset < 0 or entry.size < 0:
            raise CorruptArchiveError(
                f"ARC/ONE-UP entry '{entry.name}' has invalid bounds (offset={entry.offset}, size={entry.size})"
            )

        if reader.length >= 0 and (entry.offset > reader.length or entry.size > reader.length - entry.offset):
            raise CorruptArchiveError(
                f"ARC/ONE-UP entry '{entry.name}' extends beyond archive size {reader.length}"
            )

        if entry.size == 0:
            return b""

        reader.seek(entry.offset)
        return reader.read_exact(entry.size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new One-up ARC/ONE-UP archive."""
        count = len(files)
        if count <= 0 or count > _MAX_ENTRIES:
            raise ValueError(
                f"ARC/ONE-UP archive entry count must be between 1 and {_MAX_ENTRIES}, got {count}"
            )

        records: list[tuple[bytes, bytes]] = []
        index_size = 0
        payload_total = 0

        for rel_path in files:
            normalized = rel_path.replace("\\", "/")
            encoded_name = normalized.encode("utf-16-le", errors="strict")
            if len(encoded_name) > _MAX_NAME_BYTES:
                raise ValueError(
                    f"ARC/ONE-UP entry name '{normalized}' exceeds {_MAX_NAME_BYTES}-byte UTF-16LE limit "
                    f"({len(encoded_name)} bytes)"
                )

            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            content = full_path.read_bytes()

            index_size += 4 + len(encoded_name) + 4
            payload_total += len(content)
            records.append((encoded_name, content))

        data_offset = _HEADER_SIZE + index_size
        if data_offset > _MAX_U32 or payload_total > _MAX_U32 - data_offset:
            raise ValueError("ARC/ONE-UP archive exceeds 32-bit unsigned offset limit")

        # 1. Header (12 bytes): magic, data_offset, count
        output.write(struct.pack("<4sIi", _MAGIC, data_offset, count))

        # 2. Directory index (variable length per entry)
        for encoded_name, content in records:
            output.write(struct.pack("<I", len(encoded_name)))
            output.write(encoded_name)
            output.write(struct.pack("<I", len(content)))

        # 3. Raw payloads
        for _, content in records:
            output.write(content)
