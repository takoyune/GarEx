"""Silky's AZURITE (.arc) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Silky/ArcAzurite.cs
- Specification: docs/formats/ARC_AZURITE.md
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

_MIN_INDEX_SIZE = 10
_ENTRY_TAIL_SIZE = 12
_MAX_ENTRY_COUNT = 0x40000
_INVALID_FILENAME_BYTES = frozenset(b'<>:"/\\|?*')


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("png", "bmp", "jpg", "jpeg", "tga", "g16", "g24", "akb", "wip", "msk"):
        return "image"
    if ext in ("ogg", "wav", "mp3", "mid", "midi", "wma"):
        return "audio"
    if ext in ("mes", "txt", "scr", "ks", "scn", "ai6", "dat"):
        return "script"
    return "unknown"


def _decrypt_name(raw_name: bytes) -> str:
    """Decrypt an AZURITE filename using decreasing-byte addition and decode as CP932.

    The initial key equals the filename byte length and decrements by 1 (mod 256)
    for each byte: ``decrypted[i] = (raw[i] + key) & 0xFF``.
    """
    length = len(raw_name)
    if length == 0:
        raise CorruptArchiveError("AZURITE entry has empty (zero-length) filename")

    key = length & 0xFF
    decrypted = bytearray(length)
    for i, b in enumerate(raw_name):
        val = (b + key) & 0xFF
        key = (key - 1) & 0xFF
        if val < 0x20 or val in _INVALID_FILENAME_BYTES:
            raise CorruptArchiveError(f"AZURITE entry filename contains invalid byte 0x{val:02X}")
        decrypted[i] = val

    try:
        return decrypted.decode("cp932")
    except UnicodeDecodeError as exc:
        raise CorruptArchiveError(f"AZURITE entry filename is not valid CP932: {exc}") from exc


def _parse_index(reader: BinaryReader) -> list[Entry]:
    """Validate header and parse all variable-length directory records from an AZURITE archive."""
    file_size = reader.length
    if file_size < 4 + _MIN_INDEX_SIZE + 1:
        raise CorruptArchiveError(f"AZURITE archive too small: {file_size} bytes")

    reader.seek(0)
    index_size = reader.read_u32_le()
    if index_size < _MIN_INDEX_SIZE or index_size >= file_size - 4:
        raise CorruptArchiveError(
            f"Invalid AZURITE index_size: {index_size} (file_size={file_size})"
        )

    data_start = 4 + index_size
    index_data = reader.read_exact(index_size)
    if index_data[0] == 0:
        raise CorruptArchiveError("AZURITE index starts with zero-length filename")

    entries: list[Entry] = []
    pos = 0
    while pos < index_size:
        if len(entries) >= _MAX_ENTRY_COUNT:
            raise CorruptArchiveError(
                f"AZURITE entry count exceeds maximum limit ({_MAX_ENTRY_COUNT})"
            )

        name_length = index_data[pos]
        pos += 1
        if name_length == 0:
            raise CorruptArchiveError("AZURITE entry has zero-length filename")

        record_end = pos + name_length + _ENTRY_TAIL_SIZE
        if record_end > index_size:
            raise CorruptArchiveError(
                f"AZURITE directory record truncated at index offset {pos - 1} "
                f"(need {record_end} <= {index_size})"
            )

        raw_name = index_data[pos : pos + name_length]
        pos += name_length
        name = _decrypt_name(raw_name)

        packed_size, unpacked_size, offset = struct.unpack_from(">III", index_data, pos)
        pos += _ENTRY_TAIL_SIZE

        if offset < data_start or offset + packed_size > file_size:
            raise CorruptArchiveError(
                f"AZURITE entry '{name}' out of bounds (offset={offset}, packed_size={packed_size}, "
                f"data_start={data_start}, file_size={file_size})"
            )
        if unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"AZURITE entry '{name}' unpacked_size {unpacked_size} exceeds limit "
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

    if not entries:
        raise CorruptArchiveError("AZURITE archive contains no entries")

    return entries


@register_format
class AzuriteFormat(NativeFormat):
    """Silky's AZURITE resource archive (.arc)."""

    tag: ClassVar[str] = "ARC/AZURITE"
    description: ClassVar[str] = "Silky's resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("arc",)
    aliases: ClassVar[tuple[str, ...]] = ("AZURITE", "SILKY/AZURITE")
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for a valid AZURITE archive extension, index bounds, and decrypted names."""
        stream_name = reader.stream_name
        if stream_name and Path(stream_name).suffix.lower() != ".arc":
            return False

        if reader.length < 4 + _MIN_INDEX_SIZE + 1:
            return False

        try:
            _parse_index(reader)
            return True
        except CorruptArchiveError:
            return False
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse and validate the AZURITE index table."""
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
                    f"AZURITE entry '{entry.name}' read out of bounds "
                    f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
                )
            reader.seek(entry.offset)
            return reader.read_exact(entry.size)

        if entry.offset < 0 or entry.offset + entry.packed_size > reader.length:
            raise CorruptArchiveError(
                f"AZURITE packed entry '{entry.name}' read out of bounds "
                f"(offset={entry.offset}, packed_size={entry.packed_size}, file_size={reader.length})"
            )
        if entry.size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"AZURITE entry '{entry.name}' unpacked_size {entry.size} exceeds limit "
                f"({DEFAULT_MAX_DECOMPRESS_SIZE} bytes)"
            )

        reader.seek(entry.offset)
        compressed = reader.read_exact(entry.packed_size)
        return decompress_lzss(compressed, entry.size)
