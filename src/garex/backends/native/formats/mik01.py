"""MAIKA resource archive (DAT/MIK01) decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Maika/ArcMIK01.cs
- Inherited compression/scrambling: https://github.com/morkt/GARbro/blob/master/ArcFormats/Maika/ArcMK2.cs
- Specification: docs/formats/DAT_MIK01.md
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import (
    DEFAULT_MAX_DECOMPRESS_SIZE,
    BinaryReader,
)
from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

MIK01_MAGIC = b"MIK0"
USG01_MAGIC = b"USG0"
VALID_MAGICS = frozenset({MIK01_MAGIC, USG01_MAGIC})
HEADER_TRAILER = b"1\x1A\x00"
HEADER_SIZE = 0x10
ENTRY_RECORD_SIZE = 0x10
NAME_FIELD_SIZE = 0x0C
MAX_MIK01_ENTRIES = 0x7FFF  # signed int16 max (32,767)
UINT32_MAX = 0xFFFFFFFF

_CACHE_KEY_ARC_ID = "mik01:arc_id"
_CACHE_KEY_INDEX = "mik01:index"

_COMPRESSED_SIGNATURES = frozenset({0x3143, 0x3144, 0x3145, 0x3146})  # C1, D1, E1, F1
_SCRAMBLED_SIGNATURE = 0x3145  # E1

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp", "gpx", "agf"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "flac", "opus", "m4a", "wma", "mid", "wv5"})
_SCRIPT_EXTS = frozenset({"txt", "scr", "ks", "xml", "json", "csv", "ini", "lua", "scn"})


@dataclass(frozen=True)
class _ScrambleScheme:
    scrambled_size: int
    scramble_map: tuple[tuple[int, int], ...]


_DEFAULT_SCHEME = _ScrambleScheme(
    scrambled_size=14,
    scramble_map=((7, 11), (9, 12)),
)

_AR_SCHEME = _ScrambleScheme(
    scrambled_size=15,
    scramble_map=((7, 13), (9, 14)),
)

_KNOWN_SCHEMES: dict[str, _ScrambleScheme] = {
    "AR2.0": _AR_SCHEME,
    "USG01": _AR_SCHEME,
}


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


def _read_header(reader: BinaryReader) -> tuple[str, int, int]:
    """Read and validate the MIK01/USG01 header, returning (arc_id, count, index_offset)."""
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"MIK01 archive header truncated (size={file_size})")

    reader.seek(0)
    hdr = reader.read_exact(HEADER_SIZE)
    magic = hdr[0:4]
    if magic not in VALID_MAGICS:
        raise CorruptArchiveError(f"Invalid MIK01 magic: {magic!r}")
    if hdr[4:7] != HEADER_TRAILER:
        raise CorruptArchiveError(f"Invalid MIK01 header trailer: {hdr[4:7]!r}")

    count, index_offset = struct.unpack_from("<hI", hdr, 0x08)
    if count <= 0 or count > MAX_MIK01_ENTRIES:
        raise CorruptArchiveError(f"Invalid MIK01 entry count: {count}")

    index_size = count * ENTRY_RECORD_SIZE
    if index_offset < HEADER_SIZE or index_offset > file_size or index_size > file_size - index_offset:
        raise CorruptArchiveError(
            f"MIK01 index table out of bounds "
            f"(index_offset={index_offset}, count={count}, file_size={file_size})"
        )

    arc_id = hdr[0:5].decode("ascii")
    return arc_id, count, index_offset


def _read_index(reader: BinaryReader) -> tuple[str, list[Entry]]:
    """Parse and validate the MIK01 directory table, caching results on ``reader.cache``."""
    cached_arc_id = reader.cache.get(_CACHE_KEY_ARC_ID)
    cached_index = reader.cache.get(_CACHE_KEY_INDEX)
    if cached_arc_id is not None and cached_index is not None:
        return cached_arc_id, cached_index

    file_size = reader.length
    arc_id, count, index_offset = _read_header(reader)

    reader.seek(index_offset)
    index_bytes = reader.read_exact(count * ENTRY_RECORD_SIZE)

    entries: list[Entry] = []
    offset = HEADER_SIZE
    for idx in range(count):
        rec_start = idx * ENTRY_RECORD_SIZE
        raw_name = index_bytes[rec_start : rec_start + NAME_FIELD_SIZE].split(b"\x00", 1)[0]
        if not raw_name:
            raise CorruptArchiveError(f"MIK01 entry #{idx} has an empty filename")
        name = raw_name.decode("cp932", errors="replace")
        size = struct.unpack_from("<I", index_bytes, rec_start + NAME_FIELD_SIZE)[0]

        if offset > file_size or size > file_size - offset:
            raise CorruptArchiveError(
                f"MIK01 entry '{name}' (#{idx}) extends beyond archive "
                f"(offset={offset}, size={size}, file_size={file_size})"
            )

        entries.append(
            Entry(
                name=name,
                size=size,
                packed_size=None,
                offset=offset,
                type=_detect_type(name),
            )
        )
        offset += size

    reader.cache[_CACHE_KEY_ARC_ID] = arc_id
    reader.cache[_CACHE_KEY_INDEX] = entries
    return arc_id, entries


def _decompress_bpr(data: bytes, rle_code: int, *, max_size: int = DEFAULT_MAX_DECOMPRESS_SIZE) -> bytes:
    """Decompress a MAIKA BPR01/BPR02 RLE stream with strict output bounds."""
    if max_size <= 0:
        raise CorruptArchiveError(f"Invalid max_size {max_size} for BPR decompression")

    out = bytearray()
    pos = 0
    length = len(data)

    while pos < length:
        ctl = data[pos]
        pos += 1
        if ctl == 0xFF:
            break
        if pos + 4 > length:
            raise CorruptArchiveError("Truncated BPR packet count")
        count = struct.unpack_from("<i", data, pos)[0]
        pos += 4
        if count < 0:
            raise CorruptArchiveError(f"Negative BPR packet count: {count}")
        if count > max_size - len(out):
            raise CorruptArchiveError(
                f"Decompressed BPR payload exceeds maximum allowed size ({max_size} bytes)"
            )

        if ctl == rle_code:
            if pos >= length:
                raise CorruptArchiveError("Truncated BPR RLE byte")
            val = data[pos]
            pos += 1
            out.extend(bytes([val]) * count)
        else:
            if pos + count > length:
                raise CorruptArchiveError(
                    f"Truncated BPR literal packet (need {count} bytes, have {length - pos})"
                )
            out.extend(data[pos : pos + count])
            pos += count

    return bytes(out)


@register_format
class MaikaMik01Format(NativeFormat):
    """MAIKA DAT/MIK01 resource archive decoder and creator."""

    tag: ClassVar[str] = "DAT/MIK01"
    description: ClassVar[str] = "MAIKA resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("dat",)
    aliases: ClassVar[tuple[str, ...]] = ()
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for MIK01/USG01 signature, valid count, index bounds, and valid first entry."""
        if reader.length < HEADER_SIZE + ENTRY_RECORD_SIZE:
            return False
        try:
            _arc_id, _count, index_offset = _read_header(reader)
            reader.seek(index_offset)
            rec = reader.read_exact(ENTRY_RECORD_SIZE)
            raw_name = rec[:NAME_FIELD_SIZE].split(b"\x00", 1)[0]
            if not raw_name:
                return False
            size = struct.unpack_from("<I", rec, NAME_FIELD_SIZE)[0]
            if HEADER_SIZE + size > reader.length:
                return False
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the MIK01 directory table and return archive metadata and entries."""
        _arc_id, entries = _read_index(reader)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, list(entries)

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read and optionally unscramble/decompress a MIK01/USG01 entry."""
        arc_id, _entries = _read_index(reader)
        if entry.size == 0:
            return b""
        if entry.offset < 0 or entry.size < 0 or entry.offset > reader.length or entry.size > reader.length - entry.offset:
            raise CorruptArchiveError(
                f"MIK01 entry '{entry.name}' extends beyond archive bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )

        reader.seek(entry.offset)
        raw = reader.read_exact(entry.size)
        if len(raw) < 10:
            return raw

        signature = struct.unpack_from("<H", raw, 0)[0]
        if signature not in _COMPRESSED_SIGNATURES:
            return raw

        scheme = _KNOWN_SCHEMES.get(arc_id, _DEFAULT_SCHEME)
        packed_size = struct.unpack_from("<I", raw, 2)[0]
        if packed_size < scheme.scrambled_size or packed_size > len(raw) - 10:
            return raw

        packed = bytearray(raw[10 : 10 + packed_size])
        if signature == _SCRAMBLED_SIGNATURE and scheme.scrambled_size > 0:
            for a, b in scheme.scramble_map:
                packed[a], packed[b] = packed[b], packed[a]

        decompressed = decompress_lzss(bytes(packed), max_size=DEFAULT_MAX_DECOMPRESS_SIZE)
        if decompressed.startswith(b"BPR02"):
            return _decompress_bpr(decompressed[5:], rle_code=3, max_size=DEFAULT_MAX_DECOMPRESS_SIZE)
        if decompressed.startswith(b"BPR01"):
            return _decompress_bpr(decompressed[5:], rle_code=1, max_size=DEFAULT_MAX_DECOMPRESS_SIZE)
        return decompressed

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new uncompressed MAIKA MIK01 archive."""
        count = len(files)
        if count <= 0 or count > MAX_MIK01_ENTRIES:
            raise ValueError(f"MIK01 entry count must be between 1 and {MAX_MIK01_ENTRIES}")

        encoded_items: list[tuple[bytes, bytes]] = []
        total_payload = 0
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name or "\x00" in clean_name:
                raise ValueError(f"Invalid MIK01 entry name: {clean_name!r}")
            try:
                raw_name = clean_name.encode("cp932")
            except UnicodeEncodeError as exc:
                raise ValueError(f"MIK01 entry name cannot be encoded in CP932: {clean_name!r}") from exc
            if len(raw_name) > NAME_FIELD_SIZE:
                raise ValueError(
                    f"MIK01 entry name exceeds {NAME_FIELD_SIZE} bytes in CP932: {clean_name!r}"
                )

            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > UINT32_MAX:
                raise ValueError(f"MIK01 entry '{clean_name}' exceeds uint32 size limit")
            total_payload += len(payload)
            if HEADER_SIZE + total_payload > UINT32_MAX:
                raise ValueError("MIK01 archive exceeds uint32 index offset limit")
            encoded_items.append((raw_name, payload))

        index_offset = HEADER_SIZE + total_payload
        header = bytearray(HEADER_SIZE)
        header[0:4] = MIK01_MAGIC
        header[4:7] = HEADER_TRAILER
        struct.pack_into("<hIH", header, 0x08, count, index_offset, 0)

        index = bytearray()
        for raw_name, payload in encoded_items:
            rec = bytearray(ENTRY_RECORD_SIZE)
            rec[: len(raw_name)] = raw_name
            struct.pack_into("<I", rec, NAME_FIELD_SIZE, len(payload))
            index.extend(rec)

        output.seek(0)
        output.write(header)
        for _raw_name, payload in encoded_items:
            output.write(payload)
        output.write(index)
