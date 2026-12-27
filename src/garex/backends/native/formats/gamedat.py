"""Pajamas Adventure System GAMEDAT (.dat/.pak) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Pajamas/ArcGameDat.cs
- Specification: docs/formats/GAMEDAT.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

GAMEDAT_PREFIX = b"GAMEDAT PAC"
GAMEDAT_HEADER_SIZE = 0x10
GAMEDAT_VERSION_1_BYTE = 0x4B  # 'K' -> "GAMEDAT PACK"
GAMEDAT_VERSION_2_BYTE = 0x32  # '2' -> "GAMEDAT PAC2"
GAMEDAT_NAME_LEN_V1 = 16
GAMEDAT_NAME_LEN_V2 = 32
GAMEDAT_INDEX_ENTRY_SIZE = 8
MAX_GAMEDAT_ENTRIES = 0xFFFFF
MAX_UINT32 = 0xFFFF_FFFF

PJADV_PLAIN_MAGIC = b"PJADV"
PJADV_CRYPT_MAGIC = b"\x95\x6b\x3c\x9d\x63"
PJADV_KEY_INIT = 0xC5
PJADV_KEY_STEP = 0x5C


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("bmp", "png", "jpg", "jpeg", "tga", "dds", "epa"):
        return "image"
    if ext in ("wav", "ogg", "mp3", "flac"):
        return "audio"
    if ext in ("txt", "bin", "scr", "ks", "xml", "json"):
        return "script"
    return "unknown"


def _pjadv_xor(data: bytes) -> bytes:
    """Apply the symmetric Pajamas PJADV XOR stream cipher."""
    out = bytearray(data)
    key = PJADV_KEY_INIT
    for idx in range(len(out)):
        out[idx] ^= key
        key = (key + PJADV_KEY_STEP) & 0xFF
    return bytes(out)


def _parse_header(reader: BinaryReader) -> tuple[int, int, int, int]:
    """Read and validate the 16-byte GAMEDAT header.

    Returns ``(version, name_length, count, base_offset)``.
    """
    if reader.length < GAMEDAT_HEADER_SIZE:
        raise CorruptArchiveError("GAMEDAT archive header truncated")

    reader.seek(0)
    header = reader.read_exact(GAMEDAT_HEADER_SIZE)
    if header[:11] != GAMEDAT_PREFIX:
        raise CorruptArchiveError("Invalid GAMEDAT archive signature")

    ver_byte = header[11]
    if ver_byte == GAMEDAT_VERSION_1_BYTE:
        version = 1
        name_length = GAMEDAT_NAME_LEN_V1
    elif ver_byte == GAMEDAT_VERSION_2_BYTE:
        version = 2
        name_length = GAMEDAT_NAME_LEN_V2
    else:
        raise CorruptArchiveError(f"Unsupported GAMEDAT version byte: 0x{ver_byte:02x}")

    (count,) = struct.unpack_from("<i", header, 0x0C)
    if count <= 0 or count > MAX_GAMEDAT_ENTRIES:
        raise CorruptArchiveError(f"Invalid GAMEDAT entry count: {count}")

    name_table_size = name_length * count
    index_table_size = GAMEDAT_INDEX_ENTRY_SIZE * count
    base_offset = GAMEDAT_HEADER_SIZE + name_table_size + index_table_size
    if base_offset > reader.length:
        raise CorruptArchiveError(
            f"GAMEDAT directory table exceeds archive length "
            f"(base_offset={base_offset}, length={reader.length})"
        )

    return version, name_length, count, base_offset


def _parse_directory(
    reader: BinaryReader,
    name_length: int,
    count: int,
    base_offset: int,
) -> list[Entry]:
    """Read and strictly bounds-check the split name and index tables."""
    name_table_size = name_length * count
    index_table_size = GAMEDAT_INDEX_ENTRY_SIZE * count

    reader.seek(GAMEDAT_HEADER_SIZE)
    name_table = reader.read_exact(name_table_size)
    index_table = reader.read_exact(index_table_size)

    entries: list[Entry] = []
    for idx in range(count):
        name_start = idx * name_length
        raw_name = name_table[name_start : name_start + name_length].split(b"\x00", 1)[0]
        if not raw_name:
            raise CorruptArchiveError(f"GAMEDAT entry {idx} has an empty filename")
        name = raw_name.decode("cp932", errors="replace").replace("\\", "/")

        rel_offset, size = struct.unpack_from("<II", index_table, idx * GAMEDAT_INDEX_ENTRY_SIZE)
        entry_offset = base_offset + rel_offset
        if entry_offset < base_offset or entry_offset > reader.length or size > reader.length - entry_offset:
            raise CorruptArchiveError(
                f"GAMEDAT entry '{name}' out of bounds "
                f"(offset={entry_offset}, size={size}, length={reader.length})"
            )

        entries.append(
            Entry(
                name=name,
                size=size,
                packed_size=None,
                offset=entry_offset,
                type=_detect_type(name),
            )
        )

    return entries


@register_format
class GamedatFormat(NativeFormat):
    """Pajamas Adventure System GAMEDAT resource archive decoder and creator."""

    tag: ClassVar[str] = "GAMEDAT"
    description: ClassVar[str] = "Pajamas Adventure System resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("dat", "pak")
    aliases: ClassVar[tuple[str, ...]] = ("PAJAMAS/GAMEDAT",)
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Strictly probe for GAMEDAT PACK/PAC2 magic, count, and valid entry placements."""
        try:
            _, name_length, count, base_offset = _parse_header(reader)
            _parse_directory(reader, name_length, count, base_offset)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all entries in the GAMEDAT archive."""
        _, name_length, count, base_offset = _parse_header(reader)
        entries = _parse_directory(reader, name_length, count, base_offset)

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract an entry payload, decrypting encrypted PJADV textdata.bin entries."""
        if entry.size == 0:
            return b""
        if entry.offset < 0 or entry.offset > reader.length or entry.size > reader.length - entry.offset:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond GAMEDAT archive bounds"
            )

        reader.seek(entry.offset)
        data = reader.read_exact(entry.size)

        if (
            entry.name.lower().endswith("textdata.bin")
            and len(data) >= len(PJADV_CRYPT_MAGIC)
            and data[: len(PJADV_CRYPT_MAGIC)] == PJADV_CRYPT_MAGIC
        ):
            return _pjadv_xor(data)
        return data

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new GAMEDAT PAC2 (v2) archive with 32-byte CP932 filename fields."""
        count = len(files)
        if count <= 0 or count > MAX_GAMEDAT_ENTRIES:
            raise ValueError(f"GAMEDAT entry count must be between 1 and {MAX_GAMEDAT_ENTRIES}")

        name_length = GAMEDAT_NAME_LEN_V2
        encoded_items: list[tuple[bytes, bytes]] = []
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            try:
                raw_name = clean_name.encode("cp932")
            except UnicodeEncodeError as exc:
                raise ValueError(f"GAMEDAT entry name is not valid CP932: '{clean_name}'") from exc
            if len(raw_name) == 0 or len(raw_name) > name_length:
                raise ValueError(
                    f"GAMEDAT entry name must be 1..{name_length} CP932 bytes: '{clean_name}'"
                )

            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if (
                clean_name.lower().endswith("textdata.bin")
                and payload.startswith(PJADV_PLAIN_MAGIC)
            ):
                payload = _pjadv_xor(payload)

            if len(payload) > MAX_UINT32:
                raise ValueError(f"GAMEDAT entry '{clean_name}' exceeds uint32 size limit")
            encoded_items.append((raw_name, payload))

        name_table_size = name_length * count
        index_table_size = GAMEDAT_INDEX_ENTRY_SIZE * count
        base_offset = GAMEDAT_HEADER_SIZE + name_table_size + index_table_size

        output.seek(0)
        output.write(b"\x00" * base_offset)

        name_table = bytearray(name_table_size)
        index_table = bytearray(index_table_size)
        for idx, (raw_name, payload) in enumerate(encoded_items):
            rel_offset = output.tell() - base_offset
            if rel_offset > MAX_UINT32:
                raise ValueError("GAMEDAT archive payload exceeds uint32 relative offset limit")
            output.write(payload)

            name_off = idx * name_length
            name_table[name_off : name_off + len(raw_name)] = raw_name
            struct.pack_into("<II", index_table, idx * GAMEDAT_INDEX_ENTRY_SIZE, rel_offset, len(payload))

        output.seek(0)
        output.write(GAMEDAT_PREFIX + bytes([GAMEDAT_VERSION_2_BYTE]) + struct.pack("<i", count))
        output.write(name_table)
        output.write(index_table)
