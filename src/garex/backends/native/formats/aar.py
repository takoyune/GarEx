"""AliceSoft System engine AAR (.red) resource archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/AliceSoft/ArcAAR.cs
- Specification: docs/formats/AAR.md
"""

from __future__ import annotations

import struct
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

AAR_MAGIC = b"AAR\x00"
ZLB_MAGIC = b"ZLB\x00"
HEADER_SIZE = 0x0C
ENTRY_META_SIZE = 0x0C
ZLB_HEADER_SIZE = 0x10
MAX_AAR_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)
MAX_NAME_LENGTH = 1024
UINT32_MAX = 0xFFFFFFFF

_CACHE_KEY_INDEX = "aar:index"

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp", "qnt", "ajp", "pms", "vsp"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "flac", "opus", "m4a", "wma", "mid"})
_SCRIPT_EXTS = frozenset({"txt", "scr", "ks", "xml", "json", "csv", "ini", "lua", "dcf", "ain", "sco"})


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


def _read_header(reader: BinaryReader) -> int:
    """Read and validate the 12-byte AAR header, returning entry count."""
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"AAR archive header truncated (size={file_size})")

    reader.seek(0)
    magic, _version, count = struct.unpack("<4sIi", reader.read_exact(HEADER_SIZE))
    if magic != AAR_MAGIC:
        raise CorruptArchiveError(f"Invalid AAR magic: {magic!r}")
    if count <= 0 or count >= MAX_AAR_ENTRIES:
        raise CorruptArchiveError(f"Invalid AAR entry count: {count}")
    if HEADER_SIZE + count * (ENTRY_META_SIZE + 1) > file_size:
        raise CorruptArchiveError(
            f"AAR index minimum size exceeds file length (count={count}, file_size={file_size})"
        )
    return count


def _validate_entry_placement(
    offset: int,
    size: int,
    index_end: int,
    file_size: int,
    label: str,
) -> None:
    """Validate entry offset and size against file and index table boundaries."""
    if offset < 0 or size < 0 or offset > file_size or size > file_size - offset:
        raise CorruptArchiveError(
            f"AAR {label} extends beyond file "
            f"(offset={offset}, size={size}, file_size={file_size})"
        )
    if size > 0 and offset < index_end:
        raise CorruptArchiveError(
            f"AAR {label} overlaps header/index table "
            f"(offset={offset}, size={size}, index_end={index_end})"
        )


def _read_index(reader: BinaryReader) -> list[tuple[int, int, bool, str]]:
    """Parse and validate the AAR directory index, caching metadata on ``reader.cache``."""
    cached = reader.cache.get(_CACHE_KEY_INDEX)
    if cached is not None:
        return cached

    file_size = reader.length
    count = _read_header(reader)

    reader.seek(HEADER_SIZE)
    records: list[tuple[int, int, bool, str]] = []
    for idx in range(count):
        if reader.remaining() < ENTRY_META_SIZE + 1:
            raise CorruptArchiveError(f"AAR index truncated at entry #{idx}")
        offset, size, flags = struct.unpack("<IIi", reader.read_exact(ENTRY_META_SIZE))
        is_packed = flags != 1
        raw_name = reader.read_cstring(encoding="cp932", max_length=MAX_NAME_LENGTH)
        name = raw_name.replace("\\", "/")
        if not name:
            raise CorruptArchiveError(f"AAR entry #{idx} has an empty filename")
        records.append((offset, size, is_packed, name))

    index_end = reader.tell()
    for idx, (offset, size, _is_packed, name) in enumerate(records):
        _validate_entry_placement(
            offset,
            size,
            index_end,
            file_size,
            f"entry '{name}' (#{idx})",
        )

    reader.cache[_CACHE_KEY_INDEX] = records
    return records


@register_format
class AliceSoftAarFormat(NativeFormat):
    """AliceSoft System engine AAR (.red) archive decoder and creator."""

    tag: ClassVar[str] = "AAR"
    description: ClassVar[str] = "AliceSoft System engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("red",)
    aliases: ClassVar[tuple[str, ...]] = ("ALICESOFT/AAR",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for AAR\\0 magic, sane count, and valid first directory record."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            _read_header(reader)
            reader.seek(HEADER_SIZE)
            if reader.remaining() < ENTRY_META_SIZE + 1:
                return False
            offset, size, _flags = struct.unpack("<IIi", reader.read_exact(ENTRY_META_SIZE))
            name = reader.read_cstring(encoding="cp932", max_length=MAX_NAME_LENGTH)
            if not name:
                return False
            index_min_end = reader.tell()
            if offset > reader.length or size > reader.length - offset:
                return False
            if size > 0 and offset < index_min_end:
                return False
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the AAR directory table and return archive metadata and entries."""
        records = _read_index(reader)
        entries = [
            Entry(
                name=name,
                size=size,
                packed_size=size if is_packed else None,
                offset=offset,
                type=_detect_type(name),
            )
            for offset, size, is_packed, name in records
        ]

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read and optionally ZLB-decompress an AAR entry with strict bounds checks."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")
        if entry.size == 0:
            return b""
        if (
            entry.offset < HEADER_SIZE
            or entry.offset > reader.length
            or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond AAR archive bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )

        reader.seek(entry.offset)
        if entry.size >= 4:
            sig = reader.peek(4)
            if sig == ZLB_MAGIC:
                return self._read_zlb_entry(reader, entry)

        return reader.read_exact(entry.size)

    def _read_zlb_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Decompress an AliceSoft ZLB\\0 container using entry-relative header offsets."""
        if entry.size < ZLB_HEADER_SIZE:
            raise CorruptArchiveError(
                f"ZLB header truncated for entry '{entry.name}' (size={entry.size})"
            )

        _magic, _version, unpacked_size, packed_size = struct.unpack(
            "<4sIII", reader.read_exact(ZLB_HEADER_SIZE)
        )
        if packed_size > entry.size - ZLB_HEADER_SIZE:
            raise CorruptArchiveError(
                f"ZLB packed_size {packed_size} exceeds entry payload for '{entry.name}' "
                f"(available={entry.size - ZLB_HEADER_SIZE})"
            )
        if unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"ZLB unpacked_size {unpacked_size} exceeds maximum allowed size "
                f"({DEFAULT_MAX_DECOMPRESS_SIZE}) for '{entry.name}'"
            )

        compressed = reader.read_exact(packed_size)
        max_out = max(unpacked_size, 1) if unpacked_size == 0 else unpacked_size
        decompressed = safe_zlib_decompress(compressed, max_size=max_out)
        if len(decompressed) != unpacked_size:
            raise CorruptArchiveError(
                f"ZLB unpacked size mismatch for entry '{entry.name}': "
                f"expected {unpacked_size}, got {len(decompressed)}"
            )
        return decompressed

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new uncompressed AAR archive (flags=1 for raw entries)."""
        count = len(files)
        if count <= 0 or count >= MAX_AAR_ENTRIES:
            raise ValueError(
                f"AAR entry count must be between 1 and {MAX_AAR_ENTRIES - 1}"
            )

        encoded_items: list[tuple[bytes, bytes]] = []
        index_size = 0
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name or "\x00" in clean_name:
                raise ValueError(f"Invalid AAR entry name: {clean_name!r}")
            try:
                raw_name = clean_name.encode("cp932")
            except UnicodeEncodeError as exc:
                raise ValueError(
                    f"AAR entry name is not encodable as cp932: {clean_name!r}"
                ) from exc
            if len(raw_name) > MAX_NAME_LENGTH:
                raise ValueError(
                    f"AAR entry name exceeds {MAX_NAME_LENGTH} bytes when encoded as cp932: {clean_name!r}"
                )

            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > UINT32_MAX:
                raise ValueError(f"AAR entry '{clean_name}' exceeds uint32 size limit")

            index_size += ENTRY_META_SIZE + len(raw_name) + 1
            encoded_items.append((raw_name, payload))

        data_start = HEADER_SIZE + index_size
        if data_start > UINT32_MAX:
            raise ValueError("AAR archive header/index exceeds uint32 offset limit")

        index = bytearray()
        cursor = data_start
        for raw_name, payload in encoded_items:
            size = len(payload)
            if cursor > UINT32_MAX or size > UINT32_MAX - cursor:
                raise ValueError("AAR archive exceeds uint32 offset limit")
            index.extend(struct.pack("<IIi", cursor, size, 1))
            index.extend(raw_name)
            index.append(0)
            cursor += size

        output.seek(0)
        output.write(struct.pack("<4sIi", AAR_MAGIC, 0, count))
        output.write(index)
        for _raw_name, payload in encoded_items:
            output.write(payload)
