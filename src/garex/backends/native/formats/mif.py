"""BasiL MIF (.mif) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Basil/ArcMIF.cs
- Specification: docs/formats/MIF.md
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

MIF_MAGIC = b"MIF\x00"
MIF_HEADER_SIZE = 8
MIF_ENTRY_SIZE = 0x18
MIF_NAME_SIZE = 0x10
MAX_MIF_ENTRIES = 0xFFFFF
MAX_UINT32 = 0xFFFFFFFF


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("bmp", "png", "jpg", "jpeg", "tga", "ngc", "gra", "g00"):
        return "image"
    if ext in ("wav", "ogg", "mp3", "mid"):
        return "audio"
    if ext in ("txt", "scr", "ini", "ks", "mes"):
        return "script"
    return "unknown"


def _decode_name(raw: bytes) -> str:
    null_pos = raw.find(b"\x00")
    if null_pos != -1:
        raw = raw[:null_pos]
    return raw.decode("cp932", errors="replace").replace("\\", "/")


@register_format
class MifFormat(NativeFormat):
    """BasiL MIF resource archive decoder and creator."""

    tag: ClassVar[str] = "MIF"
    description: ClassVar[str] = "BasiL resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("mif",)
    aliases: ClassVar[tuple[str, ...]] = ("BASIL/MIF",)
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for MIF\\0 magic, valid entry count, and bounded index/first entry."""
        if reader.length < MIF_HEADER_SIZE + MIF_ENTRY_SIZE:
            return False
        try:
            reader.seek(0)
            if reader.read_bytes(4) != MIF_MAGIC:
                return False
            count = struct.unpack("<i", reader.read_exact(4))[0]
            if count <= 0 or count > MAX_MIF_ENTRIES:
                return False
            index_end = MIF_HEADER_SIZE + count * MIF_ENTRY_SIZE
            if index_end > reader.length:
                return False
            record = reader.read_exact(MIF_ENTRY_SIZE)
            if not _decode_name(record[:MIF_NAME_SIZE]):
                return False
            offset, size = struct.unpack_from("<II", record, MIF_NAME_SIZE)
            return offset <= reader.length and size <= reader.length - offset
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all entries in the BasiL MIF archive."""
        if reader.length < MIF_HEADER_SIZE:
            raise CorruptArchiveError("MIF archive header truncated")

        reader.seek(0)
        if reader.read_bytes(4) != MIF_MAGIC:
            raise CorruptArchiveError("Invalid MIF archive signature (expected 'MIF\\0')")

        count = struct.unpack("<i", reader.read_exact(4))[0]
        if count <= 0 or count > MAX_MIF_ENTRIES:
            raise CorruptArchiveError(f"Invalid MIF entry count: {count}")

        index_end = MIF_HEADER_SIZE + count * MIF_ENTRY_SIZE
        if index_end > reader.length:
            raise CorruptArchiveError(
                f"MIF index table truncated (expected {index_end} bytes, file is {reader.length} bytes)"
            )

        entries: list[Entry] = []
        reader.seek(MIF_HEADER_SIZE)
        for i in range(count):
            record = reader.read_exact(MIF_ENTRY_SIZE)
            name = _decode_name(record[:MIF_NAME_SIZE])
            if not name:
                raise CorruptArchiveError(f"Empty MIF entry name at index {i}")
            offset, size = struct.unpack_from("<II", record, MIF_NAME_SIZE)
            if offset > reader.length or size > reader.length - offset:
                raise CorruptArchiveError(
                    f"MIF entry '{name}' out of bounds "
                    f"(offset={offset}, size={size}, file_size={reader.length})"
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
        """Extract raw bytes for a single MIF archive entry."""
        if entry.size == 0:
            return b""
        if entry.offset < 0 or entry.size < 0 or entry.offset > reader.length or entry.size > reader.length - entry.offset:
            raise CorruptArchiveError(f"Entry '{entry.name}' extends beyond MIF archive bounds")

        reader.seek(entry.offset)
        return reader.read_exact(entry.size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a BasiL MIF archive from the given file list."""
        count = len(files)
        if count <= 0 or count > MAX_MIF_ENTRIES:
            raise ValueError(f"MIF archive entry count must be in 1..{MAX_MIF_ENTRIES}, got {count}")

        offset = MIF_HEADER_SIZE + count * MIF_ENTRY_SIZE
        if offset > MAX_UINT32:
            raise ValueError("MIF index table exceeds 32-bit offset limit")

        index_records: list[tuple[bytes, int, int]] = []
        payloads: list[bytes] = []

        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            content = full_path.read_bytes()
            size = len(content)

            clean_name = os.path.basename(rel_path)
            raw_name = clean_name.encode("cp932")
            if not raw_name or len(raw_name) > MIF_NAME_SIZE:
                raise ValueError(
                    f"MIF entry name must encode to 1..{MIF_NAME_SIZE} CP932 bytes: {clean_name!r}"
                )
            padded_name = raw_name.ljust(MIF_NAME_SIZE, b"\x00")

            if offset > MAX_UINT32 or size > MAX_UINT32 or offset + size > MAX_UINT32:
                raise ValueError(f"MIF archive exceeds 32-bit offset/size limit at '{clean_name}'")

            index_records.append((padded_name, offset, size))
            payloads.append(content)
            offset += size

        output.write(struct.pack("<4si", MIF_MAGIC, count))
        for padded_name, entry_offset, entry_size in index_records:
            output.write(struct.pack("<16sII", padded_name, entry_offset, entry_size))
        for content in payloads:
            if content:
                output.write(content)
