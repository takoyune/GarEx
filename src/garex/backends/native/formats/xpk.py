"""KiriKiri / KAG System XPK resource archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/KiriKiri/ArcXPK.cs
- Specification: docs/formats/XPK.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

XPK_SIGNATURE = b"XPK1\x1a"
XPK_HEADER_LEN = 10  # 5-byte signature + 5-byte header field/padding
XPK_UINT_TAG = 4
XPK_UINT_FIELD_LEN = 5  # 1-byte tag (0x04) + 4-byte big-endian uint32
XPK_RESERVED_LEN = 2
MAX_XPK_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)
MAX_NAME_LEN = 1024
MAX_UINT32 = 0xFFFFFFFF

_BE_U32 = struct.Struct(">I")


def _read_tagged_u32(reader: BinaryReader) -> int:
    """Read a 1-byte type tag (0x04) followed by a big-endian uint32."""
    if reader.remaining() < XPK_UINT_FIELD_LEN:
        raise CorruptArchiveError(
            f"Truncated XPK tagged uint32 at offset {reader.tell()}"
        )
    tag = reader.read_u8()
    if tag != XPK_UINT_TAG:
        raise CorruptArchiveError(
            f"Invalid XPK uint32 tag 0x{tag:02X} at offset {reader.tell() - 1}"
        )
    return reader.read_u32_be()


def _pack_tagged_u32(value: int) -> bytes:
    """Encode an unsigned 32-bit integer as tag byte 0x04 + big-endian uint32."""
    if value < 0 or value > MAX_UINT32:
        raise ValueError(f"XPK uint32 value out of range: {value}")
    return bytes((XPK_UINT_TAG,)) + _BE_U32.pack(value)


def _find_signature_aligned(
    reader: BinaryReader,
    start: int,
    end: int,
    alignment: int = 1,
) -> int:
    """Scan [start, end) for XPK_SIGNATURE followed by a non-zero uint32."""
    sig_len = len(XPK_SIGNATURE)
    min_needed = sig_len + 4
    if start < 0 or end <= start or end - start < min_needed:
        return -1

    chunk_size = 64 * 1024
    pos = start
    while pos < end:
        read_len = min(chunk_size, end - pos)
        reader.seek(pos)
        buf = reader.read_exact(read_len)
        search_from = 0
        while True:
            idx = buf.find(XPK_SIGNATURE, search_from)
            if idx == -1:
                break
            abs_pos = pos + idx
            if alignment > 1 and (abs_pos - start) % alignment != 0:
                search_from = idx + 1
                continue
            if abs_pos + min_needed <= end:
                reader.seek(abs_pos + sig_len)
                if reader.read_u32_le() != 0:
                    return abs_pos
            search_from = idx + 1
        if pos + read_len >= end:
            break
        pos += read_len - (min_needed - 1)
    return -1


def _skip_exe_header(reader: BinaryReader) -> int:
    """Locate an embedded XPK archive inside a PE/MZ executable's .rsrc or overlay."""
    file_size = reader.length
    if file_size < 0x40:
        return 0

    reader.seek(0x3C)
    pe_offset = reader.read_u32_le()
    if pe_offset < 0x40 or pe_offset + 24 > file_size:
        return 0

    reader.seek(pe_offset)
    if reader.read_exact(4) != b"PE\x00\x00":
        return 0

    reader.seek(pe_offset + 6)
    num_sections = reader.read_u16_le()
    reader.seek(pe_offset + 20)
    opt_header_size = reader.read_u16_le()
    table_offset = pe_offset + 24 + opt_header_size

    if num_sections == 0 or table_offset + num_sections * 40 > file_size:
        return 0

    rsrc_range: tuple[int, int] | None = None
    overlay_start = 0

    for i in range(num_sections):
        sec_pos = table_offset + i * 40
        reader.seek(sec_pos)
        sec_name = reader.read_exact(8).rstrip(b"\x00")
        reader.seek(sec_pos + 16)
        raw_size = reader.read_u32_le()
        raw_ptr = reader.read_u32_le()
        if raw_ptr == 0 or raw_size == 0:
            continue
        sec_end = raw_ptr + raw_size
        if sec_end > file_size:
            continue
        if sec_end > overlay_start:
            overlay_start = sec_end
        if sec_name == b".rsrc":
            rsrc_range = (raw_ptr, sec_end)

    if rsrc_range is not None:
        found = _find_signature_aligned(reader, rsrc_range[0], rsrc_range[1], alignment=1)
        if found != -1:
            return found

    if overlay_start > 0 and overlay_start < file_size:
        found = _find_signature_aligned(reader, overlay_start, file_size, alignment=0x10)
        if found != -1:
            return found

    return 0


def _locate_base_offset(reader: BinaryReader) -> int:
    """Resolve the start offset of the XPK1 header, skipping an MZ stub if present."""
    file_size = reader.length
    if file_size < len(XPK_SIGNATURE):
        raise CorruptArchiveError(f"XPK archive header truncated (size={file_size})")

    reader.seek(0)
    if file_size >= 2 and reader.peek(2) == b"MZ":
        base_offset = _skip_exe_header(reader)
    else:
        base_offset = 0

    if base_offset < 0 or base_offset + XPK_HEADER_LEN > file_size:
        raise CorruptArchiveError(
            f"XPK header offset {base_offset} out of bounds for file size {file_size}"
        )

    reader.seek(base_offset)
    if reader.read_exact(len(XPK_SIGNATURE)) != XPK_SIGNATURE:
        raise CorruptArchiveError("Invalid XPK signature")

    return base_offset


def _parse_index(reader: BinaryReader) -> list[Entry]:
    """Read and strictly validate the XPK1 directory table."""
    file_size = reader.length
    base_offset = _locate_base_offset(reader)

    reader.seek(base_offset + XPK_HEADER_LEN)
    count = _read_tagged_u32(reader)
    if count <= 0 or count >= MAX_XPK_ENTRIES:
        raise CorruptArchiveError(f"Invalid XPK entry count: {count}")

    entries: list[Entry] = []
    for i in range(count):
        rel_offset = _read_tagged_u32(reader)
        offset = rel_offset + base_offset
        size = _read_tagged_u32(reader)
        unpacked_size = _read_tagged_u32(reader)

        if reader.remaining() < XPK_RESERVED_LEN:
            raise CorruptArchiveError(
                f"Truncated XPK entry reserved field at index {i}"
            )
        reader.seek(XPK_RESERVED_LEN, 1)

        name = reader.read_cstring(encoding="cp932", max_length=MAX_NAME_LEN)
        if not name:
            raise CorruptArchiveError(f"Empty XPK entry name at index {i}")
        name = name.replace("\\", "/")

        if offset > file_size or size > file_size - offset:
            raise CorruptArchiveError(
                f"XPK entry '{name}' out of bounds "
                f"(offset={offset}, size={size}, file_size={file_size})"
            )

        is_packed = unpacked_size != size
        entries.append(
            Entry(
                name=name,
                size=unpacked_size if is_packed else size,
                packed_size=size if is_packed else None,
                offset=offset,
            )
        )

    return entries


def _normalize_entry_name(rel_path: str) -> str:
    """Normalize a relative input path into an archive entry name."""
    normalized = rel_path.replace("\\", "/").lstrip("/")
    if not normalized:
        raise ValueError(f"Invalid empty XPK entry name for path: {rel_path!r}")
    return normalized


@register_format
class XpkFormat(NativeFormat):
    """KiriKiri / KAG System resource archive (XPK) decoder and creator."""

    tag: ClassVar[str] = "XPK"
    description: ClassVar[str] = "KAG System resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("xpk",)
    aliases: ClassVar[tuple[str, ...]] = ("KIRIKIRI/XPK", "XPK1")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for XPK1\\x1A magic (or MZ-embedded overlay) and valid directory table."""
        if reader.length < XPK_HEADER_LEN + XPK_UINT_FIELD_LEN:
            return False
        try:
            _parse_index(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the XPK directory table and return archive metadata and entries."""
        entries = _parse_index(reader)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract raw entry payload bytes with strict bounds checks."""
        read_size = entry.packed_size if entry.packed_size is not None else entry.size
        if read_size < 0:
            raise CorruptArchiveError(
                f"Negative size {read_size} for entry '{entry.name}'"
            )
        if read_size == 0:
            return b""
        if (
            entry.offset < 0
            or entry.offset > reader.length
            or read_size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond XPK archive bounds "
                f"(offset={entry.offset}, size={read_size}, file_size={reader.length})"
            )

        reader.seek(entry.offset)
        return reader.read_exact(read_size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create an XPK1 resource archive from the given sequence of input files."""
        count = len(files)
        if count <= 0 or count >= MAX_XPK_ENTRIES:
            raise ValueError(
                f"XPK archive entry count must be in 1..{MAX_XPK_ENTRIES - 1}, got {count}"
            )

        prepared: list[tuple[bytes, bytes]] = []
        for rel_path in files:
            name = _normalize_entry_name(rel_path)
            raw_name = name.encode("cp932")
            if b"\x00" in raw_name or len(raw_name) >= MAX_NAME_LEN:
                raise ValueError(f"Invalid XPK entry name: {name!r}")
            full_path = (base_dir / rel_path) if base_dir is not None else Path(rel_path)
            content = full_path.read_bytes()
            prepared.append((raw_name, content))

        index_len = XPK_UINT_FIELD_LEN + sum(
            XPK_UINT_FIELD_LEN * 3 + XPK_RESERVED_LEN + len(raw_name) + 1
            for raw_name, _ in prepared
        )
        data_offset = XPK_HEADER_LEN + index_len
        if data_offset > MAX_UINT32:
            raise ValueError("XPK index table exceeds 32-bit offset limit")

        output.seek(0)
        output.write(XPK_SIGNATURE)
        # Write a non-zero tagged header field so MZ overlay scanners accept the signature.
        output.write(_pack_tagged_u32(1))
        output.write(_pack_tagged_u32(count))

        cur_offset = data_offset
        for raw_name, content in prepared:
            size = len(content)
            if cur_offset > MAX_UINT32 or size > MAX_UINT32 or cur_offset + size > MAX_UINT32:
                raise ValueError("XPK archive exceeds 32-bit offset/size limit")
            output.write(_pack_tagged_u32(cur_offset))
            output.write(_pack_tagged_u32(size))
            output.write(_pack_tagged_u32(size))
            output.write(b"\x00\x00")
            output.write(raw_name)
            output.write(b"\x00")
            cur_offset += size

        for _, content in prepared:
            if content:
                output.write(content)
