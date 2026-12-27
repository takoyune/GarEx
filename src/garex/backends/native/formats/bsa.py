"""Bishop BSA resource archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Bishop/ArcBSA.cs
- Specification: docs/formats/BSA.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

BSA_MAGIC = b"BSAr"
BSA_SUB_MAGIC = ord("c")  # 0x0063 (int16 LE at offset 0x04)
HEADER_SIZE = 0x10
V1_NAME_SIZE = 0x20
V1_ENTRY_SIZE = 0x28  # 0x20 name + 0x04 offset + 0x04 size
V2_ENTRY_SIZE = 0x0C  # 0x04 name_offset + 0x04 offset + 0x04 size
MIN_VERSION = 1
MAX_VERSION = 3
MAX_BSA_ENTRIES = 0x7FFF  # int16 max (count field is signed int16)
UINT32_MAX = 0xFFFFFFFF

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp", "bsg", "gsa"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "flac", "opus", "m4a", "wma"})
_SCRIPT_EXTS = frozenset({"txt", "scr", "ks", "xml", "json", "csv", "ini", "lua"})


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


def _decode_cstring(buf: bytes, offset: int, label: str) -> str:
    """Decode a NUL-terminated CP932 string from ``buf[offset:]``."""
    if offset < 0 or offset >= len(buf):
        raise CorruptArchiveError(
            f"BSA {label} string offset out of bounds (offset={offset}, table_size={len(buf)})"
        )
    nul_pos = buf.find(b"\x00", offset)
    raw = buf[offset:] if nul_pos == -1 else buf[offset:nul_pos]
    if not raw:
        raise CorruptArchiveError(f"BSA {label} has an empty name")
    return raw.decode("cp932", errors="replace").replace("\\", "/")


def _validate_placement(offset: int, size: int, file_size: int, label: str) -> None:
    """Strictly validate an entry's payload bounds against the archive file."""
    if offset < 0 or size < 0 or offset > file_size or size > file_size - offset:
        raise CorruptArchiveError(
            f"BSA {label} extends beyond file "
            f"(offset={offset}, size={size}, file_size={file_size})"
        )
    if size > 0 and offset < HEADER_SIZE:
        raise CorruptArchiveError(
            f"BSA {label} overlaps header "
            f"(offset={offset}, size={size}, header_size={HEADER_SIZE})"
        )


def _apply_record(
    name: str,
    offset: int,
    size: int,
    file_size: int,
    path_stack: list[str],
    entries: list[Entry],
    idx: int,
) -> None:
    """Apply a single directory control or file record to ``path_stack`` / ``entries``."""
    if name.startswith(">"):
        dir_part = name[1:]
        if not dir_part:
            raise CorruptArchiveError(f"BSA record #{idx} has an empty directory name")
        path_stack.append(dir_part)
    elif name.startswith("<"):
        if path_stack:
            path_stack.pop()
    else:
        full_name = "/".join((*path_stack, name)) if path_stack else name
        _validate_placement(offset, size, file_size, f"entry '{full_name}' (#{idx})")
        entries.append(
            Entry(
                name=full_name,
                size=size,
                packed_size=None,
                offset=offset,
                type=_detect_type(full_name),
            )
        )


def _read_header(reader: BinaryReader) -> tuple[int, int, int]:
    """Read and validate the 16-byte BSA header.

    Returns ``(version, count, index_offset)``.
    Raises ``CorruptArchiveError`` on invalid signature, version, count, or index offset.
    """
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"BSA archive header truncated (size={file_size})")

    reader.seek(0)
    magic, sub_magic, _reserved, version, count, index_offset = struct.unpack(
        "<4shhhhI", reader.read_exact(HEADER_SIZE)
    )
    if magic != BSA_MAGIC:
        raise CorruptArchiveError(f"Invalid BSA magic: {magic!r}")
    if sub_magic != BSA_SUB_MAGIC:
        raise CorruptArchiveError(f"Invalid BSA sub-magic at 0x04: {sub_magic!r}")
    if version < MIN_VERSION or version > MAX_VERSION:
        raise CorruptArchiveError(f"Unsupported BSA version: {version}")
    if count <= 0 or count > MAX_BSA_ENTRIES:
        raise CorruptArchiveError(f"Invalid BSA entry count: {count}")
    if index_offset < HEADER_SIZE or index_offset >= file_size:
        raise CorruptArchiveError(
            f"Invalid BSA index offset: {index_offset} (file_size={file_size})"
        )
    return version, count, index_offset


def _read_v1(reader: BinaryReader, count: int, index_offset: int) -> list[Entry]:
    """Parse a BSA v1 fixed-width (0x28-byte record) directory index."""
    file_size = reader.length
    index_size = count * V1_ENTRY_SIZE
    if index_size > file_size - index_offset:
        raise CorruptArchiveError(
            f"BSA v1 index table truncated "
            f"(count={count}, needed={index_offset + index_size}, file_size={file_size})"
        )

    reader.seek(index_offset)
    index_data = reader.read_exact(index_size)

    entries: list[Entry] = []
    path_stack: list[str] = []
    for idx in range(count):
        base = idx * V1_ENTRY_SIZE
        raw_name_field = index_data[base : base + V1_NAME_SIZE]
        name = _decode_cstring(raw_name_field, 0, f"v1 record #{idx}")
        offset, size = struct.unpack_from("<II", index_data, base + V1_NAME_SIZE)
        _apply_record(name, offset, size, file_size, path_stack, entries, idx)
    return entries


def _read_v2(reader: BinaryReader, count: int, index_offset: int) -> list[Entry]:
    """Parse a BSA v2/v3 offset-based (0x0C-byte record + string table) index."""
    file_size = reader.length
    index_size = count * V2_ENTRY_SIZE
    if index_size > file_size - index_offset:
        raise CorruptArchiveError(
            f"BSA v2 index table truncated "
            f"(count={count}, needed={index_offset + index_size}, file_size={file_size})"
        )

    filenames_offset = index_offset + index_size
    names_size = file_size - filenames_offset
    if names_size <= 0:
        raise CorruptArchiveError("BSA v2 filename table is missing or empty")

    reader.seek(index_offset)
    index_data = reader.read_exact(index_size)
    names_buf = reader.read_exact(names_size)

    entries: list[Entry] = []
    path_stack: list[str] = []
    for idx in range(count):
        base = idx * V2_ENTRY_SIZE
        name_offset, offset, size = struct.unpack_from("<iII", index_data, base)
        name = _decode_cstring(names_buf, name_offset, f"v2 record #{idx}")
        _apply_record(name, offset, size, file_size, path_stack, entries, idx)
    return entries


def _read_entries(reader: BinaryReader) -> list[Entry]:
    """Parse BSA directory entries, trying v2 before falling back to v1 when version > 1."""
    version, count, index_offset = _read_header(reader)
    if version > 1:
        try:
            return _read_v2(reader, count, index_offset)
        except CorruptArchiveError:
            return _read_v1(reader, count, index_offset)
    return _read_v1(reader, count, index_offset)


def _normalize_rel_parts(rel_path: str) -> list[str]:
    """Normalize a relative archive path into safe non-empty segments."""
    clean = rel_path.replace("\\", "/").lstrip("/")
    if not clean or "\x00" in clean:
        raise ValueError(f"Invalid BSA entry name: {rel_path!r}")
    parts = [p for p in clean.split("/") if p]
    if not parts:
        raise ValueError(f"Invalid BSA entry name: {rel_path!r}")
    for part in parts:
        if part in {".", ".."} or part.startswith((">", "<")):
            raise ValueError(f"Invalid BSA path segment: {part!r} in {rel_path!r}")
    return parts


def _encode_cp932(text: str) -> bytes:
    """Encode a record name as NUL-terminated CP932 bytes."""
    try:
        raw = text.encode("cp932")
    except UnicodeEncodeError as exc:
        raise ValueError(f"BSA entry name is not encodable as cp932: {text!r}") from exc
    if b"\x00" in raw:
        raise ValueError(f"BSA entry name contains embedded NUL byte: {text!r}")
    return raw + b"\x00"


@register_format
class BsaFormat(NativeFormat):
    """Bishop BSA resource archive decoder and creator."""

    tag: ClassVar[str] = "BSA"
    description: ClassVar[str] = "Bishop resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("bsa",)
    aliases: ClassVar[tuple[str, ...]] = ("BISHOP/BSA",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Strictly probe for BSA magic, header bounds, and valid directory index."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            _read_entries(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the BSA directory index and return archive metadata and entries."""
        entries = _read_entries(reader)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read raw uncompressed entry bytes with strict bounds checks."""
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
                f"Entry '{entry.name}' extends beyond BSA archive bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )
        reader.seek(entry.offset)
        return reader.read_exact(entry.size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new uncompressed hierarchical BSA v2 archive."""
        if not files:
            raise ValueError(f"BSA entry count must be between 1 and {MAX_BSA_ENTRIES}")

        records: list[tuple[int, int, int]] = []
        names_buf = bytearray()
        payloads: list[bytes] = []
        current_dirs: list[str] = []
        cursor = HEADER_SIZE

        for rel_path in files:
            parts = _normalize_rel_parts(rel_path)
            target_dirs = parts[:-1]
            leaf_name = parts[-1]

            lcp = 0
            while (
                lcp < len(current_dirs)
                and lcp < len(target_dirs)
                and current_dirs[lcp] == target_dirs[lcp]
            ):
                lcp += 1

            while len(current_dirs) > lcp:
                name_off = len(names_buf)
                names_buf.extend(b"<\x00")
                records.append((name_off, 0, 0))
                current_dirs.pop()

            for dir_part in target_dirs[lcp:]:
                encoded_dir = _encode_cp932(f">{dir_part}")
                name_off = len(names_buf)
                names_buf.extend(encoded_dir)
                records.append((name_off, 0, 0))
                current_dirs.append(dir_part)

            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            size = len(payload)
            if cursor > UINT32_MAX or size > UINT32_MAX - cursor:
                raise ValueError("BSA archive exceeds uint32 offset limit")

            encoded_leaf = _encode_cp932(leaf_name)
            name_off = len(names_buf)
            names_buf.extend(encoded_leaf)
            records.append((name_off, cursor, size))
            payloads.append(payload)
            cursor += size

        record_count = len(records)
        if record_count <= 0 or record_count > MAX_BSA_ENTRIES:
            raise ValueError(f"BSA entry count must be between 1 and {MAX_BSA_ENTRIES}")

        index_offset = cursor
        if index_offset > UINT32_MAX:
            raise ValueError("BSA index offset exceeds uint32 limit")

        index = bytearray()
        for name_off, offset, size in records:
            index.extend(struct.pack("<iII", name_off, offset, size))

        output.seek(0)
        output.write(
            struct.pack(
                "<4shhhhI",
                BSA_MAGIC,
                BSA_SUB_MAGIC,
                0,
                2,
                record_count,
                index_offset,
            )
        )
        for payload in payloads:
            output.write(payload)
        output.write(index)
        output.write(names_buf)
