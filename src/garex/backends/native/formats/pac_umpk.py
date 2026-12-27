"""StudioJikkenshitsu PAC/UMPK archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/StudioJikkenshitsu/ArcUMPK.cs
- Specification: docs/formats/PAC_UMPK.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

PAC_UMPK_MAGIC = b"UMPK"
PAC_UMPK_VERSION = b"0001"
PAC_UMPK_MIN_HEADER_SIZE = 0x1A
PAC_UMPK_DIR_HEADER_SIZE = 12
PAC_UMPK_REC_FIXED_SIZE = 20  # rec_length(4) + size(4) + offset(4) + id(4) + name_length(4)
PAC_UMPK_MAX_ENTRIES = 500_000
PAC_UMPK_MAX_NAME_LENGTH = 4096
PAC_UMPK_ZERO_KEY_FALLBACK = 0x37


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("bmp", "png", "jpg", "jpeg", "tga", "dds"):
        return "image"
    if ext in ("wav", "ogg", "mp3", "flac"):
        return "audio"
    if ext in ("txt", "scr", "ks", "xml", "json"):
        return "script"
    return "unknown"


def _get_entry_key(name: str, size: int, entry_id: int) -> int:
    name_sum = sum(ord(ch) for ch in name) & 0xFFFFFFFF
    key = (size + entry_id) & 0xFFFFFFFF
    key = (key + name_sum + (key >> 8) + (key >> 16) + (key >> 24)) & 0xFF
    if key == 0:
        return PAC_UMPK_ZERO_KEY_FALLBACK
    return key


def _xor_bytes(data: bytes, key: int) -> bytes:
    table = bytes(b ^ key for b in range(256))
    return data.translate(table)


def _decode_name(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("cp932", errors="replace")


def _parse_header(reader: BinaryReader) -> tuple[int, int]:
    """Validate header and return (base_offset, entry_count)."""
    if reader.length < PAC_UMPK_MIN_HEADER_SIZE:
        raise CorruptArchiveError("PAC/UMPK archive header truncated")

    reader.seek(0)
    if reader.read_bytes(4) != PAC_UMPK_MAGIC:
        raise CorruptArchiveError("Invalid PAC/UMPK archive signature")
    if reader.read_bytes(4) != PAC_UMPK_VERSION:
        raise CorruptArchiveError("Unsupported PAC/UMPK archive version")

    reader.seek(0x18)
    arc_name_length = reader.read_u8()
    base_offset = 0x1A + arc_name_length
    if base_offset + PAC_UMPK_DIR_HEADER_SIZE > reader.length:
        raise CorruptArchiveError("PAC/UMPK directory header truncated")

    reader.seek(base_offset)
    marker = reader.read_u32()
    if marker != 0:
        raise CorruptArchiveError(f"Unexpected PAC/UMPK directory marker: {marker}")

    reader.seek(base_offset + 8)
    count = reader.read_i32()
    if count <= 0 or count > PAC_UMPK_MAX_ENTRIES:
        raise CorruptArchiveError(f"Invalid PAC/UMPK entry count: {count}")

    return base_offset, count


def _iter_index_records(
    reader: BinaryReader,
    base_offset: int,
    count: int,
) -> list[tuple[str, str, int, int, int]]:
    """Parse all index records returning (display_name, raw_name_str, abs_offset, size, key)."""
    records: list[tuple[str, str, int, int, int]] = []
    index_offset = base_offset + PAC_UMPK_DIR_HEADER_SIZE
    data_base = base_offset + 8

    for i in range(count):
        if index_offset > reader.length or reader.length - index_offset < PAC_UMPK_REC_FIXED_SIZE:
            raise CorruptArchiveError(
                f"PAC/UMPK index record {i} truncated at offset {index_offset}"
            )
        reader.seek(index_offset)
        rec_length, size, rel_offset, entry_id, name_length = struct.unpack(
            "<IIIII", reader.read_exact(PAC_UMPK_REC_FIXED_SIZE)
        )
        if name_length > PAC_UMPK_MAX_NAME_LENGTH:
            raise CorruptArchiveError(
                f"PAC/UMPK entry name length out of bounds at index {i}: {name_length}"
            )
        if rec_length < 16 + name_length:
            raise CorruptArchiveError(
                f"PAC/UMPK record length {rec_length} smaller than payload for index {i}"
            )
        if rec_length > reader.length - (index_offset + 4):
            raise CorruptArchiveError(
                f"PAC/UMPK record {i} extends beyond archive bounds"
            )
        if name_length > reader.length - (index_offset + PAC_UMPK_REC_FIXED_SIZE):
            raise CorruptArchiveError(
                f"PAC/UMPK entry name {i} extends beyond archive bounds"
            )

        raw_name_bytes = reader.read_exact(name_length) if name_length > 0 else b""
        raw_name_str = _decode_name(raw_name_bytes)
        display_name = raw_name_str.replace("\\", "/")

        abs_offset = data_base + rel_offset
        if abs_offset > reader.length or size > reader.length - abs_offset:
            raise CorruptArchiveError(
                f"PAC/UMPK entry '{display_name}' out of bounds "
                f"(offset={abs_offset}, size={size})"
            )

        key = _get_entry_key(raw_name_str, size, entry_id)
        records.append((display_name, raw_name_str, abs_offset, size, key))
        index_offset += rec_length + 4

    return records


@register_format
class PacUmpkFormat(NativeFormat):
    """StudioJikkenshitsu PAC/UMPK audio archive decoder and creator."""

    tag: ClassVar[str] = "PAC/UMPK"
    description: ClassVar[str] = "UM Utility engine audio archive"
    extensions: ClassVar[tuple[str, ...]] = ("pak", "pac")
    aliases: ClassVar[tuple[str, ...]] = ("UMPK",)
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for UMPK0001 magic, valid directory header, and bounded first entry."""
        try:
            base_offset, count = _parse_header(reader)
            index_offset = base_offset + PAC_UMPK_DIR_HEADER_SIZE
            if index_offset + PAC_UMPK_REC_FIXED_SIZE > reader.length:
                return False
            reader.seek(index_offset)
            rec_length, size, rel_offset, _entry_id, name_length = struct.unpack(
                "<IIIII", reader.read_exact(PAC_UMPK_REC_FIXED_SIZE)
            )
            if name_length > PAC_UMPK_MAX_NAME_LENGTH:
                return False
            if rec_length < 16 + name_length:
                return False
            if rec_length > reader.length - (index_offset + 4):
                return False
            if count > 1 and index_offset + rec_length + 4 + PAC_UMPK_REC_FIXED_SIZE > reader.length:
                return False
            abs_offset = base_offset + 8 + rel_offset
            return abs_offset <= reader.length and size <= reader.length - abs_offset
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all entries in the PAC/UMPK archive."""
        base_offset, count = _parse_header(reader)
        records = _iter_index_records(reader, base_offset, count)
        entries = [
            Entry(
                name=display_name,
                size=size,
                packed_size=None,
                offset=abs_offset,
                type=_detect_type(display_name),
            )
            for display_name, _raw_name, abs_offset, size, _key in records
        ]
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract and XOR-decrypt a single entry payload from the PAC/UMPK archive."""
        if entry.size == 0:
            return b""
        if entry.offset < 0 or entry.offset > reader.length or entry.size > reader.length - entry.offset:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond PAC/UMPK archive bounds"
            )

        base_offset, count = _parse_header(reader)
        records = _iter_index_records(reader, base_offset, count)
        key: int | None = None
        for display_name, _raw_name, abs_offset, size, entry_key in records:
            if abs_offset == entry.offset and size == entry.size and display_name == entry.name:
                key = entry_key
                break
        if key is None:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' not found in PAC/UMPK directory"
            )

        reader.seek(entry.offset)
        encrypted = reader.read_exact(entry.size)
        return _xor_bytes(encrypted, key)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new PAC/UMPK archive."""
        count = len(files)
        if count <= 0 or count > PAC_UMPK_MAX_ENTRIES:
            raise ValueError(
                f"PAC/UMPK entry count must be between 1 and {PAC_UMPK_MAX_ENTRIES}"
            )

        items: list[tuple[str, bytes, bytes, int]] = []
        for idx, rel_path in enumerate(files):
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            raw_name = clean_name.encode("cp932")
            if len(raw_name) > PAC_UMPK_MAX_NAME_LENGTH:
                raise ValueError(
                    f"PAC/UMPK entry name exceeds {PAC_UMPK_MAX_NAME_LENGTH} bytes: '{clean_name}'"
                )
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            items.append((clean_name, raw_name, payload, idx))

        header = bytearray(PAC_UMPK_MIN_HEADER_SIZE)
        header[0:4] = PAC_UMPK_MAGIC
        header[4:8] = PAC_UMPK_VERSION
        base_offset = len(header)
        data_base = base_offset + 8

        index_size = sum(PAC_UMPK_REC_FIXED_SIZE + len(raw_name) for _, raw_name, _, _ in items)
        data_start = base_offset + PAC_UMPK_DIR_HEADER_SIZE + index_size

        output.seek(0)
        output.write(header)
        output.write(struct.pack("<IIi", 0, 0, count))

        current_data_offset = data_start
        encrypted_payloads: list[bytes] = []
        for clean_name, raw_name, payload, entry_id in items:
            size = len(payload)
            rel_offset = current_data_offset - data_base
            rec_length = 16 + len(raw_name)
            output.write(
                struct.pack("<IIIII", rec_length, size, rel_offset, entry_id, len(raw_name))
            )
            output.write(raw_name)

            key = _get_entry_key(clean_name, size, entry_id)
            encrypted_payloads.append(_xor_bytes(payload, key) if size > 0 else b"")
            current_data_offset += size

        for chunk in encrypted_payloads:
            if chunk:
                output.write(chunk)
