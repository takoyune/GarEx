"""YOX ADV+++ engine DAT/YOX (.dat) archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Yox/ArcYOX.cs
- Specification: docs/formats/DAT_YOX.md
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import (
    DEFAULT_MAX_DECOMPRESS_SIZE,
    BinaryReader,
    safe_zlib_decompress,
)
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

YOX_MAGIC = b"YOX\x00"
HEADER_SIZE = 0x10
YOX_CHUNK_HEADER_SIZE = 0x10
YOX_FLAG_PACKED = 2
INDEX_RECORD_SIZES = (8, 0x10)
MAX_YOX_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)
UINT32_MAX = 0xFFFFFFFF

_CACHE_KEY = "dat_yox_packed"


def _detect_signature(head: bytes) -> tuple[str, str]:
    """Map leading payload bytes to (extension, entry_type), matching GARbro AutoEntry."""
    if head.startswith(b"\x89PNG"):
        return ".png", "image"
    if head.startswith(b"BM"):
        return ".bmp", "image"
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg", "image"
    if head.startswith(b"GIF8"):
        return ".gif", "image"
    if head.startswith(b"DDS "):
        return ".dds", "image"
    if head.startswith(b"OggS"):
        return ".ogg", "audio"
    if head.startswith(b"RIFF"):
        if len(head) >= 12 and head[8:12] == b"WAVE":
            return ".wav", "audio"
        return ".wav", "audio"
    if head.startswith(b"fLaC"):
        return ".flac", "audio"
    if head.startswith((b"ID3", b"\xff\xfb", b"\xff\xf3")):
        return ".mp3", "audio"
    return "", "unknown"


def _read_header(reader: BinaryReader) -> tuple[int, int]:
    """Read and validate the 16-byte DAT/YOX header.

    Returns ``(index_offset, count)``.
    """
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"DAT/YOX archive header truncated (size={file_size})")

    reader.seek(0)
    magic, _reserved, index_offset, count = struct.unpack(
        "<4sIIi", reader.read_exact(HEADER_SIZE)
    )
    if magic != YOX_MAGIC:
        raise CorruptArchiveError(f"Invalid DAT/YOX magic: {magic!r}")
    if count <= 0 or count >= MAX_YOX_ENTRIES:
        raise CorruptArchiveError(f"Invalid DAT/YOX entry count: {count}")
    if index_offset < HEADER_SIZE or index_offset >= file_size:
        raise CorruptArchiveError(
            f"DAT/YOX index offset {index_offset} out of bounds "
            f"(header={HEADER_SIZE}, file_size={file_size})"
        )
    return index_offset, count


def _try_read_index(
    reader: BinaryReader,
    index_offset: int,
    count: int,
    record_size: int,
) -> list[tuple[int, int]] | None:
    """Attempt to read ``count`` index records of ``record_size`` bytes (8 or 16).

    Returns a list of ``(offset, size)`` tuples if all records pass bounds checks,
    or ``None`` if this record stride does not produce a valid index.
    """
    file_size = reader.length
    index_size = count * record_size
    if index_size > file_size - index_offset:
        return None
    index_end = index_offset + index_size

    reader.seek(index_offset)
    raw_index = reader.read_exact(index_size)

    records: list[tuple[int, int]] = []
    pos = 0
    for _ in range(count):
        offset, size = struct.unpack_from("<II", raw_index, pos)
        pos += record_size
        if size == 0:
            return None
        if offset < HEADER_SIZE or offset > file_size or size > file_size - offset:
            return None
        if offset < index_end and offset + size > index_offset:
            return None
        records.append((offset, size))
    return records


def _read_index(reader: BinaryReader) -> list[tuple[int, int]]:
    """Parse the DAT/YOX index table, trying 8-byte records then 16-byte records."""
    index_offset, count = _read_header(reader)
    for record_size in INDEX_RECORD_SIZES:
        records = _try_read_index(reader, index_offset, count, record_size)
        if records is not None:
            return records
    raise CorruptArchiveError(
        f"DAT/YOX index table at 0x{index_offset:X} (count={count}) is invalid or out of bounds"
    )


def _decompress_yox_payload(
    reader: BinaryReader,
    data_offset: int,
    packed_size: int,
    unpacked_size: int,
    label: str,
) -> bytes:
    """Safely read and decompress a zlib-packed YOX sub-chunk payload."""
    file_size = reader.length
    if packed_size <= 0:
        raise CorruptArchiveError(
            f"DAT/YOX entry '{label}' has empty compressed payload"
        )
    if data_offset < HEADER_SIZE or data_offset > file_size or packed_size > file_size - data_offset:
        raise CorruptArchiveError(
            f"DAT/YOX entry '{label}' extends beyond archive bounds "
            f"(offset={data_offset}, packed_size={packed_size}, file_size={file_size})"
        )
    if unpacked_size < 0 or unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
        raise CorruptArchiveError(
            f"DAT/YOX entry '{label}' declares invalid unpacked size {unpacked_size}"
        )

    reader.seek(data_offset)
    compressed = reader.read_exact(packed_size)
    max_out = unpacked_size if unpacked_size > 0 else DEFAULT_MAX_DECOMPRESS_SIZE
    data = safe_zlib_decompress(compressed, max_size=max_out)
    if unpacked_size == 0 and data:
        raise CorruptArchiveError(
            f"DAT/YOX entry '{label}' declares unpacked size 0 but decompressed to {len(data)} bytes"
        )
    return data


def _read_entries(reader: BinaryReader) -> list[Entry]:
    """Parse DAT/YOX index entries, unwrap packed headers, and detect file types."""
    records = _read_index(reader)
    packed_cache: dict[str, tuple[int, int, int]] = {}
    entries: list[Entry] = []

    for idx, (offset, size) in enumerate(records):
        base_name = f"{idx:05d}"
        reader.seek(offset)
        head = reader.read_exact(min(size, 12))

        if head.startswith(YOX_MAGIC):
            if size < 8:
                raise CorruptArchiveError(
                    f"DAT/YOX entry '{base_name}' has truncated YOX sub-header (size={size})"
                )
            reader.seek(offset + 4)
            flags = reader.read_u32_le()
            if flags & YOX_FLAG_PACKED:
                if size < YOX_CHUNK_HEADER_SIZE:
                    raise CorruptArchiveError(
                        f"DAT/YOX packed entry '{base_name}' header truncated (size={size})"
                    )
                unpacked_size = reader.read_u32_le()
                data_offset = offset + YOX_CHUNK_HEADER_SIZE
                packed_size = size - YOX_CHUNK_HEADER_SIZE
                decompressed = _decompress_yox_payload(
                    reader,
                    data_offset,
                    packed_size,
                    unpacked_size,
                    base_name,
                )
                ext, entry_type = _detect_signature(decompressed[:12])
                name = f"{base_name}{ext}" if ext else base_name
                packed_cache[name] = (data_offset, packed_size, unpacked_size)
                entries.append(
                    Entry(
                        name=name,
                        size=unpacked_size,
                        packed_size=packed_size,
                        offset=data_offset,
                        type=entry_type,
                    )
                )
                continue

            entries.append(
                Entry(
                    name=base_name,
                    size=size,
                    packed_size=None,
                    offset=offset,
                    type="unknown",
                )
            )
            continue

        ext, entry_type = _detect_signature(head)
        name = f"{base_name}{ext}" if ext else base_name
        entries.append(
            Entry(
                name=name,
                size=size,
                packed_size=None,
                offset=offset,
                type=entry_type,
            )
        )

    reader.cache[_CACHE_KEY] = packed_cache
    return entries


@register_format
class YoxDatFormat(NativeFormat):
    """YOX ADV+++ engine DAT/YOX resource archive decoder and creator."""

    tag: ClassVar[str] = "DAT/YOX"
    description: ClassVar[str] = "YOX ADV+++ engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("dat",)
    aliases: ClassVar[tuple[str, ...]] = ("YOX",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for YOX\\0 magic, sane count, and a valid 8-byte or 16-byte index."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            _read_index(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the DAT/YOX archive directory and return metadata and entries."""
        entries = _read_entries(reader)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract raw or zlib-decompressed entry bytes with strict bounds checks."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")

        packed_cache = reader.cache.get(_CACHE_KEY)
        cached = packed_cache.get(entry.name) if isinstance(packed_cache, dict) else None
        if entry.packed_size is not None or cached is not None:
            if cached is not None:
                data_offset, packed_size, unpacked_size = cached
                if entry.offset == data_offset and entry.packed_size == packed_size:
                    return _decompress_yox_payload(
                        reader, data_offset, packed_size, unpacked_size, entry.name
                    )
            if entry.packed_size is None:
                raise CorruptArchiveError(
                    f"Missing packed size for compressed DAT/YOX entry '{entry.name}'"
                )
            return _decompress_yox_payload(
                reader, entry.offset, entry.packed_size, entry.size, entry.name
            )

        if entry.size == 0:
            return b""
        if (
            entry.offset < 0
            or entry.offset > reader.length
            or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond DAT/YOX archive bounds "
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
        """Create a new DAT/YOX archive with 8-byte index records and zlib-packed chunks."""
        count = len(files)
        if count <= 0 or count >= MAX_YOX_ENTRIES:
            raise ValueError(
                f"DAT/YOX entry count must be between 1 and {MAX_YOX_ENTRIES - 1}"
            )

        chunks: list[bytes] = []
        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > UINT32_MAX:
                raise ValueError(
                    f"DAT/YOX entry '{rel_path}' exceeds uint32 size limit"
                )
            compressed = zlib.compress(payload)
            chunk = struct.pack(
                "<4sIII", YOX_MAGIC, YOX_FLAG_PACKED, len(payload), 0
            ) + compressed
            if len(chunk) > UINT32_MAX:
                raise ValueError(
                    f"DAT/YOX compressed entry '{rel_path}' exceeds uint32 size limit"
                )
            chunks.append(chunk)

        index_offset = HEADER_SIZE
        data_start = index_offset + count * 8
        if data_start > UINT32_MAX:
            raise ValueError("DAT/YOX index table exceeds uint32 offset limit")

        index = bytearray()
        cursor = data_start
        for chunk in chunks:
            size = len(chunk)
            if cursor > UINT32_MAX or size > UINT32_MAX - cursor:
                raise ValueError("DAT/YOX archive exceeds uint32 offset limit")
            index += struct.pack("<II", cursor, size)
            cursor += size

        header = struct.pack("<4sIIi", YOX_MAGIC, 0, index_offset, count)
        output.seek(0)
        output.write(header)
        output.write(index)
        for chunk in chunks:
            output.write(chunk)
