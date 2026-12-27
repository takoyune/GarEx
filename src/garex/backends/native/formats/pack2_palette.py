"""Palette PACK2 resource archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Palette/ArcPAK2.cs
- Specification: docs/formats/PACK2_PALETTE.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

PACK2_MAGIC = b"\x05PACK2"
PACK2_HEADER_SIZE = 0x0A
PACK2_MIN_ENTRY_SIZE = 1 + 1 + 8  # name_len (1) + min name (1) + offset/size (8)
MAX_PACK2_ENTRIES = 0x40000  # 262,144 (GARbro IsSaneCount upper bound)
MAX_PACK2_NAME_LEN = 0xFF
_MAX_U32 = 0xFFFFFFFF


def _xor_ff(data: bytes) -> bytes:
    """Apply bitwise NOT (XOR 0xFF) to every byte."""
    return bytes(b ^ 0xFF for b in data)


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("bmp", "png", "jpg", "jpeg", "tga", "dds", "pga"):
        return "image"
    if ext in ("wav", "ogg", "mp3", "flac"):
        return "audio"
    if ext in ("txt", "scr", "ks", "xml", "json"):
        return "script"
    return "unknown"


@register_format
class Pack2PaletteFormat(NativeFormat):
    """Palette resource archive (`PACK2/Palette`) decoder and creator."""

    tag: ClassVar[str] = "PACK2/Palette"
    description: ClassVar[str] = "Palette resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("pak",)
    aliases: ClassVar[tuple[str, ...]] = ("PALETTE/PACK2", "PACK2")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for PACK2 magic, sane entry count, and valid first directory entry."""
        file_size = reader.length
        if file_size < PACK2_HEADER_SIZE:
            return False
        try:
            reader.seek(0)
            if reader.read_exact(6) != PACK2_MAGIC:
                return False
            count = reader.read_i32_le()
            if count <= 0 or count >= MAX_PACK2_ENTRIES:
                return False
            if count > (file_size - PACK2_HEADER_SIZE) // PACK2_MIN_ENTRY_SIZE:
                return False

            name_len = reader.read_u8()
            if name_len == 0 or PACK2_HEADER_SIZE + 1 + name_len + 8 > file_size:
                return False
            raw_name = _xor_ff(reader.read_exact(name_len))
            name = raw_name.decode("cp932", errors="replace")
            if not name or not name.strip():
                return False
            offset, size = struct.unpack("<II", reader.read_exact(8))
            first_entry_end = reader.tell()
            return (
                offset >= first_entry_end
                and offset <= file_size
                and size <= file_size - offset
            )
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the PACK2/Palette variable-length index table and return entries."""
        file_size = reader.length
        if file_size < PACK2_HEADER_SIZE:
            raise CorruptArchiveError(
                f"PACK2/Palette archive header truncated (size={file_size})"
            )

        reader.seek(0)
        magic = reader.read_exact(6)
        if magic != PACK2_MAGIC:
            raise CorruptArchiveError(f"Invalid PACK2/Palette magic: {magic!r}")

        count = reader.read_i32_le()
        if count <= 0 or count >= MAX_PACK2_ENTRIES:
            raise CorruptArchiveError(f"Invalid PACK2/Palette entry count: {count}")
        if count > (file_size - PACK2_HEADER_SIZE) // PACK2_MIN_ENTRY_SIZE:
            raise CorruptArchiveError(
                f"PACK2/Palette entry count {count} exceeds file size ({file_size})"
            )

        raw_entries: list[tuple[str, int, int]] = []
        for idx in range(count):
            pos = reader.tell()
            if pos >= file_size:
                raise CorruptArchiveError(
                    f"PACK2/Palette index truncated before entry #{idx} (pos={pos}, file_size={file_size})"
                )
            name_len = reader.read_u8()
            if name_len == 0:
                raise CorruptArchiveError(
                    f"PACK2/Palette entry #{idx} has empty filename (length=0)"
                )
            if name_len + 8 > file_size - reader.tell():
                raise CorruptArchiveError(
                    f"PACK2/Palette entry #{idx} truncated in index table "
                    f"(pos={reader.tell()}, name_len={name_len}, file_size={file_size})"
                )
            raw_name = _xor_ff(reader.read_exact(name_len))
            name = raw_name.decode("cp932", errors="replace").replace("\\", "/")
            if not name or not name.strip():
                raise CorruptArchiveError(
                    f"PACK2/Palette entry #{idx} has empty or whitespace-only name"
                )
            offset, size = struct.unpack("<II", reader.read_exact(8))
            raw_entries.append((name, offset, size))

        index_end = reader.tell()
        entries: list[Entry] = []
        for name, offset, size in raw_entries:
            if offset < index_end:
                raise CorruptArchiveError(
                    f"PACK2/Palette entry '{name}' offset {offset} overlaps index table "
                    f"(index_end={index_end})"
                )
            if offset > file_size or size > file_size - offset:
                raise CorruptArchiveError(
                    f"PACK2/Palette entry '{name}' extends beyond file "
                    f"(offset={offset}, size={size}, file_size={file_size})"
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
        """Read raw uncompressed entry bytes with strict bounds checks."""
        if entry.size < 0:
            raise CorruptArchiveError(
                f"Negative size {entry.size} for PACK2/Palette entry '{entry.name}'"
            )
        if entry.size == 0:
            return b""
        if (
            entry.offset < 0
            or entry.offset > reader.length
            or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"PACK2/Palette entry '{entry.name}' extends beyond archive bounds "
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
        """Create a new PACK2/Palette archive."""
        count = len(files)
        if count <= 0 or count >= MAX_PACK2_ENTRIES:
            raise ValueError(
                f"PACK2/Palette entry count must be between 1 and {MAX_PACK2_ENTRIES - 1}"
            )

        encoded_items: list[tuple[bytes, bytes]] = []
        index_size = 0
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name or not clean_name.strip():
                raise ValueError(f"PACK2/Palette entry name cannot be empty: {rel_path!r}")
            raw_name = clean_name.encode("cp932")
            if len(raw_name) == 0 or len(raw_name) > MAX_PACK2_NAME_LEN:
                raise ValueError(
                    f"PACK2/Palette entry name exceeds {MAX_PACK2_NAME_LEN} CP932 bytes: '{clean_name}'"
                )
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > _MAX_U32:
                raise ValueError(
                    f"PACK2/Palette entry '{clean_name}' exceeds uint32 size limit"
                )
            encoded_items.append((raw_name, payload))
            index_size += 1 + len(raw_name) + 8

        data_offset = PACK2_HEADER_SIZE + index_size
        output.seek(0)
        output.write(b"\x00" * data_offset)

        index_table = bytearray()
        for raw_name, payload in encoded_items:
            offset = output.tell()
            if offset > _MAX_U32:
                raise ValueError("PACK2/Palette archive offset exceeds uint32 limit")
            output.write(payload)
            index_table.append(len(raw_name))
            index_table.extend(_xor_ff(raw_name))
            index_table.extend(struct.pack("<II", offset, len(payload)))

        output.seek(0)
        output.write(struct.pack("<6si", PACK2_MAGIC, count))
        output.write(index_table)
