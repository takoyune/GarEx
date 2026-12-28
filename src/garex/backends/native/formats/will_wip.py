"""Will Co. multi-frame image format (WIP/MULTI, .wip) implementation.

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Will/ArcWIP.cs
- Specification: docs/formats/WIP_MULTI.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_SIGNATURE = b"WIPF"
_GLOBAL_HEADER_SIZE = 8
_WIPF_HEADER_SIZE = 0x20
_ENTRY_RECORD_SIZE = 0x18
_ENTRY_SIZE_OFFSET = 0x14
_PALETTE_SIZE = 0x400
_MAX_COUNT = 0x40000
_CACHE_KEY_HEADERS = "will_wip.headers"


def _parse_archive(reader: BinaryReader, base_name: str) -> tuple[list[Entry], dict[str, bytes]]:
    """Validate WIPF header and parse all frame descriptors from a WIP/MULTI file."""
    file_size = reader.length
    if file_size < _WIPF_HEADER_SIZE:
        raise CorruptArchiveError(f"WIP/MULTI file too small: {file_size} bytes")

    reader.seek(0)
    wipf_header = reader.read_exact(_WIPF_HEADER_SIZE)
    if wipf_header[:4] != _SIGNATURE:
        raise CorruptArchiveError(
            f"Invalid WIP/MULTI signature: expected {_SIGNATURE!r}, got {wipf_header[:4]!r}"
        )

    (count, bpp) = struct.unpack_from("<hh", wipf_header, 4)
    if count <= 0 or count > _MAX_COUNT:
        raise CorruptArchiveError(f"Invalid WIP/MULTI frame count: {count}")

    index_size = _ENTRY_RECORD_SIZE * count
    data_start = _GLOBAL_HEADER_SIZE + index_size
    if data_start > file_size:
        raise CorruptArchiveError(
            f"WIP/MULTI frame table exceeds file size: "
            f"count={count}, data_start={data_start}, file_size={file_size}"
        )

    reader.seek(_GLOBAL_HEADER_SIZE)
    index_data = reader.read_exact(index_size)

    prefix_base = bytearray(wipf_header[:_GLOBAL_HEADER_SIZE])
    struct.pack_into("<h", prefix_base, 4, 1)
    prefix_head = bytes(prefix_base)

    palette_size = _PALETTE_SIZE if bpp == 8 else 0
    entry_offset = data_start
    entries: list[Entry] = []
    headers: dict[str, bytes] = {}

    for i in range(count):
        rec_start = i * _ENTRY_RECORD_SIZE
        record = index_data[rec_start : rec_start + _ENTRY_RECORD_SIZE]
        (raw_size,) = struct.unpack_from("<I", record, _ENTRY_SIZE_OFFSET)

        if entry_offset < data_start or entry_offset + raw_size > file_size:
            raise CorruptArchiveError(
                f"WIP/MULTI frame {i} out of bounds: "
                f"offset={entry_offset}, raw_size={raw_size}, file_size={file_size}"
            )

        payload_size = raw_size + palette_size
        if entry_offset + payload_size > file_size:
            raise CorruptArchiveError(
                f"WIP/MULTI frame {i} palette/payload out of bounds: "
                f"offset={entry_offset}, payload_size={payload_size}, file_size={file_size}"
            )

        name = f"{base_name}#{i:04d}.wip"
        entry_header = prefix_head + record
        headers[name] = entry_header
        entries.append(
            Entry(
                name=name,
                size=payload_size + _WIPF_HEADER_SIZE,
                packed_size=payload_size,
                offset=entry_offset,
                type="image",
            )
        )
        entry_offset += payload_size

    return entries, headers


def _extract_frame_index(name: str) -> int | None:
    """Extract numeric frame index from '{base}#{index:04d}.wip'."""
    stem = Path(name).stem
    _, sep, idx_str = stem.rpartition("#")
    if not sep or not idx_str.isdigit():
        return None
    return int(idx_str)


@register_format
class WillWipFormat(NativeFormat):
    """Will Co. multi-frame image format (WIP/MULTI)."""

    tag: ClassVar[str] = "WIP/MULTI"
    description: ClassVar[str] = "Will Co. multi-frame image format"
    extensions: ClassVar[tuple[str, ...]] = ("wip",)
    aliases: ClassVar[tuple[str, ...]] = ()
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Check whether the stream matches a valid WIP/MULTI archive."""
        if reader.length < _WIPF_HEADER_SIZE:
            return False
        reader.seek(0)
        if reader.read_exact(4) != _SIGNATURE:
            return False
        try:
            entries, _ = _parse_archive(reader, "frame")
            return len(entries) > 0
        except CorruptArchiveError:
            return False
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all frame entries in the WIP/MULTI file and cache synthesized headers."""
        base_name = path.stem
        entries, headers = _parse_archive(reader, base_name)
        reader.cache[_CACHE_KEY_HEADERS] = headers
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract a single frame prefixed with its synthesized 0x20-byte WIPF header."""
        headers = reader.cache.get(_CACHE_KEY_HEADERS)
        header: bytes | None = headers.get(entry.name) if isinstance(headers, dict) else None
        if header is None:
            fallback_base = Path(reader.stream_name).stem if reader.stream_name else "frame"
            _, parsed_headers = _parse_archive(reader, fallback_base)
            reader.cache[_CACHE_KEY_HEADERS] = parsed_headers
            header = parsed_headers.get(entry.name)
            if header is None:
                idx = _extract_frame_index(entry.name)
                if idx is not None:
                    alt_name = f"{fallback_base}#{idx:04d}.wip"
                    header = parsed_headers.get(alt_name)
            if header is None:
                raise CorruptArchiveError(
                    f"WIP/MULTI header metadata not found for entry {entry.name!r}"
                )

        payload_size = (
            entry.packed_size if entry.packed_size is not None else entry.size - _WIPF_HEADER_SIZE
        )
        if entry.offset < 0 or payload_size < 0 or entry.offset + payload_size > reader.length:
            raise CorruptArchiveError(
                f"WIP/MULTI entry '{entry.name}' read out of bounds "
                f"(offset={entry.offset}, payload_size={payload_size}, file_size={reader.length})"
            )

        reader.seek(entry.offset)
        payload = reader.read_exact(payload_size) if payload_size > 0 else b""
        return header + payload
