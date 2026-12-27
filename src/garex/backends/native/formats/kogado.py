"""Kogado engine resource archive (.arc) format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Kogado/ArcARC.cs
- Specification: docs/formats/ARC_KOGADO.md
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

_SIGNATURE = 0xA8BCADBE  # 'ARCW' ^ 0xFFFFFFFF
_HEADER_SIZE = 0x10
_CHUNK_HEADER_SIZE = 0x0C
_SECTION_HEADER_SIZE = 0x10
_MAX_SECTION_COUNT = 0x10000
_MAX_ENTRY_COUNT = 0x40000
_XOR_KEY = 0xFF
_OVA_CACHE_KEY = "kogado_ova_headers"

# Precomputed translation table for fast 0xFF XOR unobfuscation.
_XOR_FF_TABLE = bytes(i ^ _XOR_KEY for i in range(256))


def _xor_ff(data: bytes) -> bytes:
    """Apply Kogado's 0xFF XOR stream obfuscation/deobfuscation."""
    return data.translate(_XOR_FF_TABLE)


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("dds", "png", "bmp", "jpg", "jpeg", "tga"):
        return "image"
    if ext in ("ova", "ogg", "wav", "mp3", "mid", "midi", "wma"):
        return "audio"
    if ext in ("txt", "scr", "ks", "scn", "dat"):
        return "script"
    return "unknown"


def _read_chunk_header(reader: BinaryReader, offset: int) -> tuple[int, int, int]:
    """Read and validate a 12-byte chunk header at ``offset``."""
    if offset < _HEADER_SIZE or offset + _CHUNK_HEADER_SIZE > reader.length:
        raise CorruptArchiveError(
            f"Kogado chunk header out of bounds at 0x{offset:X} (file size {reader.length})"
        )
    reader.seek(offset)
    size, chunk_type, unpacked_size = struct.unpack("<iii", reader.read_exact(_CHUNK_HEADER_SIZE))
    if size <= _CHUNK_HEADER_SIZE or offset + size > reader.length:
        raise CorruptArchiveError(
            f"Invalid Kogado chunk size {size} at 0x{offset:X} (file size {reader.length})"
        )
    if unpacked_size <= 0 or unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
        raise CorruptArchiveError(
            f"Invalid Kogado chunk unpacked_size {unpacked_size} at 0x{offset:X}"
        )
    return size, chunk_type, unpacked_size


def _read_chunk(reader: BinaryReader) -> bytes:
    """Read, XOR-0xFF decode, and LZSS-decompress a Kogado index chunk."""
    start_pos = reader.tell()
    size, _chunk_type, unpacked_size = _read_chunk_header(reader, start_pos)
    raw = reader.read_exact(size - _CHUNK_HEADER_SIZE)
    decrypted = _xor_ff(raw)
    data = decompress_lzss(decrypted, unpacked_size)
    if len(data) != unpacked_size:
        raise CorruptArchiveError(
            f"Kogado chunk truncated during LZSS decompression: expected {unpacked_size} bytes, got {len(data)}"
        )
    reader.seek(start_pos + size)
    return data


def _read_filename(filenames: bytes, pos: int) -> str:
    """Read a null-terminated UTF-16LE filename starting at ``pos``."""
    if pos < 0 or pos >= len(filenames):
        raise CorruptArchiveError(
            f"Kogado filename offset {pos} out of bounds (table size {len(filenames)})"
        )
    end = pos
    buf_len = len(filenames)
    while end + 1 < buf_len:
        if filenames[end] == 0 and filenames[end + 1] == 0:
            break
        end += 2
    try:
        return filenames[pos:end].decode("utf-16-le")
    except UnicodeDecodeError as exc:
        raise CorruptArchiveError(f"Invalid UTF-16LE filename at offset {pos}: {exc}") from exc


def _check_i32(buf: bytes, offset: int, limit: int, label: str) -> int:
    if offset < 0 or offset + 4 > limit:
        raise CorruptArchiveError(f"Kogado index truncated while reading {label} at 0x{offset:X}")
    return struct.unpack_from("<i", buf, offset)[0]


def _check_u32(buf: bytes, offset: int, limit: int, label: str) -> int:
    if offset < 0 or offset + 4 > limit:
        raise CorruptArchiveError(f"Kogado index truncated while reading {label} at 0x{offset:X}")
    return struct.unpack_from("<I", buf, offset)[0]


def _read_generic_section(
    index: bytes,
    filenames: bytes,
    base_offset: int,
    file_size: int,
    name_pos: int,
    layout_pos: int,
    section_end: int,
    count: int,
    entries: list[Entry],
) -> None:
    if layout_pos + count * 0x10 > section_end:
        raise CorruptArchiveError("Kogado generic section layout exceeds section bounds")
    for _ in range(count):
        name = _read_filename(filenames, _check_i32(index, name_pos, section_end, "name_offset"))
        entry_off = _check_u32(index, layout_pos, section_end, "offset") + base_offset
        packed_size = _check_u32(index, layout_pos + 4, section_end, "packed_size")
        unpacked_size = _check_u32(index, layout_pos + 0x0C, section_end, "unpacked_size")

        if entry_off < 0 or entry_off + packed_size > file_size:
            raise CorruptArchiveError(
                f"Kogado entry '{name}' out of bounds "
                f"(offset={entry_off}, packed_size={packed_size}, file_size={file_size})"
            )
        if unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"Kogado entry '{name}' unpacked_size {unpacked_size} exceeds limit "
                f"({DEFAULT_MAX_DECOMPRESS_SIZE} bytes)"
            )

        entries.append(
            Entry(
                name=name,
                size=unpacked_size,
                packed_size=packed_size,
                offset=entry_off,
                type=_detect_type(name),
            )
        )
        name_pos += 4
        layout_pos += 0x10


def _read_dds_section(
    index: bytes,
    filenames: bytes,
    base_offset: int,
    file_size: int,
    name_pos: int,
    layout_pos: int,
    section_end: int,
    count: int,
    entries: list[Entry],
) -> None:
    header_count = _check_i32(index, layout_pos, section_end, "dds_header_count")
    if header_count < 0 or header_count > _MAX_ENTRY_COUNT:
        raise CorruptArchiveError(f"Invalid Kogado DDS header count: {header_count}")
    layout_pos += 4
    headers_end = layout_pos + header_count * 0x0C
    if headers_end > section_end:
        raise CorruptArchiveError("Kogado DDS header table exceeds section bounds")
    layout_pos = headers_end

    if layout_pos + count * 0x14 > section_end:
        raise CorruptArchiveError("Kogado DDS entry layout exceeds section bounds")

    for _ in range(count):
        name = _read_filename(filenames, _check_i32(index, name_pos, section_end, "dds_name_offset"))
        entry_off = _check_u32(index, layout_pos, section_end, "dds_offset") + base_offset
        packed_size = _check_u32(index, layout_pos + 4, section_end, "dds_packed_size")
        unpacked_size = _check_u32(index, layout_pos + 0x0C, section_end, "dds_unpacked_size")
        header_id = _check_i32(index, layout_pos + 0x10, section_end, "dds_header_id")

        if header_id < 0 or header_id >= header_count:
            raise CorruptArchiveError(
                f"Kogado DDS entry '{name}' references invalid header_id {header_id} (count={header_count})"
            )
        if entry_off < 0 or entry_off + packed_size > file_size:
            raise CorruptArchiveError(
                f"Kogado DDS entry '{name}' out of bounds "
                f"(offset={entry_off}, packed_size={packed_size}, file_size={file_size})"
            )
        if unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"Kogado DDS entry '{name}' unpacked_size {unpacked_size} exceeds limit "
                f"({DEFAULT_MAX_DECOMPRESS_SIZE} bytes)"
            )

        entries.append(
            Entry(
                name=name,
                size=unpacked_size,
                packed_size=packed_size,
                offset=entry_off,
                type="image",
            )
        )
        name_pos += 4
        layout_pos += 0x14


def _read_ova_section(
    index: bytes,
    filenames: bytes,
    base_offset: int,
    file_size: int,
    name_pos: int,
    layout_pos: int,
    section_end: int,
    count: int,
    entries: list[Entry],
    ova_headers: dict[tuple[str, int], bytes],
) -> None:
    header_count = _check_i32(index, layout_pos + 4, section_end, "ova_header_count")
    if header_count < 0 or header_count > _MAX_ENTRY_COUNT:
        raise CorruptArchiveError(f"Invalid Kogado OVA header count: {header_count}")
    layout_pos += 8

    headers: list[bytes] = []
    for _ in range(header_count):
        header_len = _check_i32(index, layout_pos + 8, section_end, "ova_header_len")
        header_pos = layout_pos + 12
        if header_len < 0 or header_pos + header_len > section_end:
            raise CorruptArchiveError("Kogado OVA header exceeds section bounds")
        headers.append(index[header_pos : header_pos + header_len])
        layout_pos = header_pos + header_len

    if layout_pos + count * 0x0C > section_end:
        raise CorruptArchiveError("Kogado OVA entry layout exceeds section bounds")

    for _ in range(count):
        name = _read_filename(filenames, _check_i32(index, name_pos, section_end, "ova_name_offset"))
        entry_off = _check_u32(index, layout_pos, section_end, "ova_offset") + base_offset
        unpacked_size = _check_u32(index, layout_pos + 4, section_end, "ova_unpacked_size")
        header_id = _check_i32(index, layout_pos + 8, section_end, "ova_header_id")

        if header_id < 0 or header_id >= header_count:
            raise CorruptArchiveError(
                f"Kogado OVA entry '{name}' references invalid header_id {header_id} (count={header_count})"
            )
        header = headers[header_id]
        if unpacked_size < len(header):
            raise CorruptArchiveError(
                f"Kogado OVA entry '{name}' unpacked_size {unpacked_size} is smaller than header ({len(header)})"
            )
        if unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"Kogado OVA entry '{name}' unpacked_size {unpacked_size} exceeds limit "
                f"({DEFAULT_MAX_DECOMPRESS_SIZE} bytes)"
            )
        packed_size = unpacked_size - len(header)
        if entry_off < 0 or entry_off + packed_size > file_size:
            raise CorruptArchiveError(
                f"Kogado OVA entry '{name}' out of bounds "
                f"(offset={entry_off}, size={packed_size}, file_size={file_size})"
            )

        ova_headers[(name, entry_off)] = header
        entries.append(
            Entry(
                name=name,
                size=unpacked_size,
                packed_size=packed_size,
                offset=entry_off,
                type="audio",
            )
        )
        name_pos += 4
        layout_pos += 0x0C


def _parse_index(reader: BinaryReader) -> tuple[list[Entry], dict[tuple[str, int], bytes]]:
    """Validate header, decompress index chunks, and parse all directory sections."""
    file_size = reader.length
    if file_size < _HEADER_SIZE + _CHUNK_HEADER_SIZE:
        raise CorruptArchiveError(f"Kogado archive too small: {file_size} bytes")

    reader.seek(0)
    signature = reader.read_u32_le()
    if signature != _SIGNATURE:
        raise CorruptArchiveError(
            f"Invalid Kogado signature: expected 0x{_SIGNATURE:08X}, got 0x{signature:08X}"
        )

    reader.seek(0x0C)
    base_offset = reader.read_u32_le()
    if base_offset > file_size:
        raise CorruptArchiveError(
            f"Kogado base_offset 0x{base_offset:X} exceeds file size ({file_size} bytes)"
        )

    reader.seek(_HEADER_SIZE)
    filenames = _read_chunk(reader)
    index = _read_chunk(reader)

    if len(index) < 4:
        raise CorruptArchiveError("Kogado index chunk too small")
    section_count = struct.unpack_from("<i", index, 0)[0]
    if section_count < 0 or section_count > _MAX_SECTION_COUNT:
        raise CorruptArchiveError(f"Invalid Kogado section count: {section_count}")

    entries: list[Entry] = []
    ova_headers: dict[tuple[str, int], bytes] = {}
    pos = 4
    index_len = len(index)

    for _ in range(section_count):
        if pos + _SECTION_HEADER_SIZE > index_len:
            raise CorruptArchiveError(f"Kogado section header truncated at 0x{pos:X}")
        tag = index[pos : pos + 4]
        count = struct.unpack_from("<i", index, pos + 8)[0]
        section_size = struct.unpack_from("<i", index, pos + 0x0C)[0]
        if count < 0 or count > _MAX_ENTRY_COUNT:
            raise CorruptArchiveError(f"Invalid Kogado section entry count: {count}")
        if len(entries) + count > _MAX_ENTRY_COUNT:
            raise CorruptArchiveError(f"Total Kogado entry count exceeds limit ({_MAX_ENTRY_COUNT})")
        if section_size < 0 or pos + _SECTION_HEADER_SIZE + section_size > index_len:
            raise CorruptArchiveError(
                f"Kogado section extends beyond index chunk (pos=0x{pos:X}, size={section_size})"
            )

        name_pos = pos + _SECTION_HEADER_SIZE
        layout_pos = name_pos + 4 * count
        section_end = name_pos + section_size
        if layout_pos > section_end:
            raise CorruptArchiveError("Kogado section name table exceeds section bounds")

        if tag == b"DDS\x00":
            _read_dds_section(
                index, filenames, base_offset, file_size, name_pos, layout_pos, section_end, count, entries
            )
        elif tag == b"OVA\x00":
            _read_ova_section(
                index,
                filenames,
                base_offset,
                file_size,
                name_pos,
                layout_pos,
                section_end,
                count,
                entries,
                ova_headers,
            )
        else:
            _read_generic_section(
                index, filenames, base_offset, file_size, name_pos, layout_pos, section_end, count, entries
            )

        pos = section_end

    reader.cache[_OVA_CACHE_KEY] = ova_headers
    return entries, ova_headers


@register_format
class KogadoArcFormat(NativeFormat):
    """Kogado engine resource archive (.arc)."""

    tag: ClassVar[str] = "ARC/KOGADO"
    description: ClassVar[str] = "Kogado engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("arc",)
    aliases: ClassVar[tuple[str, ...]] = ("KOGADO",)
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for the 0xA8BCADBE magic signature and valid index chunk bounds."""
        if reader.length < _HEADER_SIZE + _CHUNK_HEADER_SIZE:
            return False
        try:
            reader.seek(0)
            if reader.read_u32_le() != _SIGNATURE:
                return False
            reader.seek(0x0C)
            base_offset = reader.read_u32_le()
            if base_offset > reader.length:
                return False
            size1, _type1, _unpacked1 = _read_chunk_header(reader, _HEADER_SIZE)
            second_pos = _HEADER_SIZE + size1
            _read_chunk_header(reader, second_pos)
            return True
        except CorruptArchiveError:
            return False
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse and validate all sections of a Kogado .arc archive."""
        entries, _ = _parse_index(reader)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read, XOR-0xFF decode, and reconstruct an entry payload."""
        ova_headers = reader.cache.get(_OVA_CACHE_KEY)
        if ova_headers is None:
            _, ova_headers = _parse_index(reader)

        stored_size = entry.packed_size if entry.packed_size is not None else entry.size
        if stored_size < 0 or entry.offset < 0 or entry.offset + stored_size > reader.length:
            raise CorruptArchiveError(
                f"Kogado entry '{entry.name}' read out of bounds "
                f"(offset={entry.offset}, stored_size={stored_size}, file_size={reader.length})"
            )
        if entry.size < 0 or entry.size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"Kogado entry '{entry.name}' unpacked_size {entry.size} exceeds limit "
                f"({DEFAULT_MAX_DECOMPRESS_SIZE} bytes)"
            )

        reader.seek(entry.offset)
        raw = reader.read_exact(stored_size)
        decrypted = _xor_ff(raw)

        ova_header = ova_headers.get((entry.name, entry.offset))
        if ova_header is not None:
            return ova_header + decrypted

        return decompress_lzss(decrypted, entry.size)
