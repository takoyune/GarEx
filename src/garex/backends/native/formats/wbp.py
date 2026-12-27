"""Wild Bug's engine WBP (.wbp) resource archive implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/WildBug/ArcWBP.cs
- Specification: docs/formats/WBP.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

WBP_MAGIC_PREFIX = b"ARCFORM"
WBP_MAGIC_SUFFIX = b" WBUG "
HEADER_SIZE = 0x20
V3_ENTRY_HEADER_SIZE = 0x14
V4_DIR_TABLE_OFFSET = 0x24
V4_RES_TABLE_OFFSET = 0x424
V4_TABLE_SIZE = 0x400
V4_MIN_HEADER_SIZE = 0x824
MAX_WBP_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)
MAX_NAME_LENGTH = 255
MAX_UINT32 = 0xFFFFFFFF

_HEADER_STRUCT = struct.Struct("<7sB6s2siIII")
_V3_ENTRY_STRUCT = struct.Struct("<IIBB10s")
_V4_DIR_STRUCT = struct.Struct("<BBH")
_V4_RES_STRUCT = struct.Struct("<BBHII8s")
_V4_PTR_TABLE_STRUCT = struct.Struct("<256I")

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "gif", "webp", "wpf", "wpg"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "mid", "midi", "wma", "flac", "wv"})
_SCRIPT_EXTS = frozenset({"txt", "scr", "ini", "ks", "mes", "cfg", "wpb"})


def _detect_type(name: str) -> str:
    """Infer entry type from filename extension."""
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "data"


def _normalize_name(name: str) -> str:
    """Normalize archive path separators to POSIX forward slashes."""
    return name.replace("\\", "/")


def _check_entry_bounds(name: str, offset: int, size: int, file_size: int) -> None:
    """Verify that an entry payload lies strictly inside the archive file."""
    if offset < 0 or size < 0 or offset > file_size or size > file_size - offset:
        raise CorruptArchiveError(
            f"WBP entry '{name}' out of bounds "
            f"(offset={offset}, size={size}, file_size={file_size})"
        )


def _read_header(reader: BinaryReader) -> tuple[int, int, int, int, int]:
    """Read and validate the common 0x20-byte WBP header.

    Returns ``(version, count, index_offset, index_size, data_offset)``.
    """
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"WBP archive header truncated (size={file_size})")

    reader.seek(0)
    prefix, ver_byte, suffix, _reserved, count, index_offset, index_size, data_offset = (
        _HEADER_STRUCT.unpack(reader.read_exact(HEADER_SIZE))
    )
    if prefix != WBP_MAGIC_PREFIX or suffix != WBP_MAGIC_SUFFIX:
        raise CorruptArchiveError(f"Invalid WBP magic: {prefix!r} / {suffix!r}")

    version = ver_byte - ord("0")
    if version < 2 or version > 4:
        raise CorruptArchiveError(f"Unsupported WBP version byte: {ver_byte!r}")

    if count <= 0 or count >= MAX_WBP_ENTRIES:
        raise CorruptArchiveError(f"Invalid WBP entry count: {count}")

    if data_offset < index_offset or data_offset > file_size:
        raise CorruptArchiveError(
            f"Invalid WBP data_offset {data_offset} "
            f"(index_offset={index_offset}, file_size={file_size})"
        )

    if index_offset > file_size or index_size > file_size - index_offset:
        raise CorruptArchiveError(
            f"WBP index region out of bounds "
            f"(index_offset={index_offset}, index_size={index_size}, file_size={file_size})"
        )

    return version, count, index_offset, index_size, data_offset


def _read_index_v3(
    reader: BinaryReader,
    count: int,
    index_offset: int,
    index_size: int,
) -> list[tuple[str, int, int]]:
    """Read a WBP version 2/3 sequential variable-length index table."""
    file_size = reader.length
    index_end = index_offset + index_size
    cursor = index_offset
    records: list[tuple[str, int, int]] = []

    for i in range(count):
        if cursor + V3_ENTRY_HEADER_SIZE > file_size:
            raise CorruptArchiveError(
                f"WBP v3 entry header {i} truncated at offset {cursor} (file_size={file_size})"
            )
        if index_size > 0 and cursor + V3_ENTRY_HEADER_SIZE > index_end:
            raise CorruptArchiveError(
                f"WBP v3 entry header {i} extends past index_end {index_end}"
            )

        reader.seek(cursor)
        entry_offset, entry_size, _flags, name_length, _unknown = _V3_ENTRY_STRUCT.unpack(
            reader.read_exact(V3_ENTRY_HEADER_SIZE)
        )
        if name_length == 0:
            raise CorruptArchiveError(f"Empty WBP v3 entry name at index {i}")
        if cursor + V3_ENTRY_HEADER_SIZE + name_length > file_size:
            raise CorruptArchiveError(
                f"WBP v3 entry name {i} truncated at offset {cursor} "
                f"(name_length={name_length}, file_size={file_size})"
            )
        if index_size > 0 and cursor + V3_ENTRY_HEADER_SIZE + name_length > index_end:
            raise CorruptArchiveError(
                f"WBP v3 entry name {i} extends past index_end {index_end}"
            )

        raw_name = reader.read_exact(name_length)
        name = _normalize_name(raw_name.split(b"\x00", 1)[0].decode("cp932", errors="replace"))
        if not name:
            raise CorruptArchiveError(f"Decoded empty WBP v3 entry name at index {i}")

        _check_entry_bounds(name, entry_offset, entry_size, file_size)
        records.append((name, entry_offset, entry_size))
        cursor += V3_ENTRY_HEADER_SIZE + name_length

    return records


def _read_index_v4(
    reader: BinaryReader,
    count: int,
    index_offset: int,
    index_size: int,
) -> list[tuple[str, int, int]]:
    """Read a WBP version 4 hash-bucketed directory/resource index."""
    file_size = reader.length
    if file_size < V4_MIN_HEADER_SIZE:
        raise CorruptArchiveError(
            f"WBP v4 header truncated (size={file_size}, required>={V4_MIN_HEADER_SIZE})"
        )

    reader.seek(V4_DIR_TABLE_OFFSET)
    dir_ptrs = _V4_PTR_TABLE_STRUCT.unpack(reader.read_exact(V4_TABLE_SIZE))
    reader.seek(V4_RES_TABLE_OFFSET)
    res_ptrs = _V4_PTR_TABLE_STRUCT.unpack(reader.read_exact(V4_TABLE_SIZE))

    dir_table: dict[int, str] = {}
    for bucket_idx in range(0x100):
        dir_offset = dir_ptrs[bucket_idx]
        if dir_offset == 0:
            continue
        while True:
            if dir_offset >= file_size:
                raise CorruptArchiveError(
                    f"WBP v4 directory bucket {bucket_idx} extends past EOF at offset {dir_offset}"
                )
            reader.seek(dir_offset)
            hash_byte = reader.read_u8()
            if hash_byte != bucket_idx:
                break
            if dir_offset + 5 > file_size:
                raise CorruptArchiveError(
                    f"WBP v4 directory record truncated at offset {dir_offset}"
                )
            reader.seek(dir_offset)
            hash_byte, name_length, dir_id = _V4_DIR_STRUCT.unpack(reader.read_exact(4))
            if dir_offset + 5 + name_length > file_size:
                raise CorruptArchiveError(
                    f"WBP v4 directory name truncated at offset {dir_offset} "
                    f"(name_length={name_length}, file_size={file_size})"
                )
            raw_dir = reader.read_exact(name_length)
            checksum = sum(raw_dir) & 0xFF
            if checksum != hash_byte:
                raise CorruptArchiveError(
                    f"WBP v4 directory checksum mismatch in bucket {bucket_idx} "
                    f"(expected={hash_byte}, actual={checksum})"
                )
            dir_table[dir_id] = raw_dir.decode("cp932", errors="replace").lstrip("\\")
            dir_offset += 5 + name_length

    index_end = index_offset + index_size
    records: list[tuple[str, int, int]] = []
    for bucket_idx in range(0x100):
        res_offset = res_ptrs[bucket_idx]
        if res_offset == 0:
            continue
        if res_offset > index_end or res_offset > file_size:
            raise CorruptArchiveError(
                f"WBP v4 resource bucket {bucket_idx} start offset {res_offset} out of bounds "
                f"(index_end={index_end}, file_size={file_size})"
            )
        while res_offset < index_end:
            if res_offset >= file_size:
                raise CorruptArchiveError(
                    f"WBP v4 resource bucket {bucket_idx} extends past EOF at offset {res_offset}"
                )
            reader.seek(res_offset)
            hash_byte = reader.read_u8()
            if hash_byte != bucket_idx:
                break
            if res_offset + V3_ENTRY_HEADER_SIZE > index_end or res_offset + V3_ENTRY_HEADER_SIZE > file_size:
                raise CorruptArchiveError(
                    f"WBP v4 resource record truncated at offset {res_offset}"
                )
            reader.seek(res_offset)
            hash_byte, name_length, dir_id, entry_offset, entry_size, _unknown = (
                _V4_RES_STRUCT.unpack(reader.read_exact(V3_ENTRY_HEADER_SIZE))
            )
            if (
                res_offset + V3_ENTRY_HEADER_SIZE + name_length > index_end
                or res_offset + V3_ENTRY_HEADER_SIZE + name_length > file_size
            ):
                raise CorruptArchiveError(
                    f"WBP v4 resource name truncated at offset {res_offset} "
                    f"(name_length={name_length}, index_end={index_end}, file_size={file_size})"
                )
            raw_name = reader.read_exact(name_length)
            checksum = sum(raw_name) & 0xFF
            if checksum != hash_byte:
                raise CorruptArchiveError(
                    f"WBP v4 resource checksum mismatch in bucket {bucket_idx} "
                    f"(expected={hash_byte}, actual={checksum})"
                )
            if dir_id not in dir_table:
                raise CorruptArchiveError(
                    f"WBP v4 resource references unknown dir_id {dir_id}"
                )
            dir_name = dir_table[dir_id]
            file_name = raw_name.decode("cp932", errors="replace")
            name = _normalize_name(dir_name + file_name)
            if not name:
                raise CorruptArchiveError(f"Decoded empty WBP v4 entry name at offset {res_offset}")

            _check_entry_bounds(name, entry_offset, entry_size, file_size)
            records.append((name, entry_offset, entry_size))
            res_offset += (0x18 + name_length) & ~3

    if len(records) != count:
        raise CorruptArchiveError(
            f"WBP v4 entry count mismatch (header={count}, parsed={len(records)})"
        )

    return records


def _read_index(reader: BinaryReader) -> list[tuple[str, int, int]]:
    """Parse and validate a WBP v2, v3, or v4 archive directory."""
    version, count, index_offset, index_size, _data_offset = _read_header(reader)
    if version == 4:
        return _read_index_v4(reader, count, index_offset, index_size)
    return _read_index_v3(reader, count, index_offset, index_size)


@register_format
class WbpFormat(NativeFormat):
    """Wild Bug's engine resource archive (WBP) decoder and v3 creator."""

    tag: ClassVar[str] = "WBP"
    description: ClassVar[str] = "Wild Bug's engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("wbp",)
    aliases: ClassVar[tuple[str, ...]] = ("WILDBUG/WBP", "ARCF")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for 'ARCFORM<2-4> WBUG ' signature and valid directory structure."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            _read_index(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the WBP directory and return archive metadata and entries."""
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
        _check_entry_bounds(entry.name, entry.offset, entry.size, reader.length)
        reader.seek(entry.offset)
        return reader.read_exact(entry.size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a Wild Bug WBP version 3 archive from the given input files."""
        count = len(files)
        if count <= 0 or count >= MAX_WBP_ENTRIES:
            raise ValueError(
                f"WBP archive entry count must be in 1..{MAX_WBP_ENTRIES - 1}, got {count}"
            )

        encoded_items: list[tuple[str, bytes]] = []
        index_size = 0
        for rel_path in files:
            win_path = rel_path.replace("/", "\\")
            raw_name = win_path.encode("cp932")
            if not raw_name or len(raw_name) > MAX_NAME_LENGTH:
                raise ValueError(
                    f"WBP entry name must encode to 1..{MAX_NAME_LENGTH} CP932 bytes: {rel_path!r}"
                )
            encoded_items.append((rel_path, raw_name))
            index_size += V3_ENTRY_HEADER_SIZE + len(raw_name)

        index_offset = HEADER_SIZE
        data_offset = index_offset + index_size
        if data_offset > MAX_UINT32:
            raise ValueError("WBP index table exceeds 32-bit offset limit")

        index_records: list[tuple[int, int, bytes]] = []
        payloads: list[bytes] = []
        cursor = data_offset

        for rel_path, raw_name in encoded_items:
            full_path = (base_dir / rel_path) if base_dir is not None else Path(rel_path)
            content = full_path.read_bytes()
            size = len(content)
            if cursor > MAX_UINT32 or size > MAX_UINT32 or cursor + size > MAX_UINT32:
                raise ValueError(f"WBP archive exceeds 32-bit offset/size limit at '{rel_path}'")
            index_records.append((cursor, size, raw_name))
            payloads.append(content)
            cursor += size

        output.seek(0)
        output.write(
            _HEADER_STRUCT.pack(
                WBP_MAGIC_PREFIX,
                ord("3"),
                WBP_MAGIC_SUFFIX,
                b"\x00\x00",
                count,
                index_offset,
                index_size,
                data_offset,
            )
        )
        for entry_offset, entry_size, raw_name in index_records:
            output.write(
                _V3_ENTRY_STRUCT.pack(entry_offset, entry_size, 0, len(raw_name), b"\x00" * 10)
            )
            output.write(raw_name)
        for content in payloads:
            if content:
                output.write(content)
