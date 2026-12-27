"""Cadath KAR (.bin) resource archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Cadath/ArcKAR.cs
- Specification: docs/formats/KAR.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

KAR_MAGIC = b"KAR\x00"
HEADER_SIZE = 0x0C
ENTRY_SIZE = 0x28
NAME_FIELD_SIZE = 0x20
MAX_KAR_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)
UINT32_MAX = 0xFFFFFFFF

_CACHE_KEY_INDEX = "kar:index"

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "flac", "opus", "m4a", "wma", "mid"})
_SCRIPT_EXTS = frozenset({"txt", "scr", "ks", "xml", "json", "csv", "ini", "lua", "ns5", "ns6"})


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


def _xor_key_for_entry(name: str, size: int) -> int:
    """Return the single-byte XOR key for a KAR entry (0 means unencrypted)."""
    ext = Path(name).suffix.lower()
    if ext == ".ns6":
        return (size // 7) & 0xFF
    if ext == ".ns5":
        return (size // 13) & 0xFF
    return 0


def _xor_bytes(data: bytes, key: int) -> bytes:
    """XOR every byte of ``data`` with single-byte ``key``."""
    key &= 0xFF
    if key == 0 or not data:
        return data
    return data.translate(bytes(i ^ key for i in range(256)))


def _decode_entry_name(raw_field: bytes, idx: int) -> str:
    """Decode a 32-byte null-terminated CP932 filename field."""
    raw_name = raw_field.split(b"\x00", 1)[0]
    if not raw_name:
        raise CorruptArchiveError(f"KAR entry #{idx} has an empty filename")
    try:
        name = raw_name.decode("cp932")
    except UnicodeDecodeError as exc:
        raise CorruptArchiveError(
            f"KAR entry #{idx} has an invalid CP932 filename"
        ) from exc
    return name.replace("\\", "/")


def _read_header(reader: BinaryReader) -> tuple[int, int]:
    """Read and validate the 12-byte KAR header, returning ``(count, index_end)``."""
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"KAR archive header truncated (size={file_size})")

    reader.seek(0)
    magic, count, _reserved = struct.unpack("<4siI", reader.read_exact(HEADER_SIZE))
    if magic != KAR_MAGIC:
        raise CorruptArchiveError(f"Invalid KAR magic: {magic!r}")
    if count <= 0 or count >= MAX_KAR_ENTRIES:
        raise CorruptArchiveError(f"Invalid KAR entry count: {count}")

    index_end = HEADER_SIZE + count * ENTRY_SIZE
    if index_end > file_size:
        raise CorruptArchiveError(
            f"KAR index table exceeds file length "
            f"(count={count}, index_end={index_end}, file_size={file_size})"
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
            f"KAR {label} extends beyond file "
            f"(offset={offset}, size={size}, file_size={file_size})"
        )
    if size > 0 and offset < index_end:
        raise CorruptArchiveError(
            f"KAR {label} overlaps header/index table "
            f"(offset={offset}, size={size}, index_end={index_end})"
        )


def _read_index(reader: BinaryReader) -> list[tuple[str, int, int]]:
    """Parse and validate the KAR directory index, caching metadata on ``reader.cache``."""
    cached = reader.cache.get(_CACHE_KEY_INDEX)
    if cached is not None:
        return cached

    file_size = reader.length
    count, index_end = _read_header(reader)

    reader.seek(HEADER_SIZE)
    table = reader.read_exact(count * ENTRY_SIZE)
    records: list[tuple[str, int, int]] = []
    for idx in range(count):
        base = idx * ENTRY_SIZE
        raw_name_field = table[base : base + NAME_FIELD_SIZE]
        size, offset = struct.unpack_from("<II", table, base + NAME_FIELD_SIZE)
        name = _decode_entry_name(raw_name_field, idx)
        _validate_entry_placement(
            offset,
            size,
            index_end,
            file_size,
            f"entry '{name}' (#{idx})",
        )
        records.append((name, size, offset))

    reader.cache[_CACHE_KEY_INDEX] = records
    return records


@register_format
class CadathKarFormat(NativeFormat):
    """Cadath KAR (.bin) archive decoder and creator."""

    tag: ClassVar[str] = "KAR"
    description: ClassVar[str] = "Cadath resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("bin",)
    aliases: ClassVar[tuple[str, ...]] = ("CADATH/KAR",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for KAR\\0 magic, sane count, full index fit, and valid first entry."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            _count, index_end = _read_header(reader)
            reader.seek(HEADER_SIZE)
            raw_entry = reader.read_exact(ENTRY_SIZE)
            name = _decode_entry_name(raw_entry[:NAME_FIELD_SIZE], 0)
            if not name:
                return False
            size, offset = struct.unpack_from("<II", raw_entry, NAME_FIELD_SIZE)
            _validate_entry_placement(offset, size, index_end, reader.length, "entry #0")
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the KAR directory table and return archive metadata and entries."""
        records = _read_index(reader)
        entries = [
            Entry(
                name=name,
                size=size,
                packed_size=None,
                offset=offset,
                type=_detect_type(name),
            )
            for name, size, offset in records
        ]
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read and XOR-decode (.ns6/.ns5) a KAR entry with strict bounds checks."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")
        if entry.size == 0:
            return b""
        if (
            entry.offset < HEADER_SIZE
            or entry.offset > reader.length
            or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond KAR archive bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )

        reader.seek(entry.offset)
        data = reader.read_exact(entry.size)
        key = _xor_key_for_entry(entry.name, entry.size)
        return _xor_bytes(data, key)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new KAR archive, applying XOR encoding to .ns6 and .ns5 entries."""
        count = len(files)
        if count <= 0 or count >= MAX_KAR_ENTRIES:
            raise ValueError(
                f"KAR entry count must be between 1 and {MAX_KAR_ENTRIES - 1}"
            )

        data_start = HEADER_SIZE + count * ENTRY_SIZE
        if data_start > UINT32_MAX:
            raise ValueError("KAR archive header/index exceeds uint32 offset limit")

        encoded_items: list[tuple[bytes, bytes]] = []
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name or "\x00" in clean_name:
                raise ValueError(f"Invalid KAR entry name: {clean_name!r}")
            try:
                raw_name = clean_name.encode("cp932")
            except UnicodeEncodeError as exc:
                raise ValueError(
                    f"KAR entry name is not encodable as cp932: {clean_name!r}"
                ) from exc
            if len(raw_name) > NAME_FIELD_SIZE:
                raise ValueError(
                    f"KAR entry name exceeds {NAME_FIELD_SIZE} bytes when encoded as cp932: {clean_name!r}"
                )

            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > UINT32_MAX:
                raise ValueError(f"KAR entry '{clean_name}' exceeds uint32 size limit")

            key = _xor_key_for_entry(clean_name, len(payload))
            stored = _xor_bytes(payload, key)
            encoded_items.append((raw_name.ljust(NAME_FIELD_SIZE, b"\x00"), stored))

        index = bytearray()
        cursor = data_start
        for name_field, stored in encoded_items:
            size = len(stored)
            if cursor > UINT32_MAX or size > UINT32_MAX - cursor:
                raise ValueError("KAR archive exceeds uint32 offset limit")
            index.extend(name_field)
            index.extend(struct.pack("<II", size, cursor))
            cursor += size

        output.seek(0)
        output.write(struct.pack("<4siI", KAR_MAGIC, count, 0))
        output.write(index)
        for _name_field, stored in encoded_items:
            output.write(stored)
