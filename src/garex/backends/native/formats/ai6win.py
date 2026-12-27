"""Silky's AI6WIN (.arc) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Silky/ArcAi6Win.cs
- Specification: docs/formats/ARC_AI6WIN.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE, BinaryReader
from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_NAME_BUFFER_SIZE = 0x104
_ENTRY_TAIL_SIZE = 12
_ENTRY_RECORD_SIZE = _NAME_BUFFER_SIZE + _ENTRY_TAIL_SIZE
_MAX_ENTRY_COUNT = 0x40000
_INVALID_FILENAME_BYTES = frozenset(b'<>:"\\|?*')


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("png", "bmp", "jpg", "jpeg", "tga", "g16", "g24", "akb", "wip", "msk"):
        return "image"
    if ext in ("ogg", "wav", "mp3", "mid", "midi", "wma"):
        return "audio"
    if ext in ("mes", "txt", "scr", "ks", "scn", "ai6", "dat"):
        return "script"
    return "unknown"


def _decrypt_name(name_buffer: bytes) -> str:
    """Decrypt a 0x104-byte AI6WIN index name buffer using decreasing-byte subtraction.

    Raises:
        CorruptArchiveError: If the name length is zero, contains invalid filename
            characters, or cannot be decoded strictly as CP932.
    """
    if len(name_buffer) != _NAME_BUFFER_SIZE:
        raise CorruptArchiveError(
            f"Invalid AI6WIN name buffer size: expected {_NAME_BUFFER_SIZE}, got {len(name_buffer)}"
        )

    name_length = name_buffer.find(0)
    if name_length == 0:
        raise CorruptArchiveError("AI6WIN entry has empty (zero-length) filename")
    if name_length == -1:
        name_length = _NAME_BUFFER_SIZE

    key = (name_length + 1) & 0xFF
    decrypted = bytearray(name_length)
    for j in range(name_length):
        val = (name_buffer[j] - key) & 0xFF
        key = (key - 1) & 0xFF
        if val < 0x20 or val in _INVALID_FILENAME_BYTES:
            raise CorruptArchiveError(f"AI6WIN entry filename contains invalid byte 0x{val:02X}")
        decrypted[j] = val

    try:
        return decrypted.decode("cp932")
    except UnicodeDecodeError as exc:
        raise CorruptArchiveError(f"AI6WIN entry filename is not valid CP932: {exc}") from exc


def _parse_index(reader: BinaryReader) -> list[Entry]:
    """Validate header and parse all directory records from an AI6WIN archive."""
    file_size = reader.length
    if file_size < 4 + _ENTRY_RECORD_SIZE:
        raise CorruptArchiveError(f"AI6WIN archive too small: {file_size} bytes")

    reader.seek(0)
    count = reader.read_i32_le()
    if count <= 0 or count > _MAX_ENTRY_COUNT:
        raise CorruptArchiveError(f"Invalid AI6WIN entry count: {count}")

    index_size = count * _ENTRY_RECORD_SIZE
    data_start = 4 + index_size
    if data_start > file_size:
        raise CorruptArchiveError(
            f"AI6WIN index table exceeds file size: need {data_start} bytes, file is {file_size} bytes"
        )

    entries: list[Entry] = []
    for _ in range(count):
        name_buffer = reader.read_exact(_NAME_BUFFER_SIZE)
        name = _decrypt_name(name_buffer)

        packed_size, unpacked_size, offset = struct.unpack(">III", reader.read_exact(_ENTRY_TAIL_SIZE))
        if offset < data_start or offset + packed_size > file_size:
            raise CorruptArchiveError(
                f"AI6WIN entry '{name}' out of bounds (offset={offset}, packed_size={packed_size}, "
                f"data_start={data_start}, file_size={file_size})"
            )
        if unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"AI6WIN entry '{name}' unpacked_size {unpacked_size} exceeds limit "
                f"({DEFAULT_MAX_DECOMPRESS_SIZE} bytes)"
            )

        is_packed = packed_size != unpacked_size
        entries.append(
            Entry(
                name=name,
                size=unpacked_size,
                packed_size=packed_size if is_packed else None,
                offset=offset,
                type=_detect_type(name),
            )
        )

    return entries


@register_format
class Ai6WinFormat(NativeFormat):
    """Silky's AI6WIN engine resource archive (.arc)."""

    tag: ClassVar[str] = "ARC/AI6WIN"
    description: ClassVar[str] = "AI6WIN engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("arc",)
    aliases: ClassVar[tuple[str, ...]] = ("AI6WIN", "SILKY/AI6WIN")
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for a valid AI6WIN archive header, extension, bounds, and decrypted names."""
        stream_name = reader.stream_name
        if stream_name and Path(stream_name).suffix.lower() != ".arc":
            return False

        if reader.length < 4 + _ENTRY_RECORD_SIZE:
            return False

        try:
            _parse_index(reader)
            return True
        except CorruptArchiveError:
            return False
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse and validate the AI6WIN index table."""
        entries = _parse_index(reader)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read an entry payload, decompressing Okumura LZSS when packed."""
        if entry.packed_size is None:
            if entry.size == 0:
                return b""
            if entry.offset < 0 or entry.offset + entry.size > reader.length:
                raise CorruptArchiveError(
                    f"AI6WIN entry '{entry.name}' read out of bounds "
                    f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
                )
            reader.seek(entry.offset)
            return reader.read_exact(entry.size)

        if entry.offset < 0 or entry.offset + entry.packed_size > reader.length:
            raise CorruptArchiveError(
                f"AI6WIN packed entry '{entry.name}' read out of bounds "
                f"(offset={entry.offset}, packed_size={entry.packed_size}, file_size={reader.length})"
            )
        if entry.size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"AI6WIN entry '{entry.name}' unpacked_size {entry.size} exceeds limit "
                f"({DEFAULT_MAX_DECOMPRESS_SIZE} bytes)"
            )

        reader.seek(entry.offset)
        compressed = reader.read_exact(entry.packed_size)
        return decompress_lzss(compressed, entry.size)
