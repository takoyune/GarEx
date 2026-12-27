"""Succubus ARC/ARC1 (.arc) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Succubus/ArcARC.cs
- Specification: docs/formats/ARC_ARC1.md
"""

from __future__ import annotations

import os
import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_MAGIC = b"ARC1"
_HEADER_SIZE = 0x10
_ENTRY_SIZE = 0x18
_NAME_SIZE = 0x10
_MAX_ENTRIES = 0x40000
_MAX_U32 = 0xFFFFFFFF

_IMAGE_EXTS = frozenset(("bmp", "png", "jpg", "jpeg", "tga", "gif"))
_AUDIO_EXTS = frozenset(("wav", "ogg", "mp3", "mid", "midi"))
_SCRIPT_EXTS = frozenset(("txt", "scr", "scb", "scp"))


def _detect_type(name: str, is_voice: bool) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "audio" if is_voice else "unknown"


def _parse_header(reader: BinaryReader) -> tuple[int, int]:
    """Read and validate the 16-byte ARC1 header, returning (count, index_offset)."""
    file_size = reader.length
    if file_size >= 0 and file_size < _HEADER_SIZE:
        raise CorruptArchiveError(
            f"ARC1 archive '{reader.name}' is too small ({file_size} bytes)"
        )

    reader.seek(0)
    magic = reader.read_exact(4)
    if magic != _MAGIC:
        raise CorruptArchiveError(
            f"Invalid ARC1 signature in '{reader.name}': expected {_MAGIC!r}, got {magic!r}"
        )

    count = reader.read_i32_le()
    if count <= 0 or count > _MAX_ENTRIES:
        raise CorruptArchiveError(
            f"Invalid ARC1 entry count {count} in '{reader.name}'"
        )

    index_offset = reader.read_u32_le()
    if index_offset < _HEADER_SIZE:
        raise CorruptArchiveError(
            f"Invalid ARC1 index offset 0x{index_offset:X} in '{reader.name}'"
        )

    if file_size >= 0:
        index_size = count * _ENTRY_SIZE
        if index_offset >= file_size or index_size > file_size - index_offset:
            raise CorruptArchiveError(
                f"ARC1 index table [0x{index_offset:X}, +0x{index_size:X}] exceeds file size {file_size} in '{reader.name}'"
            )

    return count, index_offset


@register_format
class SuccubusArc1Format(NativeFormat):
    """Succubus ARC1 resource archive format handler."""

    tag: ClassVar[str] = "ARC/ARC1"
    description: ClassVar[str] = "Succubus resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("arc",)
    aliases: ClassVar[tuple[str, ...]] = ("SUCCUBUS/ARC1",)
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Verify ARC1 magic, header bounds, index bounds, and first entry placement."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False

        try:
            count, index_offset = _parse_header(reader)
            reader.seek(index_offset + _NAME_SIZE)
            first_size = reader.read_u32_le()
            first_offset = reader.read_u32_le()

            if reader.length >= 0:
                if first_offset > reader.length or first_size > reader.length - first_offset:
                    return False

            return count > 0
        except (CorruptArchiveError, struct.error, OSError):
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the ARC1 directory index table and return archive info and entries."""
        file_size = reader.length
        count, index_offset = _parse_header(reader)
        is_voice = path.stem.lower() == "voice"

        entries: list[Entry] = []
        reader.seek(index_offset)

        for i in range(count):
            name_raw = reader.read_exact(_NAME_SIZE)
            null_pos = name_raw.find(b"\x00")
            if null_pos != -1:
                name_raw = name_raw[:null_pos]
            name = name_raw.decode("cp932", errors="replace")

            size = reader.read_u32_le()
            offset = reader.read_u32_le()

            if file_size >= 0 and (offset > file_size or size > file_size - offset):
                raise CorruptArchiveError(
                    f"ARC1 entry {i} ('{name}') placement [0x{offset:X}, +0x{size:X}] "
                    f"exceeds file size {file_size} in '{reader.name}'"
                )

            entries.append(
                Entry(
                    name=name,
                    size=size,
                    packed_size=None,
                    offset=offset,
                    type=_detect_type(name, is_voice),
                )
            )

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read an uncompressed entry payload from the ARC1 archive."""
        if entry.offset < 0 or entry.size < 0:
            raise CorruptArchiveError(
                f"ARC1 entry '{entry.name}' has invalid bounds (offset={entry.offset}, size={entry.size})"
            )

        if reader.length >= 0 and (entry.offset > reader.length or entry.size > reader.length - entry.offset):
            raise CorruptArchiveError(
                f"ARC1 entry '{entry.name}' extends beyond archive size {reader.length}"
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
        """Create a new Succubus ARC1 archive."""
        count = len(files)
        if count <= 0 or count > _MAX_ENTRIES:
            raise ValueError(f"ARC1 archive entry count must be between 1 and {_MAX_ENTRIES}, got {count}")

        index_offset = _HEADER_SIZE
        curr_offset = _HEADER_SIZE + count * _ENTRY_SIZE
        records: list[tuple[bytes, int, int, bytes]] = []

        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            content = full_path.read_bytes()
            size = len(content)

            clean_name = os.path.basename(rel_path)
            encoded = clean_name.encode("cp932", errors="strict")
            if len(encoded) > _NAME_SIZE:
                raise ValueError(
                    f"ARC1 entry name '{clean_name}' exceeds {_NAME_SIZE}-byte CP932 limit ({len(encoded)} bytes)"
                )
            padded_name = encoded.ljust(_NAME_SIZE, b"\x00")

            if size > _MAX_U32 or curr_offset > _MAX_U32 - size:
                raise ValueError(f"ARC1 archive exceeds 32-bit unsigned offset limit while adding '{clean_name}'")

            records.append((padded_name, size, curr_offset, content))
            curr_offset += size

        # 1. Header (16 bytes): magic, count, index_offset, reserved
        output.write(struct.pack("<4siII", _MAGIC, count, index_offset, 0))

        # 2. Directory index (24 bytes per entry)
        for padded_name, size, offset, _ in records:
            output.write(padded_name)
            output.write(struct.pack("<II", size, offset))

        # 3. Raw payloads
        for _, _, _, content in records:
            output.write(content)
