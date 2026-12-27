"""KScript engine resource archive (KPC / SCRPACK1) implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/KScript/ArcKPC.cs
- Specification: docs/formats/KPC.md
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

KPC_MAGIC = b"SCRPACK1"
HEADER_SIZE = 0x20
ENTRY_SIZE = 0x20
NAME_SIZE = 0x18
INDEX_XOR_KEY = 0x45
MAX_KPC_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)
MAX_UINT32 = 0xFFFFFFFF

_HEADER_STRUCT = struct.Struct("<8siI16s")
_ENTRY_STRUCT = struct.Struct("<24sII")

_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".bmp", ".tga", ".gif", ".webp"})
_AUDIO_EXTS = frozenset({".wav", ".ogg", ".mp3", ".flac", ".m4a", ".wma"})
_SCRIPT_EXTS = frozenset({".ks", ".ksc", ".scr", ".txt", ".lua", ".json", ".xml"})


def _detect_type(name: str) -> str:
    """Classify an entry type based on its filename extension."""
    ext = os.path.splitext(name)[1].lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return ""


def _xor_bytes(data: bytes, key: int = INDEX_XOR_KEY) -> bytes:
    """XOR every byte in ``data`` with the single-byte ``key``."""
    return bytes(b ^ key for b in data)


def _decode_cstr(raw: bytes) -> str:
    """Decode a null-terminated CP932/ASCII filename field."""
    null_pos = raw.find(b"\x00")
    if null_pos != -1:
        raw = raw[:null_pos]
    return raw.decode("cp932", errors="replace")


def _parse_index(reader: BinaryReader) -> list[Entry]:
    """Read and strictly validate the KPC header and XOR-obfuscated directory table."""
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"KPC archive header truncated (size={file_size})")

    reader.seek(0)
    magic, count, index_size, _reserved = _HEADER_STRUCT.unpack(
        reader.read_exact(HEADER_SIZE)
    )
    if magic != KPC_MAGIC:
        raise CorruptArchiveError(f"Invalid KPC signature: {magic!r}")
    if count <= 0 or count >= MAX_KPC_ENTRIES:
        raise CorruptArchiveError(f"Invalid KPC entry count: {count}")

    required_index = count * ENTRY_SIZE
    if index_size < required_index:
        raise CorruptArchiveError(
            f"KPC index_size {index_size} smaller than required {required_index} "
            f"for {count} entries"
        )

    data_offset = HEADER_SIZE + index_size
    if data_offset > file_size:
        raise CorruptArchiveError(
            f"KPC index extends past EOF (data_offset={data_offset}, file_size={file_size})"
        )

    raw_index = _xor_bytes(reader.read_exact(index_size))
    entries: list[Entry] = []

    for i in range(count):
        rec_offset = i * ENTRY_SIZE
        raw_name, entry_offset, entry_size = _ENTRY_STRUCT.unpack_from(raw_index, rec_offset)
        name = _decode_cstr(raw_name)
        if not name or not name.strip():
            raise CorruptArchiveError(f"Empty or whitespace KPC entry name at index {i}")

        if (
            entry_offset < data_offset
            or entry_offset > file_size
            or entry_size > file_size - entry_offset
        ):
            raise CorruptArchiveError(
                f"KPC entry '{name}' out of bounds "
                f"(offset={entry_offset}, size={entry_size}, "
                f"data_offset={data_offset}, file_size={file_size})"
            )

        entries.append(
            Entry(
                name=name,
                size=entry_size,
                packed_size=None,
                offset=entry_offset,
                type=_detect_type(name),
            )
        )

    return entries


def _encode_entry_name(filename: str) -> bytes:
    """Encode a flat basename as a 24-byte null-padded CP932 KPC entry name."""
    base_name = os.path.basename(filename)
    if not base_name or not base_name.strip():
        raise ValueError(f"Invalid empty KPC entry name for path: {filename!r}")
    if "\x00" in base_name:
        raise ValueError(f"KPC entry name must not contain null bytes: {filename!r}")

    encoded = base_name.encode("cp932")
    if len(encoded) > NAME_SIZE:
        raise ValueError(
            f"KPC entry name exceeds {NAME_SIZE}-byte limit ({len(encoded)} bytes): {base_name!r}"
        )
    return encoded.ljust(NAME_SIZE, b"\x00")


@register_format
class KpcFormat(NativeFormat):
    """KScript engine resource archive (KPC / SCRPACK1) decoder and creator."""

    tag: ClassVar[str] = "KPC"
    description: ClassVar[str] = "KScript engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("kpc",)
    aliases: ClassVar[tuple[str, ...]] = ("KSCRIPT/KPC",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for 'SCRPACK1' magic and a valid XOR(0x45)-obfuscated directory table."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            _parse_index(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the KPC directory table and return archive metadata and entries."""
        entries = _parse_index(reader)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract raw uncompressed entry bytes with strict bounds checks."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")
        if entry.size == 0:
            return b""
        if (
            entry.offset < 0
            or entry.offset > reader.length
            or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond KPC archive bounds "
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
        """Create a KPC (SCRPACK1) archive from the given sequence of input files."""
        count = len(files)
        if count <= 0 or count >= MAX_KPC_ENTRIES:
            raise ValueError(
                f"KPC archive entry count must be in 1..{MAX_KPC_ENTRIES - 1}, got {count}"
            )

        index_size = count * ENTRY_SIZE
        data_offset = HEADER_SIZE + index_size
        if index_size > MAX_UINT32 or data_offset > MAX_UINT32:
            raise ValueError("KPC index table exceeds 32-bit size limit")

        index_buf = bytearray(index_size)
        payloads: list[bytes] = []
        offset = data_offset

        for i, rel_path in enumerate(files):
            padded_name = _encode_entry_name(rel_path)
            full_path = (base_dir / rel_path) if base_dir is not None else Path(rel_path)
            content = full_path.read_bytes()
            size = len(content)
            if offset > MAX_UINT32 or size > MAX_UINT32 or offset + size > MAX_UINT32:
                raise ValueError(
                    f"KPC archive exceeds 32-bit offset/size limit at '{rel_path}'"
                )

            _ENTRY_STRUCT.pack_into(index_buf, i * ENTRY_SIZE, padded_name, offset, size)
            payloads.append(content)
            offset += size

        output.seek(0)
        output.write(_HEADER_STRUCT.pack(KPC_MAGIC, count, index_size, b"\x00" * 16))
        output.write(_xor_bytes(bytes(index_buf)))
        for content in payloads:
            if content:
                output.write(content)
