"""SLG system resource archive (.szs) decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Slg/ArcSZS.cs
- Specification: docs/formats/SZS.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

SZS_MAGIC = b"SZS1"
SZS_VERSION_SUFFIX = b"0__"
SZS_DEFAULT_VERSION = b"0"
HEADER_SIZE = 0x10
ENTRY_NAME_SIZE = 0x100
ENTRY_META_SIZE = 0x10
ENTRY_RECORD_SIZE = ENTRY_NAME_SIZE + ENTRY_META_SIZE  # 0x110 (272 bytes)
MAX_SZS_ENTRIES = 0x40000  # 262,144 entries (IsSaneCount upper bound)
UINT32_MAX = 0xFFFFFFFF
XOR_KEY = 0x90

_XOR_TABLE: bytes = bytes(i ^ XOR_KEY for i in range(256))
_CACHE_KEY_INDEX = "szs:index"

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "flac", "opus", "m4a", "wma", "mid"})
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
    """Decode a fixed 256-byte null-terminated CP932 entry name and normalize ';' -> '/'."""
    nul_pos = raw_name.find(b"\x00")
    trimmed = raw_name[:nul_pos] if nul_pos != -1 else raw_name
    try:
        decoded = trimmed.decode("cp932")
    except UnicodeDecodeError as exc:
        raise CorruptArchiveError(
            f"SZS entry #{index} has invalid CP932 filename bytes"
        ) from exc
    if not decoded.strip():
        raise CorruptArchiveError(f"SZS entry #{index} has an empty or blank filename")
    return decoded.replace(";", "/")


def _read_header(reader: BinaryReader) -> tuple[int, int]:
    """Read and validate the 16-byte SZS header, returning (count, index_end)."""
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"SZS archive header truncated (size={file_size})")

    reader.seek(0)
    magic, version_byte, suffix, _reserved, count = struct.unpack(
        "<4sB3sIi", reader.read_exact(HEADER_SIZE)
    )
    if magic != SZS_MAGIC:
        raise CorruptArchiveError(f"Invalid SZS magic: {magic!r}")
    if not (ord("0") <= version_byte <= ord("9")):
        raise CorruptArchiveError(f"Invalid SZS version byte: {version_byte:#x}")
    if suffix != SZS_VERSION_SUFFIX:
        raise CorruptArchiveError(f"Invalid SZS version marker: {suffix!r}")
    if count <= 0 or count >= MAX_SZS_ENTRIES:
        raise CorruptArchiveError(f"Invalid SZS entry count: {count}")

    index_end = HEADER_SIZE + count * ENTRY_RECORD_SIZE
    if index_end > file_size:
        raise CorruptArchiveError(
            f"SZS index exceeds file length (count={count}, index_end={index_end}, file_size={file_size})"
        )
    return count, index_end


def _validate_entry_placement(
    offset: int,
    size: int,
    index_end: int,
    file_size: int,
    label: str,
) -> None:
    """Validate entry offset and size against file and index table boundaries."""
    if offset < 0 or size < 0 or offset > file_size or size > file_size - offset:
        raise CorruptArchiveError(
            f"SZS {label} extends beyond file "
            f"(offset={offset}, size={size}, file_size={file_size})"
        )
    if size > 0 and offset < index_end:
        raise CorruptArchiveError(
            f"SZS {label} overlaps header/index table "
            f"(offset={offset}, size={size}, index_end={index_end})"
        )


def _read_index(reader: BinaryReader) -> list[tuple[str, int, int]]:
    """Parse and validate the SZS directory table, caching records on ``reader.cache``."""
    cached = reader.cache.get(_CACHE_KEY_INDEX)
    if cached is not None:
        return cached

    file_size = reader.length
    count, index_end = _read_header(reader)

    reader.seek(HEADER_SIZE)
    records: list[tuple[str, int, int]] = []
    for idx in range(count):
        raw_name = reader.read_exact(ENTRY_NAME_SIZE)
        name = _decode_entry_name(raw_name, idx)
        offset, size, _reserved = struct.unpack("<qII", reader.read_exact(ENTRY_META_SIZE))
        _validate_entry_placement(
            offset,
            size,
            index_end,
            file_size,
            f"entry '{name}' (#{idx})",
        )
        records.append((name, offset, size))

    reader.cache[_CACHE_KEY_INDEX] = records
    return records


@register_format
class SlgSzsFormat(NativeFormat):
    """SLG system resource archive (.szs) decoder and creator."""

    tag: ClassVar[str] = "SZS"
    description: ClassVar[str] = "SLG system resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("szs",)
    aliases: ClassVar[tuple[str, ...]] = ("SZS1", "SLG/SZS")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for SZS1 header, sane count, full index bounds, and valid first entry."""
        if reader.length < HEADER_SIZE + ENTRY_RECORD_SIZE:
            return False
        try:
            _count, index_end = _read_header(reader)
            reader.seek(HEADER_SIZE)
            raw_name = reader.read_exact(ENTRY_NAME_SIZE)
            name = _decode_entry_name(raw_name, 0)
            offset, size, _reserved = struct.unpack("<qII", reader.read_exact(ENTRY_META_SIZE))
            _validate_entry_placement(offset, size, index_end, reader.length, f"entry '{name}' (#0)")
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the SZS directory table and return archive metadata and entries."""
        records = _read_index(reader)
        entries = [
            Entry(
                name=name,
                size=size,
                packed_size=None,
                offset=offset,
                type=_detect_type(name),
            )
            for name, offset, size in records
        ]
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read and XOR-0x90 decode an SZS entry with strict bounds checks."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")
        if entry.size == 0:
            return b""
        if (
            entry.offset < HEADER_SIZE + ENTRY_RECORD_SIZE
            or entry.offset > reader.length
            or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond SZS archive bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )

        reader.seek(entry.offset)
        return reader.read_exact(entry.size).translate(_XOR_TABLE)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new SZS archive with XOR-0x90 encoded payloads."""
        count = len(files)
        if count <= 0 or count >= MAX_SZS_ENTRIES:
            raise ValueError(f"SZS entry count must be between 1 and {MAX_SZS_ENTRIES - 1}")

        encoded_items: list[tuple[bytes, bytes]] = []
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name.strip() or "\x00" in clean_name:
                raise ValueError(f"Invalid SZS entry name: {clean_name!r}")
            stored_name = clean_name.replace("/", ";")
            try:
                raw_name = stored_name.encode("cp932")
            except UnicodeEncodeError as exc:
                raise ValueError(
                    f"SZS entry name is not encodable as cp932: {clean_name!r}"
                ) from exc
            if len(raw_name) > ENTRY_NAME_SIZE:
                raise ValueError(
                    f"SZS entry name exceeds {ENTRY_NAME_SIZE} bytes when encoded as cp932: {clean_name!r}"
                )

            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > UINT32_MAX:
                raise ValueError(f"SZS entry '{clean_name}' exceeds uint32 size limit")
            encoded_items.append((raw_name, payload))

        data_start = HEADER_SIZE + count * ENTRY_RECORD_SIZE
        index = bytearray()
        cursor = data_start
        for raw_name, payload in encoded_items:
            size = len(payload)
            index.extend(raw_name.ljust(ENTRY_NAME_SIZE, b"\x00"))
            index.extend(struct.pack("<qII", cursor, size, 0))
            cursor += size

        output.seek(0)
        output.write(SZS_MAGIC + SZS_DEFAULT_VERSION + SZS_VERSION_SUFFIX + struct.pack("<Ii", 0, count))
        output.write(index)
        for _raw_name, payload in encoded_items:
            output.write(payload.translate(_XOR_TABLE))
