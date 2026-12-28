"""Tanaka Tatsuhiro ARC0/WILL (.arc) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Tanaka/ArcARC0.cs
- Specification: docs/formats/ARC0_WILL.md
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

_MAGIC_ARC0 = b"ARC0"
_MAGIC_TFA0 = b"TFA0"
_SIGNATURES = (_MAGIC_ARC0, _MAGIC_TFA0)
_HEADER_SIZE = 0x10
_ENTRY_SIZE = 0x20
_NAME_OFFSET_IN_ENTRY = 0x0C
_NAME_SIZE = 0x14
_MAX_ENTRIES = 0x40000
_MAX_U32 = 0xFFFFFFFF

_IMAGE_EXTS = frozenset(("bmp", "png", "jpg", "jpeg", "tga", "gif", "wip", "pna"))
_AUDIO_EXTS = frozenset(("wav", "ogg", "mp3", "mid", "midi"))
_SCRIPT_EXTS = frozenset(("txt", "scr", "scb", "scp", "wsc", "ws2"))


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


def _parse_header(reader: BinaryReader) -> int:
    """Validate the 16-byte ARC0/WILL header and return entry count."""
    file_size = reader.length
    if file_size >= 0 and file_size < _HEADER_SIZE:
        raise CorruptArchiveError(
            f"ARC0/WILL archive '{reader.name}' is too small ({file_size} bytes)"
        )

    reader.seek(0)
    magic = reader.read_exact(4)
    if magic not in _SIGNATURES:
        raise CorruptArchiveError(
            f"Invalid ARC0/WILL signature in '{reader.name}': got {magic!r}"
        )

    total_size = reader.read_u32_le()
    if file_size >= 0 and total_size != file_size:
        raise CorruptArchiveError(
            f"ARC0/WILL total_size mismatch in '{reader.name}': "
            f"header declares {total_size}, file is {file_size}"
        )

    count = reader.read_i32_le()
    if count <= 0 or count > _MAX_ENTRIES:
        raise CorruptArchiveError(
            f"Invalid ARC0/WILL entry count {count} in '{reader.name}'"
        )

    index_size = count * _ENTRY_SIZE
    if file_size >= 0 and index_size > file_size - _HEADER_SIZE:
        raise CorruptArchiveError(
            f"ARC0/WILL index table [0x{_HEADER_SIZE:X}, +0x{index_size:X}] "
            f"exceeds file size {file_size} in '{reader.name}'"
        )

    return count


def _decode_name(raw_name: bytes) -> str:
    null_pos = raw_name.find(b"\x00")
    if null_pos != -1:
        raw_name = raw_name[:null_pos]
    return raw_name.decode("cp932", errors="replace")


@register_format
class TanakaArc0Format(NativeFormat):
    """Tanaka Tatsuhiro engine ARC0/WILL resource archive format handler."""

    tag: ClassVar[str] = "ARC0/WILL"
    description: ClassVar[str] = "Tanaka Tatsuhiro's engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("arc",)
    aliases: ClassVar[tuple[str, ...]] = ()
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Verify ARC0/TFA0 magic, total_size match, sane count, and entry bounds."""
        file_size = reader.length
        if file_size >= 0 and file_size < _HEADER_SIZE:
            return False

        try:
            count = _parse_header(reader)
            index_offset = _HEADER_SIZE
            for _ in range(count):
                reader.seek(index_offset)
                offset = reader.read_u32_le()
                size = reader.read_u32_le()
                if file_size >= 0 and (offset > file_size or size > file_size - offset):
                    return False
                index_offset += _ENTRY_SIZE
            return True
        except (CorruptArchiveError, struct.error, OSError):
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the ARC0/WILL directory index table and return archive info and entries."""
        del path
        file_size = reader.length
        count = _parse_header(reader)

        entries: list[Entry] = []
        reader.seek(_HEADER_SIZE)
        for i in range(count):
            offset = reader.read_u32_le()
            size = reader.read_u32_le()
            reader.read_exact(4)  # reserved u32 at +0x08
            raw_name = reader.read_exact(_NAME_SIZE)
            name = _decode_name(raw_name)

            if file_size >= 0 and (offset > file_size or size > file_size - offset):
                raise CorruptArchiveError(
                    f"ARC0/WILL entry {i} ('{name}') placement [0x{offset:X}, +0x{size:X}] "
                    f"exceeds file size {file_size} in '{reader.name}'"
                )

            entries.append(
                Entry(
                    name=name,
                    size=size,
                    packed_size=None,
                    offset=offset,
                    type=_detect_type(name),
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
        """Read an uncompressed entry payload from the ARC0/WILL archive."""
        if entry.offset < 0 or entry.size < 0:
            raise CorruptArchiveError(
                f"ARC0/WILL entry '{entry.name}' has invalid bounds "
                f"(offset={entry.offset}, size={entry.size})"
            )

        file_size = reader.length
        if file_size >= 0 and (entry.offset > file_size or entry.size > file_size - entry.offset):
            raise CorruptArchiveError(
                f"ARC0/WILL entry '{entry.name}' extends beyond archive size {file_size}"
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
        """Create a new Tanaka Tatsuhiro ARC0/WILL archive."""
        count = len(files)
        if count <= 0 or count > _MAX_ENTRIES:
            raise ValueError(
                f"ARC0/WILL archive entry count must be between 1 and {_MAX_ENTRIES}, got {count}"
            )

        curr_offset = _HEADER_SIZE + count * _ENTRY_SIZE
        if curr_offset > _MAX_U32:
            raise ValueError("ARC0/WILL directory table exceeds 32-bit unsigned offset limit")

        records: list[tuple[int, int, bytes, bytes]] = []
        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            content = full_path.read_bytes()
            size = len(content)

            clean_name = os.path.basename(rel_path)
            if "\x00" in clean_name:
                raise ValueError(f"ARC0/WILL entry name '{clean_name}' contains NUL byte")
            encoded = clean_name.encode("cp932", errors="strict")
            if len(encoded) > _NAME_SIZE:
                raise ValueError(
                    f"ARC0/WILL entry name '{clean_name}' exceeds {_NAME_SIZE}-byte "
                    f"CP932 limit ({len(encoded)} bytes)"
                )
            padded_name = encoded.ljust(_NAME_SIZE, b"\x00")

            if size > _MAX_U32 or curr_offset > _MAX_U32 - size:
                raise ValueError(
                    f"ARC0/WILL archive exceeds 32-bit unsigned offset limit while adding '{clean_name}'"
                )

            records.append((curr_offset, size, padded_name, content))
            curr_offset += size

        total_size = curr_offset
        output.write(struct.pack("<4sIiI", _MAGIC_ARC0, total_size, count, 0))
        for offset, size, padded_name, _ in records:
            output.write(struct.pack("<III", offset, size, 0))
            output.write(padded_name)
        for _, _, _, content in records:
            output.write(content)
