"""MangaGamer PAC/SHA (.pac) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/MangaGamer/ArcSHA.cs
- Specification: docs/formats/PAC_SHA.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

PAC_SHA_MAGIC = b"SHA_"
PAC_SHA_HEADER_SIZE = 0x0C
PAC_SHA_ENTRY_SIZE = 0x50
PAC_SHA_MAX_NAME_LENGTH = 0x3F
MAX_PAC_SHA_ENTRIES = 500_000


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
class PacShaFormat(NativeFormat):
    """MangaGamer PAC/SHA resource archive decoder and creator."""

    tag: ClassVar[str] = "PAC/SHA"
    description: ClassVar[str] = "MG resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("pac",)
    aliases: ClassVar[tuple[str, ...]] = ("SHA",)
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for SHA_ magic, valid entry count, and bounded header/directory."""
        if reader.length < PAC_SHA_HEADER_SIZE:
            return False
        try:
            reader.seek(0)
            if reader.read_bytes(4) != PAC_SHA_MAGIC:
                return False
            reader.seek(8)
            count = reader.read_i32()
            if count <= 0 or count > MAX_PAC_SHA_ENTRIES:
                return False
            dir_end = PAC_SHA_HEADER_SIZE + count * PAC_SHA_ENTRY_SIZE
            if dir_end > reader.length:
                return False
            reader.seek(PAC_SHA_HEADER_SIZE)
            name_len = reader.read_u8()
            if name_len == 0 or name_len > PAC_SHA_MAX_NAME_LENGTH:
                return False
            reader.seek(PAC_SHA_HEADER_SIZE + 0x40)
            offset = reader.read_u32()
            size = reader.read_u32()
            return offset <= reader.length and size <= reader.length - offset
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all entries in the PAC/SHA archive."""
        if reader.length < PAC_SHA_HEADER_SIZE:
            raise CorruptArchiveError("PAC/SHA archive header truncated")

        reader.seek(0)
        if reader.read_bytes(4) != PAC_SHA_MAGIC:
            raise CorruptArchiveError("Invalid PAC/SHA archive signature")

        reader.seek(8)
        count = reader.read_i32()
        if count <= 0 or count > MAX_PAC_SHA_ENTRIES:
            raise CorruptArchiveError(f"Invalid PAC/SHA entry count: {count}")

        dir_end = PAC_SHA_HEADER_SIZE + count * PAC_SHA_ENTRY_SIZE
        if dir_end > reader.length:
            raise CorruptArchiveError(
                f"PAC/SHA directory table out of bounds (count={count}, dir_end={dir_end})"
            )

        entries: list[Entry] = []
        cur_offset = PAC_SHA_HEADER_SIZE
        for i in range(count):
            reader.seek(cur_offset)
            record = reader.read_exact(PAC_SHA_ENTRY_SIZE)
            name_length = record[0]
            if name_length == 0 or name_length > PAC_SHA_MAX_NAME_LENGTH:
                raise CorruptArchiveError(
                    f"Invalid PAC/SHA entry name length at index {i}: {name_length}"
                )
            raw_name = record[1 : 1 + name_length]
            name = raw_name.decode("utf-8", errors="replace").replace("\\", "/")
            offset, size = struct.unpack_from("<II", record, 0x40)
            if offset > reader.length or size > reader.length - offset:
                raise CorruptArchiveError(
                    f"PAC/SHA entry '{name}' out of bounds (offset={offset}, size={size})"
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
            cur_offset += PAC_SHA_ENTRY_SIZE

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract a single raw entry payload from the PAC/SHA archive."""
        if entry.size == 0:
            return b""
        if entry.offset < 0 or entry.offset > reader.length or entry.size > reader.length - entry.offset:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond PAC/SHA archive bounds"
            )
        reader.seek(entry.offset)
        return reader.read_exact(entry.size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new PAC/SHA archive."""
        count = len(files)
        if count <= 0 or count > MAX_PAC_SHA_ENTRIES:
            raise ValueError(f"PAC/SHA entry count must be between 1 and {MAX_PAC_SHA_ENTRIES}")

        encoded_items: list[tuple[bytes, bytes]] = []
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            raw_name = clean_name.encode("utf-8")
            if len(raw_name) == 0 or len(raw_name) > PAC_SHA_MAX_NAME_LENGTH:
                raise ValueError(
                    f"PAC/SHA entry name must be 1..{PAC_SHA_MAX_NAME_LENGTH} UTF-8 bytes: '{clean_name}'"
                )
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            encoded_items.append((raw_name, full_path.read_bytes()))

        data_start = PAC_SHA_HEADER_SIZE + count * PAC_SHA_ENTRY_SIZE
        output.seek(0)
        output.write(b"\x00" * data_start)

        directory = bytearray(count * PAC_SHA_ENTRY_SIZE)
        for idx, (raw_name, payload) in enumerate(encoded_items):
            offset = output.tell()
            output.write(payload)
            rec_off = idx * PAC_SHA_ENTRY_SIZE
            directory[rec_off] = len(raw_name)
            directory[rec_off + 1 : rec_off + 1 + len(raw_name)] = raw_name
            struct.pack_into("<II", directory, rec_off + 0x40, offset, len(payload))

        output.seek(0)
        output.write(struct.pack("<4sIi", PAC_SHA_MAGIC, 0, count))
        output.write(directory)
