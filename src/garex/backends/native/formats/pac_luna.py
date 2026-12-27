"""LunaSoft PAC/LUNA (.pac) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/LunaSoft/ArcPAC.cs
- Specification: docs/formats/PAC_LUNA.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

PAC_LUNA_MAGIC = b"\x82\xcf\x82\xad"  # 0xAD82CF82 (ぱく in CP932)
PAC_LUNA_HEADER_SIZE = 0x10
PAC_LUNA_NAME_FIELD_SIZE = 0x100
PAC_LUNA_SIZE_POS_32 = 0x104
PAC_LUNA_SIZE_POS_64 = 0x108
PAC_LUNA_ENTRY_SIZE_32 = PAC_LUNA_SIZE_POS_32 + 8  # 0x10C
PAC_LUNA_ENTRY_SIZE_64 = PAC_LUNA_SIZE_POS_64 + 8  # 0x110
MAX_PAC_LUNA_ENTRIES = 500_000
MAX_UINT32 = 0xFFFF_FFFF


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("bmp", "png", "jpg", "jpeg", "tga", "dds"):
        return "image"
    if ext in ("wav", "ogg", "mp3", "flac"):
        return "audio"
    if ext in ("txt", "scr", "ks", "xml", "json"):
        return "script"
    return "unknown"


def _read_index(
    reader: BinaryReader,
    count: int,
    base_offset: int,
    *,
    long_offsets: bool,
) -> list[Entry] | None:
    """Attempt to parse the PAC/LUNA directory table using 32-bit or 64-bit offsets."""
    size_pos = PAC_LUNA_SIZE_POS_64 if long_offsets else PAC_LUNA_SIZE_POS_32
    entry_size = size_pos + 8
    dir_end = PAC_LUNA_HEADER_SIZE + count * entry_size
    if dir_end > reader.length:
        return None

    entries: list[Entry] = []
    cur_offset = PAC_LUNA_HEADER_SIZE
    for _ in range(count):
        reader.seek(cur_offset)
        record = reader.read_exact(entry_size)
        if long_offsets:
            rel_offset, size, name_length = struct.unpack_from("<qII", record, PAC_LUNA_NAME_FIELD_SIZE)
        else:
            rel_offset, size, name_length = struct.unpack_from("<III", record, PAC_LUNA_NAME_FIELD_SIZE)

        if name_length == 0 or name_length > PAC_LUNA_NAME_FIELD_SIZE:
            return None

        entry_offset = base_offset + rel_offset
        if entry_offset < 0 or entry_offset > reader.length or size > reader.length - entry_offset:
            return None

        raw_name = record[:name_length].split(b"\x00", 1)[0]
        name = raw_name.decode("cp932", errors="replace").replace("\\", "/")
        entries.append(
            Entry(
                name=name,
                size=size,
                packed_size=None,
                offset=entry_offset,
                type=_detect_type(name),
            )
        )
        cur_offset += entry_size

    return entries


@register_format
class PacLunaFormat(NativeFormat):
    """LunaSoft PAC/LUNA resource archive decoder and creator."""

    tag: ClassVar[str] = "PAC/LUNA"
    description: ClassVar[str] = "LunaSoft resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("pac",)
    aliases: ClassVar[tuple[str, ...]] = ("LUNASOFT/PAC",)
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for PAC/LUNA magic, sane count, and valid 32-bit or 64-bit index."""
        if reader.length < PAC_LUNA_HEADER_SIZE:
            return False
        try:
            reader.seek(0)
            if reader.read_bytes(4) != PAC_LUNA_MAGIC:
                return False
            count = reader.read_i32()
            if count <= 0 or count > MAX_PAC_LUNA_ENTRIES:
                return False
            base_offset = reader.read_u32()
            if base_offset > reader.length:
                return False
            if _read_index(reader, count, base_offset, long_offsets=False) is not None:
                return True
            return _read_index(reader, count, base_offset, long_offsets=True) is not None
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all entries in the PAC/LUNA archive."""
        if reader.length < PAC_LUNA_HEADER_SIZE:
            raise CorruptArchiveError("PAC/LUNA archive header truncated")

        reader.seek(0)
        if reader.read_bytes(4) != PAC_LUNA_MAGIC:
            raise CorruptArchiveError("Invalid PAC/LUNA archive signature")

        count = reader.read_i32()
        if count <= 0 or count > MAX_PAC_LUNA_ENTRIES:
            raise CorruptArchiveError(f"Invalid PAC/LUNA entry count: {count}")

        base_offset = reader.read_u32()
        if base_offset > reader.length:
            raise CorruptArchiveError(
                f"PAC/LUNA base offset out of bounds (base_offset={base_offset}, length={reader.length})"
            )

        entries = _read_index(reader, count, base_offset, long_offsets=False)
        if entries is None:
            entries = _read_index(reader, count, base_offset, long_offsets=True)
        if entries is None:
            raise CorruptArchiveError("Invalid or out-of-bounds PAC/LUNA directory index")

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract a single raw entry payload from the PAC/LUNA archive."""
        if entry.size == 0:
            return b""
        if entry.offset < 0 or entry.offset > reader.length or entry.size > reader.length - entry.offset:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond PAC/LUNA archive bounds"
            )
        reader.seek(entry.offset)
        return reader.read_exact(entry.size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new PAC/LUNA archive using 32-bit relative offsets."""
        count = len(files)
        if count <= 0 or count > MAX_PAC_LUNA_ENTRIES:
            raise ValueError(f"PAC/LUNA entry count must be between 1 and {MAX_PAC_LUNA_ENTRIES}")

        encoded_items: list[tuple[bytes, bytes]] = []
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            try:
                raw_name = clean_name.encode("cp932")
            except UnicodeEncodeError as exc:
                raise ValueError(f"PAC/LUNA entry name is not valid CP932: '{clean_name}'") from exc
            if len(raw_name) == 0 or len(raw_name) > PAC_LUNA_NAME_FIELD_SIZE:
                raise ValueError(
                    f"PAC/LUNA entry name must be 1..{PAC_LUNA_NAME_FIELD_SIZE} CP932 bytes: '{clean_name}'"
                )
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > MAX_UINT32:
                raise ValueError(f"PAC/LUNA entry '{clean_name}' exceeds uint32 size limit")
            encoded_items.append((raw_name, payload))

        data_start = PAC_LUNA_HEADER_SIZE + count * PAC_LUNA_ENTRY_SIZE_32
        if data_start > MAX_UINT32:
            raise ValueError("PAC/LUNA directory table exceeds uint32 base offset limit")

        output.seek(0)
        output.write(b"\x00" * data_start)

        directory = bytearray(count * PAC_LUNA_ENTRY_SIZE_32)
        for idx, (raw_name, payload) in enumerate(encoded_items):
            rel_offset = output.tell() - data_start
            if rel_offset > MAX_UINT32:
                raise ValueError("PAC/LUNA archive payload exceeds uint32 relative offset limit")
            output.write(payload)

            rec_off = idx * PAC_LUNA_ENTRY_SIZE_32
            directory[rec_off : rec_off + len(raw_name)] = raw_name
            struct.pack_into(
                "<III",
                directory,
                rec_off + PAC_LUNA_NAME_FIELD_SIZE,
                rel_offset,
                len(payload),
                len(raw_name),
            )

        output.seek(0)
        output.write(struct.pack("<4siII", PAC_LUNA_MAGIC, count, data_start, 0))
        output.write(directory)
