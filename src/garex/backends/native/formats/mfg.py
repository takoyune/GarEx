"""Silky's engine MFG (.mfg/.mfm/.mfs) ALPF archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Silky/ArcMFG.cs
- Specification: docs/formats/MFG.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

MFG_MAGIC = b"ALPF"
MFG_HEADER_SIZE = 8
MFG_ENTRY_SIZE = 0x14
MFG_NAME_SIZE = 0x10
MAX_MFG_ENTRIES = 0xFFFFF


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("bmp", "png", "jpg", "jpeg", "tga", "akb", "msk"):
        return "image"
    if ext in ("wav", "ogg", "mp3", "mid"):
        return "audio"
    if ext in ("mes", "txt", "scr", "ini", "ks"):
        return "script"
    return "unknown"


def _decode_name(raw: bytes) -> str:
    null_pos = raw.find(b"\x00")
    if null_pos != -1:
        raw = raw[:null_pos]
    return raw.decode("cp932", errors="replace").replace("\\", "/")


@register_format
class MfgFormat(NativeFormat):
    """Silky's engine ALPF/MFG resource archive decoder."""

    tag: ClassVar[str] = "MFG"
    description: ClassVar[str] = "Silky's engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("mfg", "mfm", "mfs")
    aliases: ClassVar[tuple[str, ...]] = ("MFG/SILKY",)
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for ALPF magic, valid entry count, and bounded index table."""
        if reader.length < MFG_HEADER_SIZE + MFG_ENTRY_SIZE:
            return False
        try:
            reader.seek(0)
            magic = reader.read_bytes(4)
            if magic != MFG_MAGIC:
                return False
            count = struct.unpack("<i", reader.read_exact(4))[0]
            if count <= 0 or count > MAX_MFG_ENTRIES:
                return False
            index_end = MFG_HEADER_SIZE + count * MFG_ENTRY_SIZE
            if index_end > reader.length:
                return False
            raw_name = reader.read_exact(MFG_NAME_SIZE)
            if not _decode_name(raw_name):
                return False
            first_offset = struct.unpack("<I", reader.read_exact(4))[0]
            return first_offset <= reader.length
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all entries in the Silky's MFG (ALPF) archive."""
        if reader.length < MFG_HEADER_SIZE:
            raise CorruptArchiveError("MFG archive header truncated")

        reader.seek(0)
        magic = reader.read_bytes(4)
        if magic != MFG_MAGIC:
            raise CorruptArchiveError("Invalid MFG archive signature (expected 'ALPF')")

        count = struct.unpack("<i", reader.read_exact(4))[0]
        if count <= 0 or count > MAX_MFG_ENTRIES:
            raise CorruptArchiveError(f"Invalid MFG entry count: {count}")

        index_end = MFG_HEADER_SIZE + count * MFG_ENTRY_SIZE
        if index_end > reader.length:
            raise CorruptArchiveError(
                f"MFG index table truncated (expected {index_end} bytes, file is {reader.length} bytes)"
            )

        raw_entries: list[tuple[str, int]] = []
        reader.seek(MFG_HEADER_SIZE)
        for i in range(count):
            record = reader.read_exact(MFG_ENTRY_SIZE)
            raw_name = record[:MFG_NAME_SIZE]
            offset = struct.unpack_from("<I", record, MFG_NAME_SIZE)[0]
            name = _decode_name(raw_name)
            if not name:
                raise CorruptArchiveError(f"Empty MFG entry name at index {i}")
            if offset > reader.length:
                raise CorruptArchiveError(
                    f"MFG entry '{name}' offset out of bounds (offset={offset}, file_size={reader.length})"
                )
            raw_entries.append((name, offset))

        entries: list[Entry] = []
        for i, (name, offset) in enumerate(raw_entries):
            next_offset = raw_entries[i + 1][1] if i + 1 < count else reader.length
            if next_offset < offset or next_offset > reader.length:
                raise CorruptArchiveError(
                    f"MFG entry '{name}' has invalid bounds (offset={offset}, next_offset={next_offset})"
                )
            size = next_offset - offset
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
        """Extract raw bytes for a single MFG archive entry."""
        if entry.size == 0:
            return b""
        if entry.offset < 0 or entry.offset + entry.size > reader.length:
            raise CorruptArchiveError(f"Entry '{entry.name}' extends beyond MFG archive bounds")

        reader.seek(entry.offset)
        return reader.read_exact(entry.size)
