"""Circus CRM (.crm / CRXB) image archive codec (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Circus/ArcCRM.cs
- Specification: docs/formats/CRM.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_CRM_MAGIC = b"CRXB"
_HEADER_SIZE = 0x10
_ENTRY_SIZE = 0x20
_NAME_FIELD_OFFSET = 0x08
_NAME_FIELD_SIZE = 0x18
_MAX_ENTRY_COUNT = 0x40000
_MAX_UINT32 = 0xFFFFFFFF


def _get_entry_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("crx", "bmp", "png", "jpg", "jpeg"):
        return "image"
    if ext in ("wav", "ogg", "mp3"):
        return "audio"
    if ext in ("txt", "mes", "dat"):
        return "script"
    return "unknown"


def _parse_directory(reader: BinaryReader, archive_name: str) -> list[Entry]:
    """Validate header and directory table and return parsed entries with derived sizes."""
    file_size = reader.length
    if file_size < _HEADER_SIZE:
        raise CorruptArchiveError(
            f"Circus CRM archive '{archive_name}' header truncated (size={file_size})"
        )

    reader.seek(0)
    magic = reader.read_exact(4)
    if magic != _CRM_MAGIC:
        raise CorruptArchiveError(
            f"Invalid Circus CRM signature in '{archive_name}': {magic!r}"
        )

    reader.seek(0x08)
    count = reader.read_i32_le()
    if count <= 0 or count > _MAX_ENTRY_COUNT:
        raise CorruptArchiveError(
            f"Invalid Circus CRM entry count {count} in '{archive_name}'"
        )

    index_end = _HEADER_SIZE + count * _ENTRY_SIZE
    if index_end > file_size:
        raise CorruptArchiveError(
            f"Circus CRM directory table extends beyond file "
            f"(index_end={index_end}, file_size={file_size}) in '{archive_name}'"
        )

    raw_entries: list[tuple[str, int]] = []
    index_offset = _HEADER_SIZE
    for i in range(count):
        reader.seek(index_offset)
        entry_offset = reader.read_u32_le()
        if entry_offset < index_end or entry_offset > file_size:
            raise CorruptArchiveError(
                f"Circus CRM entry #{i} offset {entry_offset} out of bounds "
                f"[{index_end}, {file_size}] in '{archive_name}'"
            )

        reader.seek(index_offset + _NAME_FIELD_OFFSET)
        name_raw = reader.read_exact(_NAME_FIELD_SIZE).split(b"\x00", 1)[0]
        if not name_raw:
            raise CorruptArchiveError(
                f"Circus CRM entry #{i} has empty filename in '{archive_name}'"
            )
        name = name_raw.decode("cp932", errors="replace")
        raw_entries.append((name, entry_offset))
        index_offset += _ENTRY_SIZE

    sorted_offsets = sorted({off for _, off in raw_entries})
    size_by_offset: dict[int, int] = {}
    for idx, cur_off in enumerate(sorted_offsets):
        next_off = sorted_offsets[idx + 1] if idx + 1 < len(sorted_offsets) else file_size
        size_by_offset[cur_off] = next_off - cur_off

    return [
        Entry(
            name=name,
            size=size_by_offset[offset],
            packed_size=None,
            offset=offset,
            type=_get_entry_type(name),
        )
        for name, offset in raw_entries
    ]


@register_format
class CircusCrmFormat(NativeFormat):
    """Circus CRM (CRXB) image archive codec."""

    tag: ClassVar[str] = "CRM"
    description: ClassVar[str] = "Circus image archive"
    extensions: ClassVar[tuple[str, ...]] = ("crm",)
    aliases: ClassVar[tuple[str, ...]] = ("CIRCUS/CRM", "CRXB")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for 'CRXB' signature, sane entry count, and valid directory structure."""
        file_size = reader.length
        if file_size < _HEADER_SIZE:
            return False
        try:
            reader.seek(0)
            if reader.read_exact(4) != _CRM_MAGIC:
                return False

            reader.seek(0x08)
            count = reader.read_i32_le()
            if count <= 0 or count > _MAX_ENTRY_COUNT:
                return False

            index_end = _HEADER_SIZE + count * _ENTRY_SIZE
            if index_end > file_size:
                return False

            index_offset = _HEADER_SIZE
            for _ in range(count):
                reader.seek(index_offset)
                entry_offset = reader.read_u32_le()
                if entry_offset < index_end or entry_offset > file_size:
                    return False

                reader.seek(index_offset + _NAME_FIELD_OFFSET)
                name_raw = reader.read_exact(_NAME_FIELD_SIZE).split(b"\x00", 1)[0]
                if not name_raw:
                    return False

                index_offset += _ENTRY_SIZE

            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the CRXB directory table and return archive metadata and entries."""
        entries = _parse_directory(reader, path.name)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read raw entry bytes with strict bounds checks."""
        if entry.offset < 0 or entry.size < 0:
            raise CorruptArchiveError(
                f"Invalid negative offset/size for entry '{entry.name}': "
                f"{entry.offset}/{entry.size}"
            )
        if reader.length >= 0 and entry.offset + entry.size > reader.length:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' ({entry.offset}+{entry.size}) exceeds archive size "
                f"({reader.length})"
            )
        if entry.size == 0:
            return b""

        reader.seek(entry.offset)
        return reader.read_exact(entry.size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a Circus CRM (CRXB) archive from input files."""
        count = len(files)
        if count <= 0 or count > _MAX_ENTRY_COUNT:
            raise ValueError(
                f"Circus CRM entry count must be between 1 and {_MAX_ENTRY_COUNT}, got {count}"
            )

        index_end = _HEADER_SIZE + count * _ENTRY_SIZE
        current_offset = index_end
        records: list[bytes] = []
        payloads: list[bytes] = []

        for rel_path in files:
            name = rel_path.replace("\\", "/")
            if not name:
                raise ValueError("Circus CRM entry filename cannot be empty")
            encoded_name = name.encode("cp932")
            if len(encoded_name) > _NAME_FIELD_SIZE:
                raise ValueError(
                    f"Circus CRM entry filename exceeds {_NAME_FIELD_SIZE} CP932 bytes: {name!r}"
                )

            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            content = full_path.read_bytes()
            if current_offset > _MAX_UINT32 or current_offset + len(content) > _MAX_UINT32:
                raise ValueError(
                    f"Circus CRM archive exceeds uint32 offset limit at entry: {name!r}"
                )

            rec = bytearray(_ENTRY_SIZE)
            struct.pack_into("<I", rec, 0x00, current_offset)
            rec[_NAME_FIELD_OFFSET : _NAME_FIELD_OFFSET + len(encoded_name)] = encoded_name
            records.append(bytes(rec))
            payloads.append(content)
            current_offset += len(content)

        header = bytearray(_HEADER_SIZE)
        header[0:4] = _CRM_MAGIC
        struct.pack_into("<i", header, 0x08, count)

        output.seek(0)
        output.write(header)
        for rec in records:
            output.write(rec)
        for payload in payloads:
            output.write(payload)
