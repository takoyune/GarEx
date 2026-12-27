"""PAK/FilePack (Palette) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Palette/ArcPAK.cs
- Specification: docs/formats/PAK_FILEPACK.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_MAGIC = b"FilePack"
_HEADER_SIZE = 0x0C
_NAME_SIZE = 0x20
_ENTRY_SIZE = 0x28
_MAX_ENTRIES = 0x40000  # 262,144 entries (sane count upper bound)
_MAX_UINT32 = 0xFFFFFFFF


def _xor_ff(data: bytes) -> bytes:
    """XOR every byte in data with 0xFF."""
    return bytes(b ^ 0xFF for b in data)


def _decode_name(raw_xored: bytes) -> str:
    """Decode a 32-byte XOR-0xFF null-terminated CP932 entry name."""
    plain = _xor_ff(raw_xored)
    trimmed = plain.split(b"\x00", 1)[0]
    if not trimmed:
        return ""
    try:
        return trimmed.decode("cp932")
    except UnicodeDecodeError:
        return trimmed.decode("utf-8", errors="replace")


def _encode_name(name: str) -> bytes:
    """Encode an entry filename as a 32-byte XOR-0xFF padded CP932 field."""
    if not name:
        raise ValueError("PAK/FilePack entry name must not be empty")
    try:
        encoded = name.encode("cp932")
    except UnicodeEncodeError as exc:
        raise ValueError(f"PAK/FilePack entry name {name!r} cannot be encoded as CP932") from exc
    if len(encoded) > _NAME_SIZE:
        raise ValueError(
            f"PAK/FilePack entry name {name!r} exceeds maximum length of {_NAME_SIZE} bytes in CP932"
        )
    return _xor_ff(encoded.ljust(_NAME_SIZE, b"\x00"))


def _get_entry_type(name: str) -> str:
    """Infer entry resource category from filename extension."""
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("pga", "png", "bmp", "jpg", "jpeg", "tga", "chr"):
        return "image"
    if ext in ("ogg", "wav", "mp3", "flac"):
        return "audio"
    if ext in ("txt", "scr", "bin", "xml", "ini", "dat"):
        return "script"
    return "unknown"


@register_format
class PakFilePackFormat(NativeFormat):
    """Palette FilePack resource archive decoder and creator."""

    tag: ClassVar[str] = "PAK/FilePack"
    description: ClassVar[str] = "Palette resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("pak",)
    aliases: ClassVar[tuple[str, ...]] = ("PALETTE/PAK", "FILEPACK")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Strictly probe for a valid PAK/FilePack header and directory table."""
        file_size = reader.length
        if file_size < _HEADER_SIZE:
            return False
        try:
            reader.seek(0)
            if reader.read_bytes(8) != _MAGIC:
                return False
            count = reader.read_i32()
            if count <= 0 or count >= _MAX_ENTRIES:
                return False
            index_end = _HEADER_SIZE + count * _ENTRY_SIZE
            if index_end > file_size:
                return False

            raw_index = reader.read_bytes(count * _ENTRY_SIZE)
            for i in range(count):
                base = i * _ENTRY_SIZE
                name = _decode_name(raw_index[base : base + _NAME_SIZE])
                if not name:
                    return False
                size, offset = struct.unpack_from("<II", raw_index, base + _NAME_SIZE)
                if offset < index_end or offset > file_size or size > file_size - offset:
                    return False
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse and validate the PAK/FilePack directory index."""
        file_size = reader.length
        if file_size < _HEADER_SIZE:
            raise CorruptArchiveError(
                f"File too small for PAK/FilePack header in '{path.name}' (size={file_size})"
            )

        reader.seek(0)
        magic = reader.read_bytes(8)
        if magic != _MAGIC:
            raise CorruptArchiveError(
                f"Invalid PAK/FilePack magic {magic!r} in '{path.name}' (expected {_MAGIC!r})"
            )

        count = reader.read_i32()
        if count <= 0 or count >= _MAX_ENTRIES:
            raise CorruptArchiveError(f"Invalid entry count {count} in PAK/FilePack '{path.name}'")

        index_size = count * _ENTRY_SIZE
        index_end = _HEADER_SIZE + index_size
        if index_end > file_size:
            raise CorruptArchiveError(
                f"Truncated PAK/FilePack index ({index_end} > {file_size}) in '{path.name}'"
            )

        raw_index = reader.read_bytes(index_size)
        entries: list[Entry] = []
        for i in range(count):
            base = i * _ENTRY_SIZE
            name = _decode_name(raw_index[base : base + _NAME_SIZE])
            if not name:
                raise CorruptArchiveError(
                    f"Empty entry name at index {i} in PAK/FilePack '{path.name}'"
                )
            size, offset = struct.unpack_from("<II", raw_index, base + _NAME_SIZE)
            if offset < index_end or offset > file_size or size > file_size - offset:
                raise CorruptArchiveError(
                    f"Entry {i} ('{name}') out of bounds (offset=0x{offset:X}, size={size}, "
                    f"index_end=0x{index_end:X}, file_size={file_size}) in PAK/FilePack '{path.name}'"
                )
            entries.append(
                Entry(
                    name=name,
                    size=size,
                    packed_size=None,
                    offset=offset,
                    type=_get_entry_type(name),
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
        """Read raw entry bytes verbatim with strict bounds checks."""
        if entry.size < 0:
            raise CorruptArchiveError(
                f"Negative size {entry.size} for entry '{entry.name}' in PAK/FilePack '{reader.name}'"
            )
        if entry.offset < 0 or entry.offset > reader.length or entry.size > reader.length - entry.offset:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' out of bounds (offset=0x{entry.offset:X}, size={entry.size}, "
                f"file_size={reader.length}) in PAK/FilePack '{reader.name}'"
            )
        if entry.size == 0:
            return b""

        reader.seek(entry.offset)
        return reader.read_bytes(entry.size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a flat PAK/FilePack archive from the given file list."""
        count = len(files)
        if count <= 0 or count >= _MAX_ENTRIES:
            raise ValueError(
                f"PAK/FilePack entry count must be in 1..{_MAX_ENTRIES - 1}, got {count}"
            )

        index_end = _HEADER_SIZE + count * _ENTRY_SIZE
        if index_end > _MAX_UINT32:
            raise ValueError("PAK/FilePack index table exceeds 32-bit offset limit")

        index_buf = bytearray()
        payloads: list[bytes] = []
        cur_offset = index_end

        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            entry_name = Path(rel_path).name
            name_field = _encode_name(entry_name)
            content = full_path.read_bytes()
            size = len(content)

            if cur_offset > _MAX_UINT32 or size > _MAX_UINT32 - cur_offset:
                raise ValueError(
                    f"PAK/FilePack archive exceeds 32-bit offset limit at entry {entry_name!r}"
                )

            index_buf += name_field
            index_buf += struct.pack("<II", size, cur_offset)
            payloads.append(content)
            cur_offset += size

        output.write(struct.pack("<8si", _MAGIC, count))
        output.write(index_buf)
        for content in payloads:
            if content:
                output.write(content)
