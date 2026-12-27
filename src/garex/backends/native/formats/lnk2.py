"""Ail DAT/LNK2 resource archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Ail/ArcLNK2.cs
- Base format: https://github.com/morkt/GARbro/blob/master/ArcFormats/Ail/ArcAil.cs
- Specification: docs/formats/DAT_LNK2.md
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE, BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

LNK2_MAGIC = b"LNK2"
HEADER_SIZE = 8
MAX_LNK2_SLOTS = 0x40000  # 262,144 slots (IsSaneCount upper bound)
MAX_TRAILING_SLACK = 0x80000  # 512 KiB (upstream DatOpener.ReadIndex check)
UINT32_MAX = 0xFFFFFFFF

_CACHE_KEY_META = "lnk2:meta"

_PREFIX_OGG = b"\x00\x00\x00\x00"
_PREFIX_RAW = b"\x00\x00\x00\x01\x00\x00"


@dataclass(frozen=True)
class _Lnk2EntryMeta:
    name: str
    offset: int
    size: int
    unpacked_size: int
    is_packed: bool
    file_type: str


def _lzss_unpack(data: bytes, unpacked_size: int) -> bytes:
    """Decompress Ail's reversed-control-bit LZSS variant with strict bounds.

    Differences from standard Okumura LZSS:
    - Ring buffer of 0x1000 bytes is filled with 0x20 up to 0xFEE (0x00 thereafter).
    - Control bit 0 indicates a literal byte; control bit 1 indicates a back-reference.
    """
    if unpacked_size < 0 or unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
        raise CorruptArchiveError(
            f"DAT/LNK2 declared unpacked size ({unpacked_size}) exceeds "
            f"maximum allowed ({DEFAULT_MAX_DECOMPRESS_SIZE})"
        )
    if unpacked_size == 0:
        return b""

    frame_pos = 0xFEE
    frame = bytearray(0x1000)
    frame[:frame_pos] = b"\x20" * frame_pos

    out = bytearray()
    in_pos = 0
    in_len = len(data)
    ctl = 0

    while len(out) < unpacked_size:
        ctl >>= 1
        if (ctl & 0x100) == 0:
            if in_pos >= in_len:
                break
            ctl = data[in_pos] | 0xFF00
            in_pos += 1
        if (ctl & 1) == 0:
            if in_pos >= in_len:
                break
            v = data[in_pos]
            in_pos += 1
            out.append(v)
            frame[frame_pos] = v
            frame_pos = (frame_pos + 1) & 0xFFF
        else:
            if in_pos + 1 >= in_len:
                break
            offset = data[in_pos]
            count_byte = data[in_pos + 1]
            in_pos += 2
            offset |= (count_byte & 0xF0) << 4
            count = (count_byte & 0x0F) + 3
            for _ in range(count):
                if len(out) >= unpacked_size:
                    break
                v = frame[offset]
                offset = (offset + 1) & 0xFFF
                frame[frame_pos] = v
                frame_pos = (frame_pos + 1) & 0xFFF
                out.append(v)

    return bytes(out)


def _detect_type_and_ext(name: str, sig_bytes: bytes) -> tuple[str, str]:
    """Detect entry type and optional extension from the first 4 payload bytes."""
    if len(sig_bytes) < 4:
        return name, "unknown"
    sig_u32 = struct.unpack_from("<I", sig_bytes, 0)[0]
    if sig_u32 == 0:
        return name, "unknown"
    if sig_u32 == 0xBA010000:
        return f"{name}.mpg", "video"
    if sig_bytes.startswith(b"OggS"):
        return f"{name}.ogg", "audio"
    if sig_bytes.startswith(b"RIFF"):
        return f"{name}.wav", "audio"
    if sig_bytes.startswith(b"\x89PNG"):
        return f"{name}.png", "image"
    if sig_bytes.startswith(b"BM"):
        return f"{name}.bmp", "image"
    if sig_bytes.startswith(b"\xff\xd8\xff"):
        return f"{name}.jpg", "image"
    if sig_bytes.startswith(b"GIF8"):
        return f"{name}.gif", "image"
    if sig_bytes.startswith(b"fLaC"):
        return f"{name}.flac", "audio"
    if sig_bytes.startswith(b"DDS "):
        return f"{name}.dds", "image"
    return name, "unknown"


def _read_header(reader: BinaryReader) -> tuple[int, int]:
    """Read and validate the LNK2 header, returning (slot_count, data_offset)."""
    file_size = reader.length
    if file_size < HEADER_SIZE + 4:
        raise CorruptArchiveError(f"DAT/LNK2 archive header truncated (size={file_size})")

    reader.seek(0)
    magic = reader.read_exact(4)
    if magic != LNK2_MAGIC:
        raise CorruptArchiveError(f"Invalid DAT/LNK2 signature: {magic!r}")

    pair_count = reader.read_i32_le()
    if pair_count <= 0 or pair_count >= MAX_LNK2_SLOTS // 2:
        raise CorruptArchiveError(f"Invalid DAT/LNK2 pair count: {pair_count}")

    slot_count = pair_count * 2
    data_offset = HEADER_SIZE + slot_count * 4
    if data_offset >= file_size:
        raise CorruptArchiveError(
            f"DAT/LNK2 index extends past EOF "
            f"(slot_count={slot_count}, data_offset={data_offset}, file_size={file_size})"
        )
    return slot_count, data_offset


def _parse_index(
    reader: BinaryReader,
    base_name: str,
) -> tuple[list[_Lnk2EntryMeta], dict[tuple[str, int], _Lnk2EntryMeta]]:
    """Parse and validate the DAT/LNK2 directory table, caching on ``reader.cache``."""
    cached = reader.cache.get(_CACHE_KEY_META)
    if cached is not None:
        return cached

    file_size = reader.length
    slot_count, data_offset = _read_header(reader)

    reader.seek(HEADER_SIZE)
    raw_sizes = reader.read_exact(slot_count * 4)

    raw_entries: list[tuple[str, int, int]] = []
    cursor = data_offset
    for idx in range(slot_count):
        size = struct.unpack_from("<I", raw_sizes, idx * 4)[0]
        if size == 0 or size == UINT32_MAX:
            continue
        if cursor > file_size or size > file_size - cursor:
            raise CorruptArchiveError(
                f"DAT/LNK2 slot #{idx} extends beyond file bounds "
                f"(offset={cursor}, size={size}, file_size={file_size})"
            )
        raw_entries.append((f"{base_name}#{idx:05d}", cursor, size))
        cursor += size

    if not raw_entries:
        raise CorruptArchiveError("DAT/LNK2 archive contains no valid entries")

    if (file_size - cursor) > MAX_TRAILING_SLACK:
        raise CorruptArchiveError(
            f"DAT/LNK2 archive has excessive trailing data "
            f"(trailing={file_size - cursor}, max={MAX_TRAILING_SLACK})"
        )

    records: list[_Lnk2EntryMeta] = []
    meta_map: dict[tuple[str, int], _Lnk2EntryMeta] = {}

    for name, offset, size in raw_entries:
        extra = 6
        is_packed = False
        unpacked_size = size
        payload_offset = offset
        payload_size = size
        file_type = "unknown"

        if extra <= size:
            reader.seek(offset)
            hdr = reader.read_exact(min(8, size))
            sig = struct.unpack_from("<I", hdr, 0)[0]
            if (sig & 0xFFFF) == 1:
                is_packed = True
                unpacked_size = struct.unpack_from("<I", hdr, 2)[0]
                if unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
                    raise CorruptArchiveError(
                        f"DAT/LNK2 entry '{name}' declared unpacked size ({unpacked_size}) "
                        f"exceeds maximum allowed ({DEFAULT_MAX_DECOMPRESS_SIZE})"
                    )
            elif sig == 0 or (len(hdr) >= 8 and hdr[4:8] == b"OggS"):
                extra = 4

            payload_offset = offset + extra
            payload_size = size - extra
            if not is_packed:
                unpacked_size = payload_size

            if payload_size > 0:
                reader.seek(payload_offset)
                if is_packed:
                    preview = reader.read_exact(min(16, payload_size))
                    sig_bytes = _lzss_unpack(preview, min(4, unpacked_size))
                else:
                    sig_bytes = reader.read_exact(min(4, payload_size))
                name, file_type = _detect_type_and_ext(name, sig_bytes)

        meta = _Lnk2EntryMeta(
            name=name,
            offset=payload_offset,
            size=payload_size,
            unpacked_size=unpacked_size,
            is_packed=is_packed,
            file_type=file_type,
        )
        records.append(meta)
        meta_map[(meta.name, meta.offset)] = meta

    result = (records, meta_map)
    reader.cache[_CACHE_KEY_META] = result
    return result


@register_format
class AilLnk2Format(NativeFormat):
    """Ail DAT/LNK2 resource archive decoder and creator."""

    tag: ClassVar[str] = "DAT/LNK2"
    description: ClassVar[str] = "Ail resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("dat",)
    aliases: ClassVar[tuple[str, ...]] = ()
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for LNK2 signature, sane slot count, and valid index bounds."""
        if reader.length < HEADER_SIZE + 4:
            return False
        try:
            base_name = Path(reader.name).stem if reader.name else "archive"
            _parse_index(reader, base_name)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the DAT/LNK2 directory table and return archive metadata and entries."""
        base_name = path.stem or (Path(reader.name).stem if reader.name else "archive")
        records, _meta_map = _parse_index(reader, base_name)
        entries = [
            Entry(
                name=meta.name,
                size=meta.unpacked_size if meta.is_packed else meta.size,
                packed_size=meta.size if meta.is_packed else None,
                offset=meta.offset,
                type=meta.file_type,
            )
            for meta in records
        ]
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read and optionally LZSS-decompress a DAT/LNK2 entry."""
        base_name = Path(reader.name).stem if reader.name else "archive"
        _records, meta_map = _parse_index(reader, base_name)
        meta = meta_map.get((entry.name, entry.offset))
        if meta is None:
            raise CorruptArchiveError(
                f"DAT/LNK2 entry metadata not found for '{entry.name}' at offset {entry.offset}"
            )

        if meta.offset < 0 or meta.offset > reader.length or meta.size > reader.length - meta.offset:
            raise CorruptArchiveError(
                f"DAT/LNK2 entry '{meta.name}' extends beyond archive bounds "
                f"(offset={meta.offset}, size={meta.size}, file_size={reader.length})"
            )

        if meta.size == 0:
            return b""

        reader.seek(meta.offset)
        raw = reader.read_exact(meta.size)
        if meta.is_packed:
            return _lzss_unpack(raw, meta.unpacked_size)
        return raw

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create an uncompressed DAT/LNK2 archive.

        Because DAT/LNK2 stores no filenames, entries are placed in input order
        and recovered as ``{archive_stem}#{i:05d}`` slots.
        """
        count = len(files)
        if count <= 0 or count >= MAX_LNK2_SLOTS:
            raise ValueError(f"DAT/LNK2 entry count must be between 1 and {MAX_LNK2_SLOTS - 1}")

        pair_count = (count + 1) // 2
        slot_count = pair_count * 2
        if slot_count >= MAX_LNK2_SLOTS:
            raise ValueError(f"DAT/LNK2 padded slot count exceeds {MAX_LNK2_SLOTS - 1}")

        chunks: list[bytes] = []
        sizes: list[int] = []
        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            prefix = _PREFIX_OGG if payload.startswith(b"OggS") else _PREFIX_RAW
            chunk = prefix + payload
            if len(chunk) >= UINT32_MAX:
                raise ValueError(f"DAT/LNK2 entry '{rel_path}' exceeds uint32 size limit")
            chunks.append(chunk)
            sizes.append(len(chunk))

        while len(sizes) < slot_count:
            sizes.append(0)

        header = struct.pack("<4si", LNK2_MAGIC, pair_count)
        index = struct.pack(f"<{slot_count}I", *sizes)

        output.seek(0)
        output.write(header)
        output.write(index)
        for chunk in chunks:
            output.write(chunk)
