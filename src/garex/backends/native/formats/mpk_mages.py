"""MAGES engine MPK (.mpk) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/NitroPlus/ArcMPK.cs
- Specification: docs/formats/MPK_MAGES.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

MPK_MAGIC = b"MPK\x00"
MPK_HEADER_SIZE = 0x48
MPK_ENTRY_SIZE = 0x100
MPK_NAME_OFFSET = 0x18
MPK_NAME_LENGTH = 0xE0
MAX_MPK_ENTRIES = 0x40000  # 262,144 (matches GARbro IsSaneCount upper bound)


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("bmp", "png", "jpg", "jpeg", "dds", "tga", "lay", "pic"):
        return "image"
    if ext in ("wav", "ogg", "mp3", "adx", "hca"):
        return "audio"
    if ext in ("scx", "scr", "txt", "msb", "scb"):
        return "script"
    return "unknown"


def _decode_name(raw: bytes) -> str:
    null_pos = raw.find(b"\x00")
    if null_pos != -1:
        raw = raw[:null_pos]
    return raw.decode("cp932", errors="replace").replace("\\", "/")


@register_format
class MpkMagesFormat(NativeFormat):
    """MAGES engine MPK resource archive decoder."""

    tag: ClassVar[str] = "MPK/MAGES"
    description: ClassVar[str] = "MAGES engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("mpk",)
    aliases: ClassVar[tuple[str, ...]] = ("MPK", "MAGES")
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for MPK\\0 magic, sane entry count, and valid first-entry bounds."""
        if reader.length < MPK_HEADER_SIZE:
            return False
        try:
            reader.seek(0)
            if reader.read_bytes(4) != MPK_MAGIC:
                return False
            reader.seek(8)
            count = reader.read_i32()
            if not (0 < count < MAX_MPK_ENTRIES):
                return False
            index_end = MPK_HEADER_SIZE + count * MPK_ENTRY_SIZE
            if index_end > reader.length:
                return False
            reader.seek(MPK_HEADER_SIZE)
            first_offset = reader.read_i64()
            first_size = reader.read_u32()
            if first_offset < 0 or first_offset > reader.length:
                return False
            if first_offset + first_size > reader.length:
                return False
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the MPK/MAGES directory table and return archive info and entries."""
        if reader.length < MPK_HEADER_SIZE:
            raise CorruptArchiveError("MPK/MAGES archive header truncated")

        reader.seek(0)
        if reader.read_bytes(4) != MPK_MAGIC:
            raise CorruptArchiveError("Invalid MPK/MAGES archive signature")

        reader.seek(8)
        count = reader.read_i32()
        if not (0 < count < MAX_MPK_ENTRIES):
            raise CorruptArchiveError(f"Invalid MPK/MAGES entry count: {count}")

        index_end = MPK_HEADER_SIZE + count * MPK_ENTRY_SIZE
        if index_end > reader.length:
            raise CorruptArchiveError(
                f"MPK/MAGES index table truncated (expected {index_end} bytes, got {reader.length})"
            )

        entries: list[Entry] = []
        reader.seek(MPK_HEADER_SIZE)
        for idx in range(count):
            record = reader.read_exact(MPK_ENTRY_SIZE)
            offset = struct.unpack_from("<q", record, 0)[0]
            stored_size = struct.unpack_from("<I", record, 8)[0]
            unpacked_size = struct.unpack_from("<I", record, 0x10)[0]
            if offset < 0 or offset > reader.length or offset + stored_size > reader.length:
                raise CorruptArchiveError(
                    f"MPK/MAGES entry #{idx} payload out of bounds "
                    f"(offset={offset}, size={stored_size}, file_size={reader.length})"
                )

            raw_name = record[MPK_NAME_OFFSET : MPK_NAME_OFFSET + MPK_NAME_LENGTH]
            name = _decode_name(raw_name)
            size = unpacked_size if unpacked_size else stored_size
            packed_size = stored_size if (unpacked_size and unpacked_size != stored_size) else None
            entries.append(
                Entry(
                    name=name,
                    size=size,
                    packed_size=packed_size,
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
        """Read raw payload bytes for a single entry."""
        read_size = entry.packed_size if entry.packed_size is not None else entry.size
        if read_size == 0:
            return b""
        if entry.offset < 0 or entry.offset > reader.length or entry.offset + read_size > reader.length:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond MPK/MAGES archive bounds"
            )
        reader.seek(entry.offset)
        return reader.read_exact(read_size)
