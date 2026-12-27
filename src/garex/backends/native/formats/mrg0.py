"""F&C Co. MRG/mrg0 (.mrg) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/FC01/ArcMRG0.cs
- Specification: docs/formats/MRG_MRG0.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

MRG0_MAGIC = b"mrg0"
HEADER_SIZE = 0x10
ENTRY_SIZE = 0x4C
NAME_SIZE = 0x40
MAX_MRG0_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)

_HEADER_STRUCT = struct.Struct("<4siII")
_ENTRY_SIZE_STRUCT = struct.Struct("<I")


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("bmp", "png", "jpg", "jpeg", "tga", "mcg", "acd", "grp"):
        return "image"
    if ext in ("ogg", "wav", "mp3", "flac", "mid"):
        return "audio"
    if ext in ("txt", "scr", "ini", "s", "mes"):
        return "script"
    return "unknown"


def _decode_name(raw: bytes) -> str:
    trimmed = raw.split(b"\x00", 1)[0]
    try:
        return trimmed.decode("cp932")
    except UnicodeDecodeError:
        return trimmed.decode("utf-8", errors="replace")


def _parse_index(reader: BinaryReader) -> list[Entry]:
    """Read and strictly validate the MRG/mrg0 header and directory table."""
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"MRG/mrg0 header truncated (size={file_size})")

    reader.seek(0)
    magic, count, base_data_offset, _reserved = _HEADER_STRUCT.unpack(
        reader.read_exact(HEADER_SIZE)
    )
    if magic != MRG0_MAGIC:
        raise CorruptArchiveError(f"Invalid MRG/mrg0 signature: {magic!r}")
    if count <= 0 or count >= MAX_MRG0_ENTRIES:
        raise CorruptArchiveError(f"Invalid MRG/mrg0 entry count: {count}")

    index_end = HEADER_SIZE + count * ENTRY_SIZE
    if base_data_offset < index_end:
        raise CorruptArchiveError(
            f"MRG/mrg0 data_offset {base_data_offset} overlaps index table (index_end={index_end})"
        )
    if base_data_offset > file_size:
        raise CorruptArchiveError(
            f"MRG/mrg0 data_offset {base_data_offset} exceeds file size ({file_size})"
        )

    raw_index = reader.read_exact(count * ENTRY_SIZE)
    entries: list[Entry] = []
    data_offset = base_data_offset

    for i in range(count):
        rec_start = i * ENTRY_SIZE
        raw_name = raw_index[rec_start : rec_start + NAME_SIZE]
        name = _decode_name(raw_name)
        if not name:
            raise CorruptArchiveError(f"Empty entry name at index {i} in MRG/mrg0 archive")

        (size,) = _ENTRY_SIZE_STRUCT.unpack_from(raw_index, rec_start + NAME_SIZE)
        if data_offset + size > file_size:
            raise CorruptArchiveError(
                f"MRG/mrg0 entry '{name}' extends beyond archive bounds "
                f"(offset={data_offset}, size={size}, file_size={file_size})"
            )

        entries.append(
            Entry(
                name=name,
                size=size,
                packed_size=None,
                offset=data_offset,
                type=_detect_type(name),
            )
        )
        data_offset += size

    return entries


@register_format
class Mrg0Format(NativeFormat):
    """F&C Co. engine resource archive (MRG/mrg0) decoder and creator."""

    tag: ClassVar[str] = "MRG/mrg0"
    description: ClassVar[str] = "F&C Co. engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("mrg",)
    aliases: ClassVar[tuple[str, ...]] = ("MRG0",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for 'mrg0' magic, valid header bounds, and sane entry placement."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            _parse_index(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all entries in the MRG/mrg0 archive."""
        entries = _parse_index(reader)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract a raw uncompressed entry payload."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")
        if entry.size == 0:
            return b""
        if entry.offset < 0 or entry.offset + entry.size > reader.length:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond MRG/mrg0 archive bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )

        reader.seek(entry.offset)
        return reader.read_exact(entry.size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new MRG/mrg0 archive with CP932-encoded flat filenames."""
        count = len(files)
        if count <= 0 or count >= MAX_MRG0_ENTRIES:
            raise ValueError(f"MRG/mrg0 entry count must be in 1..{MAX_MRG0_ENTRIES - 1}, got {count}")

        encoded_items: list[tuple[bytes, bytes]] = []
        for rel_path in files:
            entry_name = Path(rel_path).name
            if not entry_name:
                raise ValueError(f"Invalid empty entry name for path: {rel_path!r}")
            raw_name = entry_name.encode("cp932")
            if len(raw_name) > NAME_SIZE:
                raise ValueError(
                    f"Entry name '{entry_name}' exceeds {NAME_SIZE}-byte CP932 limit "
                    f"({len(raw_name)} bytes)"
                )
            full_path = (base_dir / rel_path) if base_dir is not None else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > 0xFFFFFFFF:
                raise ValueError(f"Entry '{entry_name}' exceeds uint32 size limit")
            encoded_items.append((raw_name, payload))

        data_offset = HEADER_SIZE + count * ENTRY_SIZE
        total_size = data_offset + sum(len(data) for _, data in encoded_items)
        if data_offset > 0xFFFFFFFF or total_size > 0xFFFFFFFF:
            raise ValueError("MRG/mrg0 archive exceeds uint32 offset limit")

        output.seek(0)
        output.write(_HEADER_STRUCT.pack(MRG0_MAGIC, count, data_offset, 0))

        for raw_name, payload in encoded_items:
            record = bytearray(ENTRY_SIZE)
            record[: len(raw_name)] = raw_name
            _ENTRY_SIZE_STRUCT.pack_into(record, NAME_SIZE, len(payload))
            output.write(record)

        for _, payload in encoded_items:
            output.write(payload)
