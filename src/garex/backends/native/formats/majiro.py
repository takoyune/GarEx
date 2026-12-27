"""Majiro (.arc) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Majiro/ArcMajiro.cs
- Specification: docs/formats/MAJIRO.md
"""

from __future__ import annotations

import binascii
import os
import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("mjo", "txt", "ini", "dat"):
        return "script"
    if ext in ("rc8", "rct", "bmp", "png", "jpg"):
        return "image"
    if ext in ("wav", "ogg", "mp3"):
        return "audio"
    return "unknown"


@register_format
class MajiroArcFormat(NativeFormat):
    """Majiro game engine resource archive decoder and creator."""

    tag: ClassVar[str] = "MAJIRO"
    description: ClassVar[str] = "Majiro game engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("arc",)
    aliases: ClassVar[tuple[str, ...]] = ("MAJIROARC",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for MajiroArc signature and valid lookup table offsets."""
        if reader.length < 28:
            return False
        try:
            reader.seek(0)
            sig = reader.read_exact(16)
            if not sig.startswith(b"MajiroArcV"):
                return False
            version_byte = sig[10]
            if version_byte not in (ord("1"), ord("2"), ord("3")):
                return False
            if sig[11:16] != b".000\x00":
                return False

            count = reader.read_i32()
            names_offset = reader.read_u32()
            data_offset = reader.read_u32()

            if count <= 0 or count > 500000:
                return False
            if data_offset <= names_offset or data_offset >= reader.length:
                return False

            version = version_byte - ord("0")
            entry_size = 4 * (version + 1)
            table_size = (count + (1 if version == 1 else 0)) * entry_size
            return 0x1C + table_size == names_offset
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse Majiro lookup table (v1/v2/v3) and names block."""
        if reader.length < 28:
            raise CorruptArchiveError(f"File too small to be a Majiro archive '{path.name}'")

        reader.seek(0)
        sig = reader.read_exact(16)
        if (
            not sig.startswith(b"MajiroArcV")
            or sig[10] not in (ord("1"), ord("2"), ord("3"))
            or sig[11:16] != b".000\x00"
        ):
            raise CorruptArchiveError(f"Invalid Majiro archive signature in '{path.name}'")

        version = sig[10] - ord("0")
        count = reader.read_i32()
        names_offset = reader.read_u32()
        data_offset = reader.read_u32()

        if count <= 0 or count > 500000:
            raise CorruptArchiveError(f"Invalid entry count {count} in '{path.name}'")
        if data_offset <= names_offset or data_offset > reader.length:
            raise CorruptArchiveError(f"Invalid names or data offset in '{path.name}'")

        entry_size = 4 * (version + 1)
        table_size = (count + (1 if version == 1 else 0)) * entry_size
        if 0x1C + table_size != names_offset:
            raise CorruptArchiveError(f"Lookup table size mismatch in '{path.name}'")

        # Read null-terminated names block
        names_size = data_offset - names_offset
        reader.seek(names_offset)
        names_buf = reader.read_exact(names_size)
        raw_names = names_buf.split(b"\x00")
        if len(raw_names) < count:
            raise CorruptArchiveError(f"Insufficient filename records in '{path.name}'")

        # Parse lookup table
        reader.seek(0x1C)
        entries: list[Entry] = []

        if version == 1:
            table_data = reader.read_exact((count + 1) * 8)
            offsets: list[int] = []
            for i in range(count + 1):
                _h, off = struct.unpack_from("<II", table_data, i * 8)
                offsets.append(off)

            for i in range(count):
                name = raw_names[i].decode("cp932", errors="replace").replace("\\", "/")
                off = offsets[i]
                next_off = offsets[i + 1]
                sz = max(0, next_off - off)
                if off + sz > reader.length:
                    raise CorruptArchiveError(f"Entry '{name}' extends beyond file boundary")
                entry_type = _detect_type(name)
                entries.append(
                    Entry(
                        name=name,
                        size=sz,
                        packed_size=None,
                        offset=off,
                        type=entry_type,
                    )
                )

        elif version == 2:
            table_data = reader.read_exact(count * 12)
            for i in range(count):
                name = raw_names[i].decode("cp932", errors="replace").replace("\\", "/")
                _h, off, sz = struct.unpack_from("<III", table_data, i * 12)
                if off + sz > reader.length:
                    raise CorruptArchiveError(f"Entry '{name}' extends beyond file boundary")
                entry_type = _detect_type(name)
                entries.append(
                    Entry(
                        name=name,
                        size=sz,
                        packed_size=None,
                        offset=off,
                        type=entry_type,
                    )
                )

        elif version == 3:
            table_data = reader.read_exact(count * 16)
            for i in range(count):
                name = raw_names[i].decode("cp932", errors="replace").replace("\\", "/")
                _h, off, sz = struct.unpack_from("<QII", table_data, i * 16)
                if off + sz > reader.length:
                    raise CorruptArchiveError(f"Entry '{name}' extends beyond file boundary")
                entry_type = _detect_type(name)
                entries.append(
                    Entry(
                        name=name,
                        size=sz,
                        packed_size=None,
                        offset=off,
                        type=entry_type,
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
        """Read raw uncompressed payload bytes."""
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
        """Create a standard Version 1 Majiro archive with CRC-32 sorted entries."""
        items: list[tuple[str, bytes, int, bytes]] = []
        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            content = full_path.read_bytes()
            clean_name = os.path.basename(rel_path)
            name_bytes = clean_name.encode("cp932", errors="replace")
            crc = binascii.crc32(name_bytes) & 0xFFFFFFFF
            items.append((clean_name, name_bytes, crc, content))

        # Sort entries by 32-bit CRC ascending
        items.sort(key=lambda x: x[2])

        count = len(items)
        names_offset = 0x1C + (count + 1) * 8

        names_block = bytearray()
        for _, name_bytes, _, _ in items:
            names_block += name_bytes + b"\x00"

        data_offset = names_offset + len(names_block)

        table_records: list[tuple[int, int]] = []
        curr_off = data_offset
        for _, _, crc, content in items:
            table_records.append((crc, curr_off))
            curr_off += len(content)
        end_offset = curr_off
        table_records.append((0, end_offset))  # Sentinel record

        # 1. Header (28 bytes)
        output.write(b"MajiroArcV1.000\x00")
        output.write(struct.pack("<III", count, names_offset, data_offset))

        # 2. Lookup Table
        for crc, off in table_records:
            output.write(struct.pack("<II", crc, off))

        # 3. Names Block
        output.write(names_block)

        # 4. Payloads
        for _, _, _, content in items:
            output.write(content)

