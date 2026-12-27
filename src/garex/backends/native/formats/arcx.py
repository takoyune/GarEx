"""ARCX (.arc) resource archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/ArcARCX.cs
- Specification: docs/formats/ARCX.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader, DEFAULT_MAX_DECOMPRESS_SIZE
from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_ARCX_MAGIC = b"ARCX"
_HEADER_SIZE = 0x10
_NAME_SIZE = 100
_META_SIZE = 0x1C
_ENTRY_SIZE = _NAME_SIZE + _META_SIZE  # 0x80 (128 bytes)
_MAX_ENTRIES = 0x40000
_MAX_U32 = 0xFFFFFFFF
_CACHE_KEY = "arcx_entry_meta"

_IMAGE_EXTS = frozenset(("bmp", "png", "jpg", "jpeg", "tga", "gif", "webp"))
_AUDIO_EXTS = frozenset(("wav", "ogg", "mp3", "mid", "midi", "flac"))
_SCRIPT_EXTS = frozenset(("txt", "scr", "scb", "scp", "ks", "asb"))


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


def _parse_header(reader: BinaryReader) -> tuple[int, int]:
    """Read and validate the 16-byte ARCX header, returning ``(count, data_start)``."""
    file_size = reader.length
    if file_size >= 0 and file_size < _HEADER_SIZE:
        raise CorruptArchiveError(
            f"ARCX archive '{reader.name}' is too small ({file_size} bytes)"
        )

    reader.seek(0)
    magic = reader.read_exact(4)
    if magic != _ARCX_MAGIC:
        raise CorruptArchiveError(
            f"Invalid ARCX signature in '{reader.name}': expected {_ARCX_MAGIC!r}, got {magic!r}"
        )

    count = reader.read_i32_le()
    if count <= 0 or count >= _MAX_ENTRIES:
        raise CorruptArchiveError(
            f"Invalid ARCX entry count {count} in '{reader.name}'"
        )

    data_start = _HEADER_SIZE + count * _ENTRY_SIZE
    if file_size >= 0 and data_start > file_size:
        raise CorruptArchiveError(
            f"ARCX index table extends beyond file (data_start=0x{data_start:X}, "
            f"file_size=0x{file_size:X}) in '{reader.name}'"
        )

    return count, data_start


def _parse_index(
    reader: BinaryReader,
) -> tuple[list[tuple[str, int, int, int, bool]], dict[tuple[str, int], tuple[int, int, bool]]]:
    """Parse and strictly validate all ARCX directory entries.

    Returns ``(records, meta_map)`` where each record is
    ``(name, offset, stored_size, unpacked_size, is_packed)`` and ``meta_map``
    maps ``(name, offset)`` to ``(stored_size, unpacked_size, is_packed)``.
    """
    file_size = reader.length
    count, data_start = _parse_header(reader)

    reader.seek(_HEADER_SIZE)
    raw_index = reader.read_exact(count * _ENTRY_SIZE)

    records: list[tuple[str, int, int, int, bool]] = []
    meta_map: dict[tuple[str, int], tuple[int, int, bool]] = {}

    for i in range(count):
        base = i * _ENTRY_SIZE
        raw_name = raw_index[base : base + _NAME_SIZE]
        null_pos = raw_name.find(b"\x00")
        if null_pos != -1:
            raw_name = raw_name[:null_pos]
        name = raw_name.decode("cp932", errors="replace")

        meta_base = base + _NAME_SIZE
        offset, stored_size, unpacked_size = struct.unpack_from("<III", raw_index, meta_base)
        is_packed = raw_index[meta_base + 0x13] != 0

        if file_size >= 0:
            if stored_size > 0 and offset < data_start:
                raise CorruptArchiveError(
                    f"ARCX entry {i} ('{name}') offset 0x{offset:X} overlaps index table "
                    f"(data_start=0x{data_start:X}) in '{reader.name}'"
                )
            if offset > file_size or stored_size > file_size - offset:
                raise CorruptArchiveError(
                    f"ARCX entry {i} ('{name}') placement [0x{offset:X}, +0x{stored_size:X}] "
                    f"exceeds file size 0x{file_size:X} in '{reader.name}'"
                )

        records.append((name, offset, stored_size, unpacked_size, is_packed))
        meta_map[(name, offset)] = (stored_size, unpacked_size, is_packed)

    return records, meta_map


def _get_entry_meta(reader: BinaryReader, entry: Entry) -> tuple[int, int, bool]:
    """Fetch per-entry metadata from ``reader.cache``, parsing the index lazily if needed."""
    cached = reader.cache.get(_CACHE_KEY)
    if cached is None:
        _, cached = _parse_index(reader)
        reader.cache[_CACHE_KEY] = cached

    meta = cached.get((entry.name, entry.offset))
    if meta is None:
        raise CorruptArchiveError(
            f"ARCX entry '{entry.name}' at offset 0x{entry.offset:X} not found in archive index"
        )
    return meta


@register_format
class ArcxFormat(NativeFormat):
    """ARCX hierarchical resource archive decoder and creator."""

    tag: ClassVar[str] = "ARCX"
    description: ClassVar[str] = "ARCX resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("arc",)
    aliases: ClassVar[tuple[str, ...]] = ("ARC/ARCX",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Tightly probe for ARCX magic, sane count, index bounds, and first entry placement."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False

        try:
            count, data_start = _parse_header(reader)
            reader.seek(_HEADER_SIZE + _NAME_SIZE)
            first_offset, first_size = struct.unpack("<II", reader.read_exact(8))
            if reader.length >= 0:
                if first_size > 0 and first_offset < data_start:
                    return False
                if first_offset > reader.length or first_size > reader.length - first_offset:
                    return False
            return count > 0
        except (CorruptArchiveError, struct.error, OSError):
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the ARCX index table and return archive metadata and entries."""
        del path
        records, meta_map = _parse_index(reader)
        reader.cache[_CACHE_KEY] = meta_map

        entries = [
            Entry(
                name=name,
                size=unpacked_size if is_packed else stored_size,
                packed_size=stored_size if is_packed else None,
                offset=offset,
                type=_detect_type(name),
            )
            for name, offset, stored_size, unpacked_size, is_packed in records
        ]

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read and optionally LZSS-decompress an ARCX entry with strict bounds checks."""
        if entry.offset < 0:
            raise CorruptArchiveError(
                f"ARCX entry '{entry.name}' has negative offset {entry.offset}"
            )

        stored_size, unpacked_size, is_packed = _get_entry_meta(reader, entry)
        if stored_size < 0 or (
            reader.length >= 0
            and (entry.offset > reader.length or stored_size > reader.length - entry.offset)
        ):
            raise CorruptArchiveError(
                f"ARCX entry '{entry.name}' extends beyond archive size {reader.length}"
            )

        if stored_size == 0:
            return b""

        reader.seek(entry.offset)
        raw = reader.read_exact(stored_size)

        if not is_packed:
            return raw

        if unpacked_size < 0 or unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"ARCX entry '{entry.name}' unpacked size {unpacked_size} exceeds limit "
                f"({DEFAULT_MAX_DECOMPRESS_SIZE} bytes)"
            )

        return decompress_lzss(raw, uncompressed_size=unpacked_size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create an uncompressed ARCX archive."""
        count = len(files)
        if count <= 0 or count >= _MAX_ENTRIES:
            raise ValueError(
                f"ARCX archive entry count must satisfy 0 < count < {_MAX_ENTRIES}, got {count}"
            )

        curr_offset = _HEADER_SIZE + count * _ENTRY_SIZE
        records: list[tuple[bytes, int, int, bytes]] = []

        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir is not None else Path(rel_path)
            content = full_path.read_bytes()
            size = len(content)

            if base_dir is not None:
                archive_name = rel_path.replace("\\", "/").lstrip("/")
            else:
                archive_name = full_path.name

            encoded_name = archive_name.encode("cp932", errors="strict")
            if len(encoded_name) > _NAME_SIZE:
                raise ValueError(
                    f"ARCX entry name '{archive_name}' exceeds {_NAME_SIZE}-byte CP932 limit "
                    f"({len(encoded_name)} bytes)"
                )
            padded_name = encoded_name.ljust(_NAME_SIZE, b"\x00")

            if size > _MAX_U32 or curr_offset > _MAX_U32 - size:
                raise ValueError(
                    f"ARCX archive exceeds 32-bit unsigned offset limit while adding '{archive_name}'"
                )

            records.append((padded_name, curr_offset, size, content))
            curr_offset += size

        output.write(struct.pack("<4siII", _ARCX_MAGIC, count, 0, 0))
        for padded_name, offset, size, _ in records:
            output.write(padded_name)
            output.write(struct.pack("<III7xB8x", offset, size, size, 0))
        for _, _, _, content in records:
            output.write(content)
