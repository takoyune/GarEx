"""TopCat TCD1 (.tcd) data archive implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/TopCat/ArcTCD1.cs
- Specification: docs/formats/TCD1.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader, DEFAULT_MAX_DECOMPRESS_SIZE
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

TCD1_MAGIC = b"TCD1"
HEADER_SIZE = 16
MAX_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)
NAME_KEY = 0x57
CACHE_KEY = "topcat_tcd1_entries"

_HEADER_STRUCT = struct.Struct("<4siII")
_U32_STRUCT = struct.Struct("<I")


def _build_crc32_normal_table() -> tuple[int, ...]:
    """Build standard non-reflected CRC-32 lookup table (poly 0x04C11DB7, Ogg)."""
    table: list[int] = []
    for i in range(256):
        crc = i << 24
        for _ in range(8):
            if crc & 0x80000000:
                crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF
            else:
                crc = (crc << 1) & 0xFFFFFFFF
        table.append(crc)
    return tuple(table)


_CRC32_NORMAL_TABLE = _build_crc32_normal_table()


def _ogg_crc32(data: bytes | bytearray, start: int, length: int) -> int:
    """Compute non-reflected Ogg CRC-32 (init 0, xorout 0)."""
    crc = 0
    table = _CRC32_NORMAL_TABLE
    end = start + length
    for b in data[start:end]:
        crc = ((crc << 8) ^ table[((crc >> 24) ^ b) & 0xFF]) & 0xFFFFFFFF
    return crc


def _classify_entry_type(name: str) -> str | None:
    """Infer GarEx entry type from filename extension."""
    ext = Path(name).suffix.lower()
    if ext == ".spd":
        return "image"
    if ext in (".ogg", ".wav"):
        return "audio"
    if ext in (".tsf", ".tct"):
        return "script"
    return None


def _restore_ogg_stream(data: bytes) -> bytes:
    """Restore CRC-32 checksums on each OggS page header."""
    buf = bytearray(data)
    remaining = len(buf)
    src = 0
    while remaining > 0x1B and buf[src : src + 4] == b"OggS":
        segment_count = buf[src + 0x1A]
        buf[src + 0x16 : src + 0x1A] = b"\x00\x00\x00\x00"
        page_size = segment_count + 0x1B
        if segment_count != 0:
            if remaining < page_size:
                break
            seg_start = src + 0x1B
            page_size += sum(buf[seg_start : seg_start + segment_count])
        remaining -= page_size
        if remaining < 0:
            break
        crc = _ogg_crc32(buf, src, page_size)
        _U32_STRUCT.pack_into(buf, src + 0x16, crc)
        src += page_size
    return bytes(buf)


def _open_script(data: bytes) -> bytes:
    """Decompress LZ-packed .TSF/.TCT script and rotate each byte right by 1."""
    if len(data) < 4:
        raise CorruptArchiveError(f"TCD1 script entry truncated (size={len(data)})")
    unpacked_size = struct.unpack_from("<i", data, 0)[0]
    if unpacked_size < 0 or unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
        raise CorruptArchiveError(
            f"Invalid TCD1 script unpacked size: {unpacked_size}"
        )
    if unpacked_size == 0:
        return b""

    output = bytearray(unpacked_size)
    src = 4
    src_len = len(data)
    dst = 0
    bits = 2

    while dst < unpacked_size:
        bits >>= 1
        if bits == 1:
            if src >= src_len:
                break
            bits = data[src] | 0x100
            src += 1
        if (bits & 1) == 0:
            if src + 1 >= src_len:
                raise CorruptArchiveError(
                    "Truncated LZ back-reference in TCD1 script entry"
                )
            b0 = data[src]
            b1 = data[src + 1]
            src += 2
            offset = (b1 << 4) | (b0 >> 4)
            count = min((b0 & 0x0F) + 3, unpacked_size - dst)
            if offset <= 0 or offset > dst:
                raise CorruptArchiveError(
                    f"Invalid LZ back-reference offset {offset} at dst={dst} in TCD1 script"
                )
            for _ in range(count):
                output[dst] = output[dst - offset]
                dst += 1
        else:
            if src >= src_len:
                raise CorruptArchiveError(
                    "Truncated LZ literal byte in TCD1 script entry"
                )
            output[dst] = data[src]
            src += 1
            dst += 1

    # RotByteR(b, 1)
    for i in range(unpacked_size):
        b = output[i]
        output[i] = ((b >> 1) | ((b & 1) << 7)) & 0xFF

    return bytes(output)


def _open_spdc(data: bytes) -> bytes:
    """Decrypt obfuscated SPD header when present."""
    if len(data) <= 0x14:
        return data
    sig = data[:4]
    if sig in (b"SPDC", b"SPD8"):
        return data

    header = bytearray(data[:0x14])
    header_key = (header[0x12] + header[0x10]) & 0xFF
    for i in range(4):
        header[i] = (header[i] - header_key) & 0xFF

    if header[:3] == b"SPD" and header[3] in (ord("C"), ord("8"), ord("7")):
        return bytes(header) + data[0x14:]
    return data


def _parse_index(reader: BinaryReader) -> list[Entry]:
    """Read, decrypt, and strictly validate the TCD1 header, offsets, and names."""
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"TCD1 archive header truncated (size={file_size})")

    reader.seek(0)
    magic, count, index_offset, names_offset = _HEADER_STRUCT.unpack(
        reader.read_exact(HEADER_SIZE)
    )
    if magic != TCD1_MAGIC:
        raise CorruptArchiveError(f"Invalid TCD1 signature: {magic!r}")
    if count <= 0 or count >= MAX_ENTRIES:
        raise CorruptArchiveError(f"Invalid TCD1 entry count: {count}")

    offset_table_size = (count + 1) * 4
    if (
        index_offset < HEADER_SIZE
        or index_offset > file_size
        or offset_table_size > file_size - index_offset
    ):
        raise CorruptArchiveError(
            f"TCD1 offset table out of bounds "
            f"(index_offset={index_offset}, count={count}, file_size={file_size})"
        )
    if names_offset < HEADER_SIZE or names_offset > file_size:
        raise CorruptArchiveError(
            f"TCD1 names_offset out of bounds "
            f"(names_offset={names_offset}, file_size={file_size})"
        )

    reader.seek(index_offset)
    raw_offsets = struct.unpack(f"<{count + 1}I", reader.read_exact(offset_table_size))
    offsets: list[int] = [0] * (count + 1)
    for i in range(count):
        delta = (index_offset << ((i & 7) + 8)) & 0xFFFFFFFF
        offsets[i] = (raw_offsets[i] - delta) & 0xFFFFFFFF
    offsets[count] = raw_offsets[count]

    names_length = file_size - names_offset
    reader.seek(names_offset)
    raw_names = bytearray(reader.read_exact(names_length))
    for i in range(names_length):
        if raw_names[i] != 0:
            raw_names[i] = (raw_names[i] - NAME_KEY) & 0xFF

    entries: list[Entry] = []
    name_start = 0
    entry_num = 0
    for i, b in enumerate(raw_names):
        if b != 0:
            continue
        if entry_num >= count:
            raise CorruptArchiveError(
                f"TCD1 names table contains more than {count} entries"
            )
        name = raw_names[name_start:i].decode("cp932", errors="replace")
        name_start = i + 1

        entry_offset = offsets[entry_num]
        end_offset = offsets[entry_num + 1]
        if end_offset < entry_offset:
            raise CorruptArchiveError(
                f"TCD1 entry '{name}' has inverted offsets "
                f"(start={entry_offset}, end={end_offset})"
            )
        entry_size = end_offset - entry_offset
        if entry_offset > file_size or entry_size > file_size - entry_offset:
            raise CorruptArchiveError(
                f"TCD1 entry '{name}' out of bounds "
                f"(offset={entry_offset}, size={entry_size}, file_size={file_size})"
            )

        entries.append(
            Entry(
                name=name,
                size=entry_size,
                packed_size=None,
                offset=entry_offset,
                type=_classify_entry_type(name),
            )
        )
        entry_num += 1

    if entry_num != count:
        raise CorruptArchiveError(
            f"TCD1 names table entry count mismatch "
            f"(expected={count}, parsed={entry_num})"
        )

    return entries


def _get_cached_entries(reader: BinaryReader) -> list[Entry]:
    """Return parsed entries from reader.cache, parsing once per reader."""
    cached = reader.cache.get(CACHE_KEY)
    if cached is None:
        cached = _parse_index(reader)
        reader.cache[CACHE_KEY] = cached
    return cached


@register_format
class Tcd1Format(NativeFormat):
    """TopCat TCD1 data archive decoder."""

    tag: ClassVar[str] = "TCD1"
    description: ClassVar[str] = "TopCat data archive"
    extensions: ClassVar[tuple[str, ...]] = ("tcd",)
    aliases: ClassVar[tuple[str, ...]] = ()
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for 'TCD1' signature and a valid offset/name directory."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            _parse_index(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the TCD1 index and return archive metadata and entry list."""
        entries = _get_cached_entries(reader)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read and post-process a TCD1 entry with strict bounds checks."""
        if entry.size < 0:
            raise CorruptArchiveError(
                f"Negative size {entry.size} for TCD1 entry '{entry.name}'"
            )
        if entry.size == 0:
            return b""
        if (
            entry.offset < 0
            or entry.offset > reader.length
            or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"TCD1 entry '{entry.name}' extends beyond archive bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )

        reader.seek(entry.offset)
        data = reader.read_exact(entry.size)

        ext = Path(entry.name).suffix.lower()
        if ext == ".ogg":
            return _restore_ogg_stream(data)
        if ext in (".tsf", ".tct"):
            return _open_script(data)
        if ext == ".spd":
            return _open_spdc(data)
        return data
