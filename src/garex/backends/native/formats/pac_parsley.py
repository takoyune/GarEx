"""Software House Parsley PAC/PARSLEY (.pac) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Software%20House%20Parsley/ArcPAC.cs
- Specification: docs/formats/PAC_PARSLEY.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

PAC_PARSLEY_MAGIC = b"PAC0"
PAC_PARSLEY_HEADER_SIZE = 0x08
PAC_PARSLEY_ENTRY_SIZE = 0x28
PAC_PARSLEY_NAME_SIZE = 0x20
MAX_PAC_PARSLEY_ENTRIES = 500_000
MAX_U32 = 0xFFFFFFFF


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("bmp", "png", "jpg", "jpeg", "tga", "dds"):
        return "image"
    if ext in ("wav", "ogg", "mp3", "flac"):
        return "audio"
    if ext in ("txt", "scr", "ks", "xml", "json"):
        return "script"
    return "unknown"


@register_format
class PacParsleyFormat(NativeFormat):
    """Software House Parsley CG archive decoder and creator."""

    tag: ClassVar[str] = "PAC/PARSLEY"
    description: ClassVar[str] = "Software House Parsley CG archive"
    extensions: ClassVar[tuple[str, ...]] = ("pac",)
    aliases: ClassVar[tuple[str, ...]] = ("PARSLEY/PAC",)
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for PAC0 magic, valid entry count, and bounded header/directory."""
        if reader.length < PAC_PARSLEY_HEADER_SIZE:
            return False
        try:
            reader.seek(0)
            if reader.read_bytes(4) != PAC_PARSLEY_MAGIC:
                return False
            count = reader.read_i32()
            if count <= 0 or count > MAX_PAC_PARSLEY_ENTRIES:
                return False
            dir_end = PAC_PARSLEY_HEADER_SIZE + count * PAC_PARSLEY_ENTRY_SIZE
            if dir_end > reader.length:
                return False
            reader.seek(PAC_PARSLEY_HEADER_SIZE)
            record = reader.read_exact(PAC_PARSLEY_ENTRY_SIZE)
            raw_name = record[:PAC_PARSLEY_NAME_SIZE].split(b"\x00", 1)[0]
            if not raw_name:
                return False
            offset, size = struct.unpack_from("<II", record, PAC_PARSLEY_NAME_SIZE)
            return offset <= reader.length and size <= reader.length - offset
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all entries in the PAC/PARSLEY archive."""
        if reader.length < PAC_PARSLEY_HEADER_SIZE:
            raise CorruptArchiveError("PAC/PARSLEY archive header truncated")

        reader.seek(0)
        if reader.read_bytes(4) != PAC_PARSLEY_MAGIC:
            raise CorruptArchiveError("Invalid PAC/PARSLEY archive signature")

        count = reader.read_i32()
        if count <= 0 or count > MAX_PAC_PARSLEY_ENTRIES:
            raise CorruptArchiveError(f"Invalid PAC/PARSLEY entry count: {count}")

        dir_end = PAC_PARSLEY_HEADER_SIZE + count * PAC_PARSLEY_ENTRY_SIZE
        if dir_end > reader.length:
            raise CorruptArchiveError(
                f"PAC/PARSLEY directory table out of bounds (count={count}, dir_end={dir_end})"
            )

        entries: list[Entry] = []
        cur_offset = PAC_PARSLEY_HEADER_SIZE
        for i in range(count):
            reader.seek(cur_offset)
            record = reader.read_exact(PAC_PARSLEY_ENTRY_SIZE)
            raw_name = record[:PAC_PARSLEY_NAME_SIZE].split(b"\x00", 1)[0]
            if not raw_name:
                raise CorruptArchiveError(
                    f"Empty PAC/PARSLEY entry name at index {i}"
                )
            name = raw_name.decode("cp932", errors="replace").replace("\\", "/")
            offset, size = struct.unpack_from("<II", record, PAC_PARSLEY_NAME_SIZE)
            if offset > reader.length or size > reader.length - offset:
                raise CorruptArchiveError(
                    f"PAC/PARSLEY entry '{name}' out of bounds (offset={offset}, size={size})"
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
            cur_offset += PAC_PARSLEY_ENTRY_SIZE

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract a single raw entry payload from the PAC/PARSLEY archive."""
        if entry.size == 0:
            return b""
        if entry.offset < 0 or entry.offset > reader.length or entry.size > reader.length - entry.offset:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond PAC/PARSLEY archive bounds"
            )
        reader.seek(entry.offset)
        return reader.read_exact(entry.size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new PAC/PARSLEY archive."""
        count = len(files)
        if count <= 0 or count > MAX_PAC_PARSLEY_ENTRIES:
            raise ValueError(
                f"PAC/PARSLEY entry count must be between 1 and {MAX_PAC_PARSLEY_ENTRIES}"
            )

        encoded_items: list[tuple[bytes, bytes]] = []
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if "\x00" in clean_name:
                raise ValueError(f"PAC/PARSLEY entry name contains null byte: '{clean_name}'")
            raw_name = clean_name.encode("cp932")
            if len(raw_name) == 0 or len(raw_name) > PAC_PARSLEY_NAME_SIZE:
                raise ValueError(
                    f"PAC/PARSLEY entry name must be 1..{PAC_PARSLEY_NAME_SIZE} cp932 bytes: '{clean_name}'"
                )
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > MAX_U32:
                raise ValueError(f"PAC/PARSLEY entry payload exceeds uint32 size limit: '{clean_name}'")
            encoded_items.append((raw_name, payload))

        data_start = PAC_PARSLEY_HEADER_SIZE + count * PAC_PARSLEY_ENTRY_SIZE
        output.seek(0)
        output.write(b"\x00" * data_start)

        directory = bytearray(count * PAC_PARSLEY_ENTRY_SIZE)
        for idx, (raw_name, payload) in enumerate(encoded_items):
            offset = output.tell()
            if offset > MAX_U32:
                raise ValueError("PAC/PARSLEY archive exceeds uint32 offset limit")
            output.write(payload)
            rec_off = idx * PAC_PARSLEY_ENTRY_SIZE
            directory[rec_off : rec_off + len(raw_name)] = raw_name
            struct.pack_into("<II", directory, rec_off + PAC_PARSLEY_NAME_SIZE, offset, len(payload))

        output.seek(0)
        output.write(struct.pack("<4si", PAC_PARSLEY_MAGIC, count))
        output.write(directory)
