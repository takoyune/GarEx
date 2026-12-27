"""Tanaka Tatsuhiro engine VPK1/VPK0 (.vpk) audio archive implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Tanaka/ArcVPK.cs
- Specification: docs/formats/VPK1.md
"""

from __future__ import annotations

import os
import re
import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

VPK1_MAGIC = b"VPK1"
VPK0_MAGIC = b"VPK0"
HEADER_SIZE = 0x20
VPK1_ENTRY_SIZE = 0x14
VPK0_ENTRY_SIZE = 0x10
VPK1_NAME_SIZE = 4
VPK0_NAME_SIZE = 2
MAX_VPK_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)
MAX_UINT16 = 0xFFFF
MAX_UINT32 = 0xFFFFFFFF

_HEADER_STRUCT = struct.Struct("<4sIiI16s")
_VPK1_ENTRY_STRUCT = struct.Struct("<4sHHIII")
_VPK0_ENTRY_STRUCT = struct.Struct("<2sHIII")
_CANONICAL_NAME_RE = re.compile(r"^(.+)_(\d+)_(\d+)_(\d+)\.wav$", re.IGNORECASE)


def _decode_cstr(raw: bytes) -> str:
    """Decode a null-terminated CP932/ASCII name prefix."""
    null_pos = raw.find(b"\x00")
    if null_pos != -1:
        raw = raw[:null_pos]
    return raw.decode("cp932", errors="replace")


def _parse_index(reader: BinaryReader) -> list[Entry]:
    """Read and strictly validate the VPK1/VPK0 header and directory table."""
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"VPK archive header truncated (size={file_size})")

    reader.seek(0)
    magic, data_size, count, index_size, _reserved = _HEADER_STRUCT.unpack(
        reader.read_exact(HEADER_SIZE)
    )
    if magic not in (VPK1_MAGIC, VPK0_MAGIC):
        raise CorruptArchiveError(f"Invalid VPK signature: {magic!r}")
    if count <= 0 or count >= MAX_VPK_ENTRIES:
        raise CorruptArchiveError(f"Invalid VPK entry count: {count}")
    if data_size + index_size != file_size:
        raise CorruptArchiveError(
            f"VPK size mismatch (data_size={data_size}, index_size={index_size}, "
            f"file_size={file_size})"
        )

    data_offset = HEADER_SIZE + index_size
    if data_offset <= HEADER_SIZE or data_offset >= file_size:
        raise CorruptArchiveError(
            f"Invalid VPK data_offset {data_offset} for file_size {file_size}"
        )

    is_vpk1 = magic == VPK1_MAGIC
    entry_struct = _VPK1_ENTRY_STRUCT if is_vpk1 else _VPK0_ENTRY_STRUCT
    required_index = count * entry_struct.size
    if index_size < required_index:
        raise CorruptArchiveError(
            f"VPK index_size {index_size} smaller than required {required_index} "
            f"for {count} entries"
        )

    raw_index = reader.read_exact(index_size)
    entries: list[Entry] = []

    for i in range(count):
        rec_offset = i * entry_struct.size
        if is_vpk1:
            raw_name, n1, n2, n3, entry_offset, entry_size = entry_struct.unpack_from(
                raw_index, rec_offset
            )
            prefix = _decode_cstr(raw_name)
            if not prefix:
                raise CorruptArchiveError(f"Empty VPK1 entry name at index {i}")
            name = f"{prefix}_{n1:02d}_{n2}_{n3:03d}.wav"
        else:
            raw_name, n1, n2, entry_offset, entry_size = entry_struct.unpack_from(
                raw_index, rec_offset
            )
            prefix = _decode_cstr(raw_name)
            if not prefix:
                raise CorruptArchiveError(f"Empty VPK0 entry name at index {i}")
            name = f"{prefix}_{n1:02d}_{n2:03d}.wav"

        if (
            entry_offset < data_offset
            or entry_offset > file_size
            or entry_size > file_size - entry_offset
        ):
            raise CorruptArchiveError(
                f"VPK entry '{name}' out of bounds "
                f"(offset={entry_offset}, size={entry_size}, "
                f"data_offset={data_offset}, file_size={file_size})"
            )

        entries.append(
            Entry(
                name=name,
                size=entry_size,
                packed_size=None,
                offset=entry_offset,
                type="audio",
            )
        )

    return entries


def _encode_vpk1_key(filename: str, index_1based: int) -> tuple[bytes, int, int, int]:
    """Encode an input filename into a VPK1 ``(name4, n1, n2, n3)`` index key."""
    base_name = os.path.basename(filename)
    match = _CANONICAL_NAME_RE.match(base_name)
    if match:
        prefix, n1_s, n2_s, n3_s = match.groups()
        raw_prefix = prefix.encode("cp932")
        n1 = int(n1_s)
        n2 = int(n2_s)
        n3 = int(n3_s)
        if (
            1 <= len(raw_prefix) <= VPK1_NAME_SIZE
            and n1 <= MAX_UINT16
            and n2 <= MAX_UINT16
            and n3 <= MAX_UINT32
        ):
            return raw_prefix.ljust(VPK1_NAME_SIZE, b"\x00"), n1, n2, n3

    stem = Path(base_name).stem
    if not stem:
        raise ValueError(f"Invalid empty VPK1 entry name for path: {filename!r}")
    raw_stem = stem.encode("cp932", errors="replace")[:VPK1_NAME_SIZE]
    if not raw_stem:
        raise ValueError(f"VPK1 entry name encodes to empty bytes: {filename!r}")
    return raw_stem.ljust(VPK1_NAME_SIZE, b"\x00"), 0, 0, index_1based


@register_format
class Vpk1Format(NativeFormat):
    """Tanaka Tatsuhiro's engine audio archive (VPK1/VPK0) decoder and creator."""

    tag: ClassVar[str] = "VPK1"
    description: ClassVar[str] = "Tanaka Tatsuhiro's engine audio archive"
    extensions: ClassVar[tuple[str, ...]] = ("vpk",)
    aliases: ClassVar[tuple[str, ...]] = ("TANAKA/VPK1",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for 'VPK1'/'VPK0' magic, size invariant, and valid directory entries."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            _parse_index(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the VPK1/VPK0 directory table and return archive metadata and entries."""
        entries = _parse_index(reader)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract raw uncompressed audio bytes with strict bounds checks."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")
        if entry.size == 0:
            return b""
        if (
            entry.offset < 0
            or entry.offset > reader.length
            or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond VPK archive bounds "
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
        """Create a VPK1 archive from the given sequence of input files."""
        count = len(files)
        if count <= 0 or count >= MAX_VPK_ENTRIES:
            raise ValueError(
                f"VPK1 archive entry count must be in 1..{MAX_VPK_ENTRIES - 1}, got {count}"
            )

        index_size = count * VPK1_ENTRY_SIZE
        data_offset = HEADER_SIZE + index_size
        if index_size > MAX_UINT32 or data_offset > MAX_UINT32:
            raise ValueError("VPK1 index table exceeds 32-bit size limit")

        index_records: list[tuple[bytes, int, int, int, int, int]] = []
        payloads: list[bytes] = []
        offset = data_offset
        total_payload = 0

        for idx, rel_path in enumerate(files, start=1):
            full_path = (base_dir / rel_path) if base_dir is not None else Path(rel_path)
            content = full_path.read_bytes()
            size = len(content)
            if offset > MAX_UINT32 or size > MAX_UINT32 or offset + size > MAX_UINT32:
                raise ValueError(
                    f"VPK1 archive exceeds 32-bit offset/size limit at '{rel_path}'"
                )

            padded_name, n1, n2, n3 = _encode_vpk1_key(rel_path, idx)
            index_records.append((padded_name, n1, n2, n3, offset, size))
            payloads.append(content)
            offset += size
            total_payload += size

        if total_payload == 0:
            raise ValueError("VPK1 archive must contain non-empty payload data")

        total_size = offset
        data_size = total_size - index_size
        if data_size > MAX_UINT32:
            raise ValueError("VPK1 archive data_size exceeds 32-bit limit")

        output.seek(0)
        output.write(
            _HEADER_STRUCT.pack(VPK1_MAGIC, data_size, count, index_size, b"\x00" * 16)
        )
        for padded_name, n1, n2, n3, entry_offset, entry_size in index_records:
            output.write(
                _VPK1_ENTRY_STRUCT.pack(padded_name, n1, n2, n3, entry_offset, entry_size)
            )
        for content in payloads:
            if content:
                output.write(content)
