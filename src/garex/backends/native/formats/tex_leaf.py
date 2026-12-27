"""Leaf TEX textures archive decoder and creator (Pure Python).

Reference:
- Upstream C# implementation: https://github.com/morkt/GARbro/blob/master/ArcFormats/Leaf/ArcTEX.cs
- Specification: docs/formats/TEX_LEAF.md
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

_MAGIC = b"TEX "
_VERSION = b"PACK0.02"
_HEADER_SIZE = 0x20  # 32 bytes
_ENTRY_SIZE = 0x28  # 40 bytes per directory record
_NAME_SIZE = 0x20  # 32 bytes CP932/Shift-JIS null-padded name
_MAX_ENTRIES = 0x40000
_MAX_U32 = 0xFFFFFFFF


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("bmp", "png", "jpg", "jpeg", "tga", "dds", "lf3", "lfg", "g00"):
        return "image"
    if ext in ("wav", "ogg", "mp3", "mid", "wma"):
        return "audio"
    if ext in ("txt", "scr", "sdt", "dat", "cfg", "ini", "lua"):
        return "script"
    return "unknown"


def _decode_name(raw_name: bytes) -> str:
    trimmed = raw_name.split(b"\x00", 1)[0]
    if not trimmed:
        return ""
    return trimmed.decode("cp932", errors="replace")


@register_format
class TexLeafFormat(NativeFormat):
    """Leaf textures archive (.tex)."""

    tag: ClassVar[str] = "TEX/LEAF"
    description: ClassVar[str] = "Leaf textures archive"
    extensions: ClassVar[tuple[str, ...]] = ("tex",)
    aliases: ClassVar[tuple[str, ...]] = ("LEAF/TEX",)
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Check TEX/LEAF signature, PACK0.02 tag, directory bounds, and first entry."""
        if reader.length < _HEADER_SIZE + _ENTRY_SIZE:
            return False

        try:
            reader.seek(0)
            magic = reader.read_exact(4)
            if magic != _MAGIC:
                return False

            version = reader.read_exact(8)
            if version != _VERSION:
                return False

            count = reader.read_i32_le()
            if count <= 0 or count >= _MAX_ENTRIES:
                return False

            base_offset = _HEADER_SIZE + _ENTRY_SIZE * count
            if base_offset > reader.length:
                return False

            reader.seek(_HEADER_SIZE)
            first = reader.read_exact(_ENTRY_SIZE)
            if not _decode_name(first[:_NAME_SIZE]):
                return False

            rel_offset, size = struct.unpack_from("<II", first, _NAME_SIZE)
            offset = base_offset + rel_offset
            if offset > reader.length or size > reader.length - offset:
                return False

            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the TEX/LEAF directory table and return metadata plus entries."""
        if reader.length < _HEADER_SIZE:
            raise CorruptArchiveError(f"TEX/LEAF archive '{path.name}' is truncated before header")

        reader.seek(0)
        magic = reader.read_exact(4)
        if magic != _MAGIC:
            raise CorruptArchiveError(
                f"Invalid TEX/LEAF signature {magic!r} in '{path.name}' (expected {_MAGIC!r})"
            )

        version = reader.read_exact(8)
        if version != _VERSION:
            raise CorruptArchiveError(
                f"Invalid TEX/LEAF version tag {version!r} in '{path.name}' (expected {_VERSION!r})"
            )

        count = reader.read_i32_le()
        if count <= 0 or count >= _MAX_ENTRIES:
            raise CorruptArchiveError(f"Invalid TEX/LEAF entry count {count} in '{path.name}'")

        base_offset = _HEADER_SIZE + _ENTRY_SIZE * count
        if base_offset > reader.length:
            raise CorruptArchiveError(
                f"TEX/LEAF directory table ({base_offset} bytes) exceeds file size ({reader.length}) "
                f"in '{path.name}'"
            )

        reader.seek(_HEADER_SIZE)
        index_data = reader.read_exact(count * _ENTRY_SIZE)
        entries: list[Entry] = []

        for idx in range(count):
            pos = idx * _ENTRY_SIZE
            record = index_data[pos : pos + _ENTRY_SIZE]
            name = _decode_name(record[:_NAME_SIZE])
            if not name:
                raise CorruptArchiveError(
                    f"Empty entry name at index {idx} in TEX/LEAF archive '{path.name}'"
                )

            rel_offset, size = struct.unpack_from("<II", record, _NAME_SIZE)
            offset = base_offset + rel_offset
            if offset > reader.length or size > reader.length - offset:
                raise CorruptArchiveError(
                    f"TEX/LEAF entry '{name}' (offset={offset}, size={size}) out of bounds "
                    f"(file size {reader.length})"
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
        """Read a single uncompressed entry from the TEX/LEAF archive."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for TEX/LEAF entry '{entry.name}'")
        if entry.offset < 0:
            raise CorruptArchiveError(
                f"Negative offset {entry.offset} for TEX/LEAF entry '{entry.name}'"
            )
        if reader.length >= 0 and (
            entry.offset > reader.length or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"TEX/LEAF entry '{entry.name}' (offset={entry.offset}, size={entry.size}) extends "
                f"beyond archive bounds ({reader.length} bytes)"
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
        """Create a new TEX/LEAF (PACK0.02) archive."""
        count = len(files)
        if count <= 0 or count >= _MAX_ENTRIES:
            raise ValueError(f"TEX/LEAF entry count must be between 1 and {_MAX_ENTRIES - 1}")

        records: list[tuple[bytes, int, int, bytes]] = []
        rel_offset = 0

        for rel_path in files:
            clean_name = os.path.basename(rel_path)
            raw_name = clean_name.encode("cp932")
            if not raw_name or len(raw_name) > _NAME_SIZE:
                raise ValueError(
                    f"TEX/LEAF entry name must be 1..{_NAME_SIZE} CP932 bytes: '{clean_name}'"
                )

            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            size = len(payload)
            if size > _MAX_U32:
                raise ValueError(f"TEX/LEAF entry '{clean_name}' exceeds uint32 size limit")
            if rel_offset > _MAX_U32:
                raise ValueError(f"TEX/LEAF entry '{clean_name}' offset exceeds uint32 limit")

            records.append((raw_name.ljust(_NAME_SIZE, b"\x00"), rel_offset, size, payload))
            rel_offset += size

        header = bytearray(_HEADER_SIZE)
        header[0:4] = _MAGIC
        header[4:12] = _VERSION
        struct.pack_into("<i", header, 12, count)
        output.write(header)

        for padded_name, entry_rel_offset, size, _ in records:
            output.write(padded_name)
            output.write(struct.pack("<II", entry_rel_offset, size))

        for _, _, _, payload in records:
            output.write(payload)
