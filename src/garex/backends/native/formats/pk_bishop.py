"""Bishop PK/BISHOP resource archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Bishop/ArcPK.cs
- Specification: docs/formats/PK_BISHOP.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

PK_BISHOP_MAGIC = b"\x8c\x8ePK"
HEADER_SIZE = 0x0C
NAME_FIELD_SIZE = 0x200
RESERVED_PRE_SIZE = 0x04
META_SIZE = 0x08
RESERVED_POST_SIZE = 0x24
ENTRY_OFFSET_REL = NAME_FIELD_SIZE + RESERVED_PRE_SIZE  # 0x204
ENTRY_SIZE = ENTRY_OFFSET_REL + META_SIZE + RESERVED_POST_SIZE  # 0x230
MAX_PK_BISHOP_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)
UINT32_MAX = 0xFFFFFFFF

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp", "bsg", "gsa"})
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


def _decode_entry_name(raw_field: bytes, idx: int) -> str:
    """Decode a fixed-size NUL-terminated CP932 entry name."""
    raw_name = raw_field.split(b"\x00", 1)[0]
    if not raw_name:
        raise CorruptArchiveError(f"PK/BISHOP entry #{idx} has an empty name")
    return raw_name.decode("cp932", errors="replace").replace("\\", "/")


def _validate_placement(
    offset: int,
    size: int,
    file_size: int,
    data_start: int,
    label: str,
) -> None:
    """Strictly validate an entry's payload offset and size against file and index bounds."""
    if offset < 0 or size < 0 or offset > file_size or size > file_size - offset:
        raise CorruptArchiveError(
            f"PK/BISHOP {label} extends beyond file "
            f"(offset={offset}, size={size}, file_size={file_size})"
        )
    if size > 0 and offset < data_start:
        raise CorruptArchiveError(
            f"PK/BISHOP {label} overlaps header/index "
            f"(offset={offset}, size={size}, data_start={data_start})"
        )


def _read_header(reader: BinaryReader) -> tuple[int, int]:
    """Read and validate the 12-byte PK/BISHOP header.

    Returns ``(count, data_start)``.
    Raises ``CorruptArchiveError`` on invalid magic, count, or truncated directory table.
    """
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"PK/BISHOP archive header truncated (size={file_size})")

    reader.seek(0)
    magic, count, _reserved = struct.unpack("<4siI", reader.read_exact(HEADER_SIZE))
    if magic != PK_BISHOP_MAGIC:
        raise CorruptArchiveError(f"Invalid PK/BISHOP magic: {magic!r}")
    if count <= 0 or count >= MAX_PK_BISHOP_ENTRIES:
        raise CorruptArchiveError(f"Invalid PK/BISHOP entry count: {count}")

    dir_size = count * ENTRY_SIZE
    if dir_size > file_size - HEADER_SIZE:
        raise CorruptArchiveError(
            f"PK/BISHOP directory table truncated "
            f"(count={count}, needed={HEADER_SIZE + dir_size}, file_size={file_size})"
        )
    return count, HEADER_SIZE + dir_size


def _read_entries(reader: BinaryReader) -> list[Entry]:
    """Parse and strictly validate the PK/BISHOP directory index table."""
    file_size = reader.length
    count, data_start = _read_header(reader)

    reader.seek(HEADER_SIZE)
    index_data = reader.read_exact(count * ENTRY_SIZE)

    entries: list[Entry] = []
    for idx in range(count):
        base = idx * ENTRY_SIZE
        name = _decode_entry_name(index_data[base : base + NAME_FIELD_SIZE], idx)
        offset, size = struct.unpack_from("<II", index_data, base + ENTRY_OFFSET_REL)

        _validate_placement(
            offset,
            size,
            file_size,
            data_start,
            f"entry '{name}' (#{idx})",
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

    return entries


@register_format
class PkBishopFormat(NativeFormat):
    """Bishop PK/BISHOP resource archive decoder and creator."""

    tag: ClassVar[str] = "PK/BISHOP"
    description: ClassVar[str] = "Bishop resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("pk",)
    aliases: ClassVar[tuple[str, ...]] = ("BISHOP/PK",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for PK/BISHOP magic, valid header bounds, and sane first entry record."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            _count, data_start = _read_header(reader)
            reader.seek(HEADER_SIZE)
            first_record = reader.read_exact(ENTRY_SIZE)
            _decode_entry_name(first_record[:NAME_FIELD_SIZE], 0)
            offset, size = struct.unpack_from("<II", first_record, ENTRY_OFFSET_REL)
            _validate_placement(offset, size, reader.length, data_start, "probe entry #0")
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the PK/BISHOP directory index and return archive metadata and entries."""
        entries = _read_entries(reader)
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
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")
        if entry.size == 0:
            return b""
        if (
            entry.offset < HEADER_SIZE + ENTRY_SIZE
            or entry.offset > reader.length
            or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond PK/BISHOP archive bounds "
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
        """Create a new uncompressed PK/BISHOP archive."""
        count = len(files)
        if count <= 0 or count >= MAX_PK_BISHOP_ENTRIES:
            raise ValueError(
                f"PK/BISHOP entry count must be between 1 and {MAX_PK_BISHOP_ENTRIES - 1}"
            )

        data_start = HEADER_SIZE + count * ENTRY_SIZE
        if data_start > UINT32_MAX:
            raise ValueError("PK/BISHOP directory table exceeds uint32 offset limit")

        encoded_items: list[tuple[bytes, bytes]] = []
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name or "\x00" in clean_name:
                raise ValueError(f"Invalid PK/BISHOP entry name: {clean_name!r}")
            try:
                raw_name = clean_name.encode("cp932")
            except UnicodeEncodeError as exc:
                raise ValueError(
                    f"PK/BISHOP entry name is not encodable as cp932: {clean_name!r}"
                ) from exc
            if len(raw_name) >= NAME_FIELD_SIZE:
                raise ValueError(
                    f"PK/BISHOP entry name exceeds {NAME_FIELD_SIZE - 1} bytes when encoded as cp932: {clean_name!r}"
                )

            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > UINT32_MAX:
                raise ValueError(
                    f"PK/BISHOP entry '{clean_name}' exceeds uint32 size limit"
                )
            encoded_items.append((raw_name, payload))

        index = bytearray()
        cursor = data_start
        zero_pre = b"\x00" * RESERVED_PRE_SIZE
        zero_post = b"\x00" * RESERVED_POST_SIZE
        for raw_name, payload in encoded_items:
            size = len(payload)
            if cursor > UINT32_MAX or size > UINT32_MAX - cursor:
                raise ValueError("PK/BISHOP archive exceeds uint32 offset limit")
            index.extend(raw_name.ljust(NAME_FIELD_SIZE, b"\x00"))
            index.extend(zero_pre)
            index.extend(struct.pack("<II", cursor, size))
            index.extend(zero_post)
            cursor += size

        output.seek(0)
        output.write(struct.pack("<4siI", PK_BISHOP_MAGIC, count, 0))
        output.write(index)
        for _raw_name, payload in encoded_items:
            output.write(payload)
