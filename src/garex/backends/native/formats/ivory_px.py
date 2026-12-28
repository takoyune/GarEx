"""Ivory PX/IVORY audio archive decoder (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Ivory/ArcPX.cs
- Specification: docs/formats/PX_IVORY.md
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

FPX_MAGIC = b"fPX "  # 0x20585066 LE
CTRK_MAGIC = b"cTRK"

ARCHIVE_HEADER_SIZE = 8
CTRK_HEADER_SIZE = 12
MAX_PX_ENTRIES = 0x10000  # 65,536 tracks upper bound


def _format_d4(num: int) -> str:
    """Format a signed integer to match C# D4 (at least 4 digits, sign before padding)."""
    if num < 0:
        return f"-{-num:04d}"
    return f"{num:04d}"


def _parse_entries(reader: BinaryReader, base_name: str) -> list[Entry]:
    """Parse sequential cTRK chunks from an Ivory fPX archive."""
    cache_key = ("ivory_px:entries", base_name)
    cached = reader.cache.get(cache_key)
    if cached is not None:
        return cached

    file_size = reader.length
    if file_size < ARCHIVE_HEADER_SIZE:
        raise CorruptArchiveError(
            f"PX/IVORY archive header truncated (size={file_size})"
        )

    reader.seek(0)
    magic = reader.read_exact(4)
    if magic != FPX_MAGIC:
        raise CorruptArchiveError(f"Invalid PX/IVORY magic: {magic!r}")

    declared_size = reader.read_u32_le()
    if declared_size != file_size:
        raise CorruptArchiveError(
            f"PX/IVORY declared size {declared_size} does not match file size {file_size}"
        )

    entries: list[Entry] = []
    offset = ARCHIVE_HEADER_SIZE

    while offset < file_size:
        remaining = file_size - offset
        if remaining < 4:
            break

        reader.seek(offset)
        if reader.read_exact(4) != CTRK_MAGIC:
            break

        if remaining < CTRK_HEADER_SIZE:
            raise CorruptArchiveError(
                f"Truncated cTRK chunk header at offset 0x{offset:X} "
                f"(remaining={remaining})"
            )

        chunk_size = reader.read_u32_le()
        if chunk_size == 0:
            raise CorruptArchiveError(
                f"Zero-sized cTRK chunk at offset 0x{offset:X}"
            )
        if chunk_size < CTRK_HEADER_SIZE:
            raise CorruptArchiveError(
                f"Invalid cTRK chunk size {chunk_size} at offset 0x{offset:X} "
                f"(minimum {CTRK_HEADER_SIZE})"
            )
        if chunk_size > remaining:
            raise CorruptArchiveError(
                f"cTRK chunk at offset 0x{offset:X} extends beyond file "
                f"(chunk_size={chunk_size}, remaining={remaining})"
            )

        track_num = reader.read_i32_le()
        if len(entries) >= MAX_PX_ENTRIES:
            raise CorruptArchiveError(
                f"PX/IVORY entry count exceeds maximum allowed ({MAX_PX_ENTRIES})"
            )

        entries.append(
            Entry(
                name=f"{base_name}#{_format_d4(track_num)}.trk",
                size=chunk_size,
                offset=offset,
                type="audio",
            )
        )
        offset += chunk_size

    if not entries:
        raise CorruptArchiveError("No valid 'cTRK' entries found in PX/IVORY archive")

    reader.cache[cache_key] = entries
    return entries


@register_format
class IvoryPxFormat(NativeFormat):
    """Ivory PX/IVORY audio archive decoder."""

    tag: ClassVar[str] = "PX/IVORY"
    description: ClassVar[str] = "Ivory audio archive"
    extensions: ClassVar[tuple[str, ...]] = ("px",)
    aliases: ClassVar[tuple[str, ...]] = ()
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for 'fPX ' signature, exact total size, and at least one valid 'cTRK' chunk."""
        if reader.length < ARCHIVE_HEADER_SIZE + CTRK_HEADER_SIZE:
            return False
        try:
            reader.seek(0)
            if reader.read_exact(4) != FPX_MAGIC:
                return False
            if reader.read_u32_le() != reader.length:
                return False
            if reader.read_exact(4) != CTRK_MAGIC:
                return False
            _parse_entries(reader, base_name="probe")
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse cTRK chunks and return archive metadata and track entries."""
        entries = _parse_entries(reader, base_name=path.stem)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read a single raw 'cTRK' track chunk from the archive."""
        if entry.size < 0 or entry.offset < 0:
            raise CorruptArchiveError(
                f"Invalid negative offset/size for PX/IVORY entry '{entry.name}' "
                f"(offset={entry.offset}, size={entry.size})"
            )
        if entry.offset > reader.length or entry.size > reader.length - entry.offset:
            raise CorruptArchiveError(
                f"PX/IVORY entry '{entry.name}' extends beyond file bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )
        if entry.size == 0:
            return b""
        reader.seek(entry.offset)
        return reader.read_exact(entry.size)
