"""Tanaka Tatsuhiro engine WVX/WRC (.wvx, .wrc) audio archive implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Tanaka/ArcWRC.cs
- Specification: docs/formats/WVX.md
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

WVX_MAGIC = b"WVX0"
HEADER_SIZE = 0x10
ENTRY_SIZE = 0x20
NAME_SIZE = 0x1C
MAX_WVX_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)
MAX_UINT32 = 0xFFFFFFFF

_HEADER_STRUCT = struct.Struct("<4sIiI")
_ENTRY_STRUCT = struct.Struct("<28sI")

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "gif", "webp"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "mid", "midi", "wma", "flac"})
_SCRIPT_EXTS = frozenset({"txt", "scr", "ini", "ks", "mes", "cfg"})


def _detect_type(name: str) -> str:
    """Infer entry type from filename extension, defaulting to 'audio'."""
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "audio"


def _decode_name(raw: bytes) -> str:
    """Decode a null-terminated CP932 entry name field."""
    null_pos = raw.find(b"\x00")
    if null_pos != -1:
        raw = raw[:null_pos]
    return raw.decode("cp932", errors="replace").replace("\\", "/")


def _read_index(reader: BinaryReader) -> list[tuple[str, int, int]]:
    """Read and strictly validate the WVX0 header and index table.

    Returns a list of ``(name, offset, size)`` tuples.
    Raises ``CorruptArchiveError`` on invalid magic, size mismatch, count, or bounds.
    """
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"WVX archive header truncated (size={file_size})")

    reader.seek(0)
    magic, total_size, count, _reserved = _HEADER_STRUCT.unpack(reader.read_exact(HEADER_SIZE))
    if magic != WVX_MAGIC:
        raise CorruptArchiveError(f"Invalid WVX magic: {magic!r}")
    if total_size != file_size:
        raise CorruptArchiveError(
            f"WVX total_size mismatch (header={total_size}, file_size={file_size})"
        )
    if count <= 0 or count >= MAX_WVX_ENTRIES:
        raise CorruptArchiveError(f"Invalid WVX entry count: {count}")

    index_size = count * ENTRY_SIZE
    data_start = HEADER_SIZE + index_size
    if data_start > file_size:
        raise CorruptArchiveError(
            f"WVX index table extends beyond file (data_start={data_start}, file_size={file_size})"
        )

    raw_index = reader.read_exact(index_size)
    raw_records = list(_ENTRY_STRUCT.iter_unpack(raw_index))

    records: list[tuple[str, int, int]] = []
    for i, (raw_name, entry_offset) in enumerate(raw_records):
        name = _decode_name(raw_name)
        if not name:
            raise CorruptArchiveError(f"Empty WVX entry name at index {i}")
        next_offset = raw_records[i + 1][1] if i + 1 < count else file_size
        if entry_offset < data_start:
            raise CorruptArchiveError(
                f"WVX entry '{name}' offset {entry_offset} overlaps index table "
                f"(data_start={data_start})"
            )
        if next_offset < entry_offset:
            raise CorruptArchiveError(
                f"WVX entry '{name}' has inverted offsets "
                f"(offset={entry_offset}, next_offset={next_offset})"
            )
        if next_offset > file_size:
            raise CorruptArchiveError(
                f"WVX entry '{name}' extends beyond file "
                f"(offset={entry_offset}, next_offset={next_offset}, file_size={file_size})"
            )
        size = next_offset - entry_offset
        records.append((name, entry_offset, size))

    return records


@register_format
class WvxFormat(NativeFormat):
    """Tanaka Tatsuhiro's engine audio archive (WVX/WRC) decoder and creator."""

    tag: ClassVar[str] = "WVX"
    description: ClassVar[str] = "Tanaka Tatsuhiro's engine audio archive"
    extensions: ClassVar[tuple[str, ...]] = ("wvx", "wrc")
    aliases: ClassVar[tuple[str, ...]] = ("WRC", "TANAKA/WVX")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for 'WVX0' magic, matching total_size, sane count, and valid index."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            _read_index(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the WVX0 index table and return archive metadata and entries."""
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
        """Extract raw uncompressed entry bytes with strict bounds checks."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")
        if entry.size == 0:
            return b""
        if entry.offset < 0 or entry.offset > reader.length or entry.size > reader.length - entry.offset:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond WVX archive bounds "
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
        """Create a WVX0 archive from the given sequence of input files."""
        count = len(files)
        if count <= 0 or count >= MAX_WVX_ENTRIES:
            raise ValueError(
                f"WVX archive entry count must be in 1..{MAX_WVX_ENTRIES - 1}, got {count}"
            )

        data_start = HEADER_SIZE + count * ENTRY_SIZE
        if data_start > MAX_UINT32:
            raise ValueError("WVX index table exceeds 32-bit offset limit")

        index_records: list[tuple[bytes, int]] = []
        payloads: list[bytes] = []
        offset = data_start

        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir is not None else Path(rel_path)
            content = full_path.read_bytes()
            size = len(content)

            clean_name = os.path.basename(rel_path)
            raw_name = clean_name.encode("cp932")
            if not raw_name or len(raw_name) > NAME_SIZE:
                raise ValueError(
                    f"WVX entry name must encode to 1..{NAME_SIZE} CP932 bytes: {clean_name!r}"
                )
            padded_name = raw_name.ljust(NAME_SIZE, b"\x00")

            if offset > MAX_UINT32 or size > MAX_UINT32 or offset + size > MAX_UINT32:
                raise ValueError(f"WVX archive exceeds 32-bit offset/size limit at '{clean_name}'")

            index_records.append((padded_name, offset))
            payloads.append(content)
            offset += size

        total_size = offset
        output.seek(0)
        output.write(_HEADER_STRUCT.pack(WVX_MAGIC, total_size, count, 0))
        for padded_name, entry_offset in index_records:
            output.write(_ENTRY_STRUCT.pack(padded_name, entry_offset))
        for content in payloads:
            if content:
                output.write(content)
