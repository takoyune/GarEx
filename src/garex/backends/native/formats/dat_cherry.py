"""Cherry Soft DAT/CHERRY (MYK0) archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Cherry/ArcMyk.cs
- Specification: docs/formats/DAT_CHERRY.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

MYK0_MAGIC = b"MYK0"
CHE0_MAGIC = b"CHE0"
VALID_MAGICS = (MYK0_MAGIC, CHE0_MAGIC)
HEADER_SIG_4 = 0x1A30
HEADER_SIZE = 0x10
ENTRY_RECORD_SIZE = 0x10
ENTRY_NAME_SIZE = 0x0C
MAX_MYK_ENTRIES = 0x10000  # uint16 upper bound (1..65,535)
UINT32_MAX = 0xFFFFFFFF

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "flac", "opus", "m4a", "wma"})
_SCRIPT_EXTS = frozenset({"txt", "scr", "ks", "xml", "json", "csv", "ini", "lua"})


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


def _decode_entry_name(raw_name: bytes, index: int) -> str:
    """Decode a fixed 12-byte null-padded/null-terminated cp932 entry name."""
    nul = raw_name.find(b"\x00")
    trimmed = raw_name if nul == -1 else raw_name[:nul]
    if not trimmed:
        raise CorruptArchiveError(f"DAT/CHERRY entry #{index} has an empty name")
    return trimmed.decode("cp932", errors="replace").replace("\\", "/")


def _read_header(reader: BinaryReader) -> tuple[int, int]:
    """Read and validate the DAT/CHERRY header.

    Returns ``(count, index_offset)``.
    Raises ``CorruptArchiveError`` on any invalid magic, signature, count, or bounds.
    """
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"DAT/CHERRY archive header truncated (size={file_size})")

    reader.seek(0)
    magic, sig4, _unk6, count, index_offset, _unk_e = struct.unpack(
        "<4sHHHIH", reader.read_exact(HEADER_SIZE)
    )
    if magic not in VALID_MAGICS:
        raise CorruptArchiveError(f"Invalid DAT/CHERRY magic: {magic!r}")
    if sig4 != HEADER_SIG_4:
        raise CorruptArchiveError(f"Invalid DAT/CHERRY header signature at 0x04: 0x{sig4:04X}")
    if count <= 0 or count >= MAX_MYK_ENTRIES:
        raise CorruptArchiveError(f"Invalid DAT/CHERRY entry count: {count}")
    if index_offset < HEADER_SIZE or index_offset >= file_size:
        raise CorruptArchiveError(
            f"DAT/CHERRY index offset out of bounds "
            f"(index_offset={index_offset}, file_size={file_size})"
        )

    index_size = count * ENTRY_RECORD_SIZE
    if index_size > file_size - index_offset:
        raise CorruptArchiveError(
            f"DAT/CHERRY index table extends beyond file "
            f"(index_offset={index_offset}, index_size={index_size}, file_size={file_size})"
        )

    return count, index_offset


def _read_entries(reader: BinaryReader) -> list[Entry]:
    """Parse and strictly validate the DAT/CHERRY index table."""
    file_size = reader.length
    count, index_offset = _read_header(reader)

    reader.seek(index_offset)
    raw_index = reader.read_exact(count * ENTRY_RECORD_SIZE)

    entries: list[Entry] = []
    base_offset = HEADER_SIZE
    for idx, (raw_name, size) in enumerate(struct.iter_unpack("<12sI", raw_index)):
        name = _decode_entry_name(raw_name, idx)
        if base_offset > file_size or size > file_size - base_offset:
            raise CorruptArchiveError(
                f"DAT/CHERRY entry #{idx} ('{name}') extends beyond file "
                f"(offset={base_offset}, size={size}, file_size={file_size})"
            )
        if size > 0 and size > index_offset - base_offset:
            raise CorruptArchiveError(
                f"DAT/CHERRY entry #{idx} ('{name}') overlaps index table "
                f"(offset={base_offset}, size={size}, index_offset={index_offset})"
            )
        entries.append(
            Entry(
                name=name,
                size=size,
                packed_size=None,
                offset=base_offset,
                type=_detect_type(name),
            )
        )
        base_offset += size

    return entries


@register_format
class CherryDatFormat(NativeFormat):
    """Cherry Soft DAT/CHERRY (MYK0) resource archive decoder and creator."""

    tag: ClassVar[str] = "DAT/CHERRY"
    description: ClassVar[str] = "Cherry Soft resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("dat",)
    aliases: ClassVar[tuple[str, ...]] = ("MYK0", "CHERRY/MYK")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for MYK0/CHE0 magic, 0x1A30 signature, sane count, index bounds, and first entry."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            _count, index_offset = _read_header(reader)
            reader.seek(index_offset)
            raw_name, first_size = struct.unpack("<12sI", reader.read_exact(ENTRY_RECORD_SIZE))
            _decode_entry_name(raw_name, 0)
            if first_size > reader.length - HEADER_SIZE:
                return False
            return first_size == 0 or first_size <= index_offset - HEADER_SIZE
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the DAT/CHERRY archive directory and return metadata and entries."""
        entries = _read_entries(reader)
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
                f"Entry '{entry.name}' extends beyond DAT/CHERRY archive bounds "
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
        """Create a new uncompressed DAT/CHERRY (MYK0) archive."""
        count = len(files)
        if count <= 0 or count >= MAX_MYK_ENTRIES:
            raise ValueError(
                f"DAT/CHERRY entry count must be between 1 and {MAX_MYK_ENTRIES - 1}"
            )

        encoded_items: list[tuple[bytes, bytes]] = []
        total_payload_size = 0
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name or "\x00" in clean_name:
                raise ValueError(f"Invalid DAT/CHERRY entry name: {clean_name!r}")
            try:
                raw_name = clean_name.encode("cp932")
            except UnicodeEncodeError as exc:
                raise ValueError(
                    f"DAT/CHERRY entry name is not encodable as cp932: {clean_name!r}"
                ) from exc
            if len(raw_name) > ENTRY_NAME_SIZE:
                raise ValueError(
                    f"DAT/CHERRY entry name exceeds {ENTRY_NAME_SIZE} bytes in cp932: {clean_name!r}"
                )

            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            payload_size = len(payload)
            if payload_size > UINT32_MAX:
                raise ValueError(
                    f"DAT/CHERRY entry '{clean_name}' exceeds uint32 size limit"
                )
            if HEADER_SIZE + total_payload_size + payload_size > UINT32_MAX:
                raise ValueError("DAT/CHERRY archive exceeds uint32 offset limit")

            total_payload_size += payload_size
            encoded_items.append((raw_name.ljust(ENTRY_NAME_SIZE, b"\x00"), payload))

        index_offset = HEADER_SIZE + total_payload_size
        index = bytearray()
        for padded_name, payload in encoded_items:
            index += struct.pack("<12sI", padded_name, len(payload))

        output.seek(0)
        output.write(struct.pack("<4sHHHIH", MYK0_MAGIC, HEADER_SIG_4, 0, count, index_offset, 0))
        for _padded_name, payload in encoded_items:
            output.write(payload)
        output.write(index)
