"""DenSDK engine DAF1/DAF2 (.dat) resource archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/DenSDK/ArcDAF.cs
- Specification: docs/formats/DAF1.md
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
    safe_zlib_decompress,
)
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

DAF1_MAGIC = b"DAF1"
DAF2_MAGIC = b"DAF2"
DAF1_HEADER_SIZE = 0x14
DAF2_HEADER_SIZE = 0x30
DAF1_ENTRY_HEADER_SIZE = 0x18
DAF2_ENTRY_HEADER_SIZE = 0x34
MAX_DAF_ENTRIES = 0x40000  # GARbro IsSaneCount upper bound
MAX_NAME_LENGTH = 1024
UINT32_MAX = 0xFFFFFFFF

_CACHE_KEY_INDEX = "daf1:index"

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp", "tim"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "flac", "opus", "m4a", "wma", "mid"})
_SCRIPT_EXTS = frozenset({"txt", "scr", "ks", "xml", "json", "csv", "ini", "lua", "bin"})


@dataclass(frozen=True)
class _DafRecord:
    name: str
    offset: int
    stored_size: int
    unpacked_size: int
    is_packed: bool


@dataclass(frozen=True)
class _DafIndex:
    variant: str
    records: list[_DafRecord]
    by_key: dict[tuple[str, int], _DafRecord]


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


def _decode_name(raw: bytes, idx: int) -> str:
    text = raw.split(b"\x00", 1)[0].decode("cp932", errors="replace").replace("\\", "/")
    if not text:
        raise CorruptArchiveError(f"DAF entry #{idx} has an empty filename")
    return text


def _validate_entry_placement(
    offset: int,
    size: int,
    data_start: int,
    file_size: int,
    label: str,
) -> None:
    if offset < 0 or size < 0 or offset > file_size or size > file_size - offset:
        raise CorruptArchiveError(
            f"DAF {label} extends beyond file "
            f"(offset={offset}, size={size}, file_size={file_size})"
        )
    if size > 0 and offset < data_start:
        raise CorruptArchiveError(
            f"DAF {label} overlaps header/index table "
            f"(offset={offset}, size={size}, data_start={data_start})"
        )


def _read_daf1_index(reader: BinaryReader) -> _DafIndex:
    file_size = reader.length
    if file_size < DAF1_HEADER_SIZE:
        raise CorruptArchiveError(f"DAF1 archive header truncated (size={file_size})")

    reader.seek(0)
    magic, index_offset, count, _reserved, data_offset = struct.unpack(
        "<4sIiII", reader.read_exact(DAF1_HEADER_SIZE)
    )
    if magic != DAF1_MAGIC:
        raise CorruptArchiveError(f"Invalid DAF1 magic: {magic!r}")
    if count <= 0 or count >= MAX_DAF_ENTRIES:
        raise CorruptArchiveError(f"Invalid DAF1 entry count: {count}")
    if index_offset < DAF1_HEADER_SIZE or index_offset >= file_size:
        raise CorruptArchiveError(
            f"DAF1 index_offset {index_offset} out of bounds (file_size={file_size})"
        )
    if data_offset <= index_offset or data_offset > file_size:
        raise CorruptArchiveError(
            f"DAF1 data_offset {data_offset} invalid "
            f"(index_offset={index_offset}, file_size={file_size})"
        )

    index_len = data_offset - index_offset
    reader.seek(index_offset)
    index_buf = reader.read_exact(index_len)

    records: list[_DafRecord] = []
    pos = 0
    for idx in range(count):
        if index_len - pos < DAF1_ENTRY_HEADER_SIZE + 1:
            raise CorruptArchiveError(f"DAF1 index truncated at entry #{idx}")
        entry_size, offset, size, unpacked_size, _unk, is_packed_raw = struct.unpack_from(
            "<IIIIII", index_buf, pos
        )
        if entry_size <= DAF1_ENTRY_HEADER_SIZE or entry_size > index_len - pos:
            raise CorruptArchiveError(
                f"DAF1 invalid entry_size {entry_size} at entry #{idx} "
                f"(remaining={index_len - pos})"
            )
        name_bytes = index_buf[pos + DAF1_ENTRY_HEADER_SIZE : pos + entry_size]
        name = _decode_name(name_bytes, idx)
        _validate_entry_placement(offset, size, data_offset, file_size, f"entry '{name}' (#{idx})")
        records.append(
            _DafRecord(
                name=name,
                offset=offset,
                stored_size=size,
                unpacked_size=unpacked_size,
                is_packed=(is_packed_raw != 0),
            )
        )
        pos += entry_size

    by_key = {(rec.name, rec.offset): rec for rec in records}
    return _DafIndex(variant="DAF1", records=records, by_key=by_key)


def _read_daf2_index(reader: BinaryReader) -> _DafIndex:
    file_size = reader.length
    if file_size < DAF2_HEADER_SIZE:
        raise CorruptArchiveError(f"DAF2 archive header truncated (size={file_size})")

    reader.seek(0)
    header = reader.read_exact(DAF2_HEADER_SIZE)
    if header[0:4] != DAF2_MAGIC:
        raise CorruptArchiveError(f"Invalid DAF2 magic: {header[0:4]!r}")

    key = (
        (header[0x20] << 24)
        | (header[0x25] << 16)
        | (header[0x2A] << 8)
        | header[0x2F]
    ) & UINT32_MAX

    count_raw = struct.unpack_from("<I", header, 0x08)[0] ^ key
    count = struct.unpack("<i", struct.pack("<I", count_raw))[0]
    if count <= 0 or count >= MAX_DAF_ENTRIES:
        raise CorruptArchiveError(f"Invalid DAF2 entry count: {count}")

    packed_size = struct.unpack_from("<I", header, 0x10)[0] ^ key
    unpacked_size = struct.unpack_from("<I", header, 0x14)[0] ^ key
    index_is_packed = struct.unpack_from("<i", header, 0x18)[0] == 1
    base_offset = struct.unpack_from("<I", header, 0x1C)[0] ^ key

    available = file_size - DAF2_HEADER_SIZE
    if index_is_packed:
        if packed_size > available:
            raise CorruptArchiveError(
                f"DAF2 packed index size {packed_size} exceeds file (available={available})"
            )
        if unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"DAF2 unpacked index size {unpacked_size} exceeds maximum allowed size "
                f"({DEFAULT_MAX_DECOMPRESS_SIZE})"
            )
        compressed = reader.read_exact(packed_size)
        max_out = max(unpacked_size, 1)
        index_buf = safe_zlib_decompress(compressed, max_size=max_out)
        if len(index_buf) != unpacked_size:
            raise CorruptArchiveError(
                f"DAF2 unpacked index size mismatch: expected {unpacked_size}, got {len(index_buf)}"
            )
        base_offset = DAF2_HEADER_SIZE + packed_size
        index_end = base_offset
    else:
        if unpacked_size > available:
            raise CorruptArchiveError(
                f"DAF2 index size {unpacked_size} exceeds file (available={available})"
            )
        index_buf = reader.read_exact(unpacked_size)
        index_end = DAF2_HEADER_SIZE + unpacked_size

    index_len = len(index_buf)
    records: list[_DafRecord] = []
    pos = 0
    for idx in range(count):
        if index_len - pos < DAF2_ENTRY_HEADER_SIZE + 1:
            raise CorruptArchiveError(f"DAF2 index truncated at entry #{idx}")
        entry_size = struct.unpack_from("<I", index_buf, pos)[0] ^ key
        if entry_size < DAF2_ENTRY_HEADER_SIZE or entry_size > index_len - pos:
            raise CorruptArchiveError(
                f"DAF2 invalid entry_size {entry_size} at entry #{idx} "
                f"(remaining={index_len - pos})"
            )
        rel_offset = struct.unpack_from("<I", index_buf, pos + 0x04)[0] ^ key
        offset = base_offset + rel_offset
        size = struct.unpack_from("<I", index_buf, pos + 0x08)[0] ^ key
        ent_unpacked_size = struct.unpack_from("<I", index_buf, pos + 0x0C)[0] ^ key
        is_packed_raw = struct.unpack_from("<i", index_buf, pos + 0x30)[0]

        name_bytes = index_buf[pos + DAF2_ENTRY_HEADER_SIZE : pos + entry_size]
        name = _decode_name(name_bytes, idx)
        _validate_entry_placement(offset, size, index_end, file_size, f"entry '{name}' (#{idx})")
        records.append(
            _DafRecord(
                name=name,
                offset=offset,
                stored_size=size,
                unpacked_size=ent_unpacked_size,
                is_packed=(is_packed_raw != 0),
            )
        )
        pos += entry_size

    by_key = {(rec.name, rec.offset): rec for rec in records}
    return _DafIndex(variant="DAF2", records=records, by_key=by_key)


def _read_index(reader: BinaryReader) -> _DafIndex:
    cached = reader.cache.get(_CACHE_KEY_INDEX)
    if cached is not None:
        return cached

    if reader.length < 4:
        raise CorruptArchiveError(f"DAF archive too small (size={reader.length})")
    reader.seek(0)
    magic = reader.read_exact(4)
    if magic == DAF1_MAGIC:
        parsed = _read_daf1_index(reader)
    elif magic == DAF2_MAGIC:
        parsed = _read_daf2_index(reader)
    else:
        raise CorruptArchiveError(f"Invalid DAF magic: {magic!r}")

    reader.cache[_CACHE_KEY_INDEX] = parsed
    return parsed


@register_format
class DenSdkDafFormat(NativeFormat):
    """DenSDK engine DAF1/DAF2 (.dat) archive decoder and DAF1 creator."""

    tag: ClassVar[str] = "DAF1"
    description: ClassVar[str] = "DenSDK resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("dat",)
    aliases: ClassVar[tuple[str, ...]] = ("DENSDK/DAF", "DAF")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Tightly probe for DAF1 or DAF2 magic and valid header/index structure."""
        if reader.length < DAF1_HEADER_SIZE:
            return False
        try:
            reader.seek(0)
            magic = reader.read_exact(4)
            if magic == DAF1_MAGIC:
                index_offset, count, _reserved, data_offset = struct.unpack(
                    "<IiII", reader.read_exact(DAF1_HEADER_SIZE - 4)
                )
                if count <= 0 or count >= MAX_DAF_ENTRIES:
                    return False
                if index_offset < DAF1_HEADER_SIZE or index_offset >= reader.length:
                    return False
                if data_offset <= index_offset or data_offset > reader.length:
                    return False
                reader.seek(index_offset)
                if data_offset - index_offset < DAF1_ENTRY_HEADER_SIZE + 1:
                    return False
                entry_size, offset, size, _unpacked, _unk, _packed = struct.unpack(
                    "<IIIIII", reader.read_exact(DAF1_ENTRY_HEADER_SIZE)
                )
                if entry_size <= DAF1_ENTRY_HEADER_SIZE or entry_size > data_offset - index_offset:
                    return False
                if offset > reader.length or size > reader.length - offset:
                    return False
                if size > 0 and offset < data_offset:
                    return False
                return True
            if magic == DAF2_MAGIC:
                if reader.length < DAF2_HEADER_SIZE:
                    return False
                reader.seek(0)
                header = reader.read_exact(DAF2_HEADER_SIZE)
                key = (
                    (header[0x20] << 24)
                    | (header[0x25] << 16)
                    | (header[0x2A] << 8)
                    | header[0x2F]
                ) & UINT32_MAX
                count_raw = struct.unpack_from("<I", header, 0x08)[0] ^ key
                count = struct.unpack("<i", struct.pack("<I", count_raw))[0]
                if count <= 0 or count >= MAX_DAF_ENTRIES:
                    return False
                packed_size = struct.unpack_from("<I", header, 0x10)[0] ^ key
                unpacked_size = struct.unpack_from("<I", header, 0x14)[0] ^ key
                index_is_packed = struct.unpack_from("<i", header, 0x18)[0] == 1
                available = reader.length - DAF2_HEADER_SIZE
                if index_is_packed:
                    if packed_size == 0 or packed_size > available:
                        return False
                    if unpacked_size == 0 or unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
                        return False
                else:
                    if unpacked_size < DAF2_ENTRY_HEADER_SIZE + 1 or unpacked_size > available:
                        return False
                return True
            return False
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the DAF1/DAF2 directory table and return archive metadata and entries."""
        index = _read_index(reader)
        entries = [
            Entry(
                name=rec.name,
                size=rec.unpacked_size if rec.is_packed else rec.stored_size,
                packed_size=rec.stored_size if rec.is_packed else None,
                offset=rec.offset,
                type=_detect_type(rec.name),
            )
            for rec in index.records
        ]
        info = ArchiveInfo(
            format=index.variant,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read and optionally zlib-decompress a DAF1/DAF2 entry."""
        index = _read_index(reader)
        rec = index.by_key.get((entry.name, entry.offset))
        if rec is not None:
            offset = rec.offset
            stored_size = rec.stored_size
            unpacked_size = rec.unpacked_size
            is_packed = rec.is_packed
        else:
            is_packed = entry.packed_size is not None
            offset = entry.offset
            stored_size = entry.packed_size if is_packed else entry.size
            unpacked_size = entry.size

        if stored_size < 0 or offset < 0 or offset > reader.length or stored_size > reader.length - offset:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond DAF archive bounds "
                f"(offset={offset}, size={stored_size}, file_size={reader.length})"
            )
        if stored_size == 0:
            if is_packed and unpacked_size > 0:
                raise CorruptArchiveError(
                    f"Packed entry '{entry.name}' has zero stored size but unpacked_size={unpacked_size}"
                )
            return b""

        reader.seek(offset)
        raw = reader.read_exact(stored_size)
        if not is_packed:
            return raw

        if unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"DAF entry '{entry.name}' unpacked_size {unpacked_size} exceeds maximum "
                f"allowed size ({DEFAULT_MAX_DECOMPRESS_SIZE})"
            )
        max_out = max(unpacked_size, 1) if unpacked_size == 0 else unpacked_size
        decompressed = safe_zlib_decompress(raw, max_size=max_out)
        if unpacked_size > 0 and len(decompressed) != unpacked_size:
            raise CorruptArchiveError(
                f"DAF unpacked size mismatch for entry '{entry.name}': "
                f"expected {unpacked_size}, got {len(decompressed)}"
            )
        return decompressed

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new uncompressed DAF1 archive."""
        count = len(files)
        if count <= 0 or count >= MAX_DAF_ENTRIES:
            raise ValueError(
                f"DAF1 entry count must be between 1 and {MAX_DAF_ENTRIES - 1}"
            )

        encoded_items: list[tuple[bytes, bytes]] = []
        index_size = 0
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name or "\x00" in clean_name:
                raise ValueError(f"Invalid DAF1 entry name: {clean_name!r}")
            try:
                raw_name = clean_name.encode("cp932")
            except UnicodeEncodeError as exc:
                raise ValueError(
                    f"DAF1 entry name is not encodable as cp932: {clean_name!r}"
                ) from exc
            if len(raw_name) > MAX_NAME_LENGTH:
                raise ValueError(
                    f"DAF1 entry name exceeds {MAX_NAME_LENGTH} bytes when encoded as cp932: {clean_name!r}"
                )

            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > UINT32_MAX:
                raise ValueError(f"DAF1 entry '{clean_name}' exceeds uint32 size limit")

            index_size += DAF1_ENTRY_HEADER_SIZE + len(raw_name) + 1
            encoded_items.append((raw_name, payload))

        data_offset = DAF1_HEADER_SIZE + index_size
        if data_offset > UINT32_MAX:
            raise ValueError("DAF1 archive header/index exceeds uint32 offset limit")

        index = bytearray()
        cursor = data_offset
        for raw_name, payload in encoded_items:
            size = len(payload)
            if cursor > UINT32_MAX or size > UINT32_MAX - cursor:
                raise ValueError("DAF1 archive exceeds uint32 offset limit")
            entry_size = DAF1_ENTRY_HEADER_SIZE + len(raw_name) + 1
            index.extend(
                struct.pack("<IIIIII", entry_size, cursor, size, size, 0, 0)
            )
            index.extend(raw_name)
            index.append(0)
            cursor += size

        output.seek(0)
        output.write(
            struct.pack("<4sIiII", DAF1_MAGIC, DAF1_HEADER_SIZE, count, 0, data_offset)
        )
        output.write(index)
        for _raw_name, payload in encoded_items:
            output.write(payload)
