"""BELL-DA DAT/BLD resource archive decoder and creator (Pure Python).

References:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/BellDa/ArcDAT.cs
- Inherited decompression: https://github.com/morkt/GARbro/blob/master/ArcFormats/Maika/ArcMK2.cs
- Specification: docs/formats/DAT_BLD.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE, BinaryReader
from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

BLD_MAGIC = b"BLD0"
VALID_VERSIONS = frozenset({"0", "1", "12", "3"})
HEADER_SIZE = 0x10
ENTRY_RECORD_SIZE = 0x10
NAME_FIELD_SIZE = 0x0C
MAX_BLD_ENTRIES = 0x7FFF  # signed int16 positive max (32,767)
UINT32_MAX = 0xFFFFFFFF

_DEFAULT_SCRAMBLED_SIZE = 14
_DEFAULT_SCRAMBLE_MAP: tuple[tuple[int, int], ...] = ((7, 11), (9, 12))
_WRAPPER_MAGICS = (b"C1", b"D1", b"E1", b"F1")

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp", "grp", "cg"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "flac", "opus", "m4a", "wma", "mid", "wv5"})
_SCRIPT_EXTS = frozenset({"txt", "scr", "ks", "xml", "json", "csv", "ini", "lua", "scn"})


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


def _read_header(reader: BinaryReader) -> tuple[str, int, int, int]:
    """Read and validate the BLD header, returning (version, count, index_offset, index_end)."""
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"DAT/BLD archive header truncated (size={file_size})")

    reader.seek(0)
    magic = reader.read_exact(4)
    if magic != BLD_MAGIC:
        raise CorruptArchiveError(f"Invalid DAT/BLD signature: {magic!r}")

    raw_version = reader.read_exact(4).split(b"\x00", 1)[0]
    version = raw_version.decode("ascii", errors="ignore").rstrip("\x1a")
    if version not in VALID_VERSIONS:
        raise CorruptArchiveError(f"Unsupported DAT/BLD version: {version!r}")

    count = reader.read_i16_le()
    if count <= 0 or count > MAX_BLD_ENTRIES:
        raise CorruptArchiveError(f"Invalid DAT/BLD entry count: {count}")

    index_offset = reader.read_u32_le()
    if index_offset < HEADER_SIZE or index_offset >= file_size:
        raise CorruptArchiveError(
            f"Invalid DAT/BLD index offset: {index_offset} (file_size={file_size})"
        )

    index_end = index_offset + count * ENTRY_RECORD_SIZE
    if index_end > file_size:
        raise CorruptArchiveError(
            f"DAT/BLD index table exceeds file bounds "
            f"(count={count}, index_offset={index_offset}, index_end={index_end}, file_size={file_size})"
        )
    return version, count, index_offset, index_end


def _parse_entry_record(
    raw_record: bytes,
    idx: int,
    data_offset: int,
    index_offset: int,
    index_end: int,
    file_size: int,
) -> Entry:
    raw_name = raw_record[:NAME_FIELD_SIZE].split(b"\x00", 1)[0]
    if not raw_name:
        raise CorruptArchiveError(f"DAT/BLD entry #{idx} has an empty filename")
    name = raw_name.decode("cp932", errors="replace")
    if not name.strip():
        raise CorruptArchiveError(f"DAT/BLD entry #{idx} has a blank filename")

    size = struct.unpack_from("<I", raw_record, NAME_FIELD_SIZE)[0]
    if data_offset < HEADER_SIZE or data_offset > file_size or size > file_size - data_offset:
        raise CorruptArchiveError(
            f"DAT/BLD entry '{name}' (#{idx}) extends beyond file bounds "
            f"(offset={data_offset}, size={size}, file_size={file_size})"
        )
    data_end = data_offset + size
    if size > 0 and data_offset < index_end and data_end > index_offset:
        raise CorruptArchiveError(
            f"DAT/BLD entry '{name}' (#{idx}) overlaps index table "
            f"(offset={data_offset}, size={size}, index_offset={index_offset}, index_end={index_end})"
        )

    return Entry(
        name=name,
        size=size,
        offset=data_offset,
        type=_detect_type(name),
    )


def _bpr_decompress(
    data: bytes,
    rle_code: int,
    max_size: int = DEFAULT_MAX_DECOMPRESS_SIZE,
) -> bytes:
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
            raise CorruptArchiveError("Truncated BPR chunk count")
        count = struct.unpack_from("<i", data, pos)[0]
        pos += 4
        if count < 0:
            raise CorruptArchiveError(f"Invalid negative BPR chunk count: {count}")
        if len(out) + count > max_size:
            raise CorruptArchiveError(
                f"Decompressed BPR payload exceeds maximum allowed size ({max_size} bytes)"
            )
        if ctl == rle_code:
            if pos >= length:
                raise CorruptArchiveError("Truncated BPR RLE value byte")
            val = data[pos]
            pos += 1
            out.extend(bytes([val]) * count)
        else:
            if pos + count > length:
                raise CorruptArchiveError("Truncated BPR literal chunk")
            out.extend(data[pos : pos + count])
            pos += count
    return bytes(out)


def _maybe_decompress_mk2(raw: bytes) -> bytes:
    """Apply inherited Mk2Opener C1/D1/E1/F1 LZSS (+ optional BPR01/BPR02) decompression."""
    if len(raw) < 10 or raw[:2] not in _WRAPPER_MAGICS:
        return raw

    packed_size = struct.unpack_from("<I", raw, 2)[0]
    if packed_size < _DEFAULT_SCRAMBLED_SIZE or packed_size > len(raw) - 10:
        return raw

    payload = bytearray(raw[10 : 10 + packed_size])
    if raw[:2] == b"E1":
        for a, b in _DEFAULT_SCRAMBLE_MAP:
            payload[a], payload[b] = payload[b], payload[a]

    unpacked = decompress_lzss(
        bytes(payload),
        frame_size=0x1000,
        frame_init_pos=0xFEE,
        frame_fill=0,
        max_size=DEFAULT_MAX_DECOMPRESS_SIZE,
    )
    if unpacked.startswith(b"BPR02"):
        return _bpr_decompress(unpacked[5:], rle_code=3, max_size=DEFAULT_MAX_DECOMPRESS_SIZE)
    if unpacked.startswith(b"BPR01"):
        return _bpr_decompress(unpacked[5:], rle_code=1, max_size=DEFAULT_MAX_DECOMPRESS_SIZE)
    return unpacked


@register_format
class BellDaBldFormat(NativeFormat):
    """BELL-DA resource archive (.dat / .bld) decoder and creator."""

    tag: ClassVar[str] = "DAT/BLD"
    description: ClassVar[str] = "BELL-DA resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("dat", "bld")
    aliases: ClassVar[tuple[str, ...]] = ()
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for BLD0 magic, valid version, sane count, index bounds, and valid first entry."""
        if reader.length < HEADER_SIZE + ENTRY_RECORD_SIZE:
            return False
        try:
            _version, _count, index_offset, index_end = _read_header(reader)
            reader.seek(index_offset)
            first_record = reader.read_exact(ENTRY_RECORD_SIZE)
            _parse_entry_record(first_record, 0, HEADER_SIZE, index_offset, index_end, reader.length)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the DAT/BLD directory index and return archive metadata and entries."""
        _version, count, index_offset, index_end = _read_header(reader)
        reader.seek(index_offset)
        index_bytes = reader.read_exact(count * ENTRY_RECORD_SIZE)

        entries: list[Entry] = []
        data_offset = HEADER_SIZE
        for idx in range(count):
            start = idx * ENTRY_RECORD_SIZE
            entry = _parse_entry_record(
                index_bytes[start : start + ENTRY_RECORD_SIZE],
                idx,
                data_offset,
                index_offset,
                index_end,
                reader.length,
            )
            entries.append(entry)
            data_offset += entry.size

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read and optionally decompress an entry using inherited Mk2Opener logic."""
        if entry.offset < 0 or entry.size < 0:
            raise CorruptArchiveError(
                f"Invalid negative offset/size for DAT/BLD entry '{entry.name}'"
            )
        if entry.size == 0:
            return b""
        if entry.offset > reader.length or entry.size > reader.length - entry.offset:
            raise CorruptArchiveError(
                f"DAT/BLD entry '{entry.name}' extends beyond archive bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )

        reader.seek(entry.offset)
        raw = reader.read_exact(entry.size)
        return _maybe_decompress_mk2(raw)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new uncompressed BELL-DA DAT/BLD archive."""
        count = len(files)
        if count <= 0 or count > MAX_BLD_ENTRIES:
            raise ValueError(f"DAT/BLD entry count must be between 1 and {MAX_BLD_ENTRIES}")

        encoded_items: list[tuple[bytes, bytes]] = []
        total_data_size = 0
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name.strip() or "\x00" in clean_name:
                raise ValueError(f"Invalid DAT/BLD entry name: {clean_name!r}")
            raw_name = clean_name.encode("cp932")
            if len(raw_name) > NAME_FIELD_SIZE:
                raise ValueError(
                    f"DAT/BLD entry name exceeds {NAME_FIELD_SIZE} bytes in CP932: {clean_name!r}"
                )

            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > UINT32_MAX:
                raise ValueError(f"DAT/BLD entry '{clean_name}' exceeds uint32 size limit")
            total_data_size += len(payload)
            encoded_items.append((raw_name, payload))

        index_offset = HEADER_SIZE + total_data_size
        if index_offset > UINT32_MAX:
            raise ValueError("DAT/BLD archive data exceeds uint32 index_offset limit")

        header = bytearray(HEADER_SIZE)
        header[0:4] = BLD_MAGIC
        header[4:8] = b"0\x1a\x1a\x1a"
        struct.pack_into("<hI", header, 0x08, count, index_offset)

        index = bytearray(count * ENTRY_RECORD_SIZE)
        for idx, (raw_name, payload) in enumerate(encoded_items):
            base = idx * ENTRY_RECORD_SIZE
            index[base : base + len(raw_name)] = raw_name
            struct.pack_into("<I", index, base + NAME_FIELD_SIZE, len(payload))

        output.seek(0)
        output.write(header)
        for _raw_name, payload in encoded_items:
            output.write(payload)
        output.write(index)
