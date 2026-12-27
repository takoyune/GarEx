"""AdvSys_T resource archive (FPK/MFWY) decoder and creator (Pure Python).

Reference:
- Upstream C# implementation: https://github.com/morkt/GARbro/blob/master/ArcFormats/AdvSys/ArcAdvSysT.cs
- Specification: docs/formats/FPK_MFWY.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_MFWY_MAGIC = b"MFWY"
_HEADER_SIZE = 0x10
_ENTRY_SIZE = 0x20
_NAME_SIZE = 0x18
_MAX_ENTRY_COUNT = 0x40000  # GARbro IsSaneCount upper bound
_UINT32_MAX = 0xFFFFFFFF

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp"})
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


def _decode_name(raw_field: bytes) -> str:
    trimmed = raw_field.split(b"\x00", 1)[0]
    return trimmed.decode("cp932", errors="replace")


def _read_header(reader: BinaryReader) -> tuple[int, int]:
    """Read and validate the FPK/MFWY header.

    Returns ``(count, data_offset)``.
    Raises ``CorruptArchiveError`` on invalid magic, count, or bounds.
    """
    file_size = reader.length
    if file_size < _HEADER_SIZE:
        raise CorruptArchiveError(f"FPK/MFWY archive header truncated (size={file_size})")

    reader.seek(0)
    magic, count, data_offset, _reserved = struct.unpack("<4siII", reader.read_exact(_HEADER_SIZE))
    if magic != _MFWY_MAGIC:
        raise CorruptArchiveError(f"Invalid FPK/MFWY magic: {magic!r}")
    if count <= 0 or count >= _MAX_ENTRY_COUNT:
        raise CorruptArchiveError(f"Invalid FPK/MFWY entry count: {count}")

    min_data_offset = _HEADER_SIZE + count * _ENTRY_SIZE
    if data_offset < min_data_offset:
        raise CorruptArchiveError(
            f"FPK/MFWY data_offset {data_offset} overlaps index table (min={min_data_offset})"
        )
    if data_offset > file_size:
        raise CorruptArchiveError(
            f"FPK/MFWY data_offset {data_offset} exceeds archive size ({file_size})"
        )

    return count, data_offset


@register_format
class FpkMfwyFormat(NativeFormat):
    """AdvSys_T engine resource archive (.fpk) identified by 'MFWY' magic."""

    tag: ClassVar[str] = "FPK/MFWY"
    description: ClassVar[str] = "AdvSys_T engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("fpk",)
    aliases: ClassVar[tuple[str, ...]] = ("MFWY",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe stream for 'MFWY' magic, valid header/table bounds, and first entry."""
        if reader.length < _HEADER_SIZE:
            return False
        try:
            _count, data_offset = _read_header(reader)
            reader.seek(_HEADER_SIZE)
            record = reader.read_exact(_ENTRY_SIZE)
            name = _decode_name(record[:_NAME_SIZE])
            if not name or not name.strip():
                return False
            size, offset = struct.unpack_from("<II", record, _NAME_SIZE)
            return (
                offset >= data_offset
                and offset <= reader.length
                and size <= reader.length - offset
            )
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the FPK/MFWY header and index table."""
        file_size = reader.length
        count, data_offset = _read_header(reader)

        raw_index = reader.read_exact(count * _ENTRY_SIZE)
        entries: list[Entry] = []
        for idx in range(count):
            rec_off = idx * _ENTRY_SIZE
            record = raw_index[rec_off : rec_off + _ENTRY_SIZE]
            name = _decode_name(record[:_NAME_SIZE])
            if not name or not name.strip():
                raise CorruptArchiveError(
                    f"FPK/MFWY entry #{idx} in '{path.name}' has an empty or whitespace-only name"
                )
            size, offset = struct.unpack_from("<II", record, _NAME_SIZE)
            if offset < data_offset:
                raise CorruptArchiveError(
                    f"FPK/MFWY entry '{name}' offset {offset} overlaps index table "
                    f"(data_offset={data_offset})"
                )
            if offset > file_size or size > file_size - offset:
                raise CorruptArchiveError(
                    f"FPK/MFWY entry '{name}' extends beyond archive size "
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

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read a single uncompressed payload from an FPK/MFWY archive."""
        if entry.size < 0:
            raise CorruptArchiveError(
                f"Negative size {entry.size} for FPK/MFWY entry '{entry.name}'"
            )
        if entry.size == 0:
            return b""
        if (
            entry.offset < 0
            or entry.offset > reader.length
            or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"FPK/MFWY entry '{entry.name}' extends beyond archive bounds "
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
        """Create a new uncompressed FPK/MFWY archive."""
        count = len(files)
        if count <= 0 or count >= _MAX_ENTRY_COUNT:
            raise ValueError(
                f"FPK/MFWY entry count must be between 1 and {_MAX_ENTRY_COUNT - 1}"
            )

        encoded_items: list[tuple[bytes, bytes]] = []
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name or not clean_name.strip() or "\x00" in clean_name:
                raise ValueError(f"Invalid FPK/MFWY entry name: {rel_path!r}")
            try:
                raw_name = clean_name.encode("cp932")
            except UnicodeEncodeError as exc:
                raise ValueError(
                    f"FPK/MFWY entry name is not encodable as cp932: {clean_name!r}"
                ) from exc
            if len(raw_name) > _NAME_SIZE:
                raise ValueError(
                    f"FPK/MFWY entry name exceeds {_NAME_SIZE} CP932 bytes: '{clean_name}'"
                )
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > _UINT32_MAX:
                raise ValueError(
                    f"FPK/MFWY entry '{clean_name}' exceeds uint32 size limit"
                )
            encoded_items.append((raw_name, payload))

        data_offset = _HEADER_SIZE + count * _ENTRY_SIZE
        if data_offset > _UINT32_MAX:
            raise ValueError("FPK/MFWY data_offset exceeds uint32 limit")

        index_table = bytearray(count * _ENTRY_SIZE)
        cursor = data_offset
        for idx, (raw_name, payload) in enumerate(encoded_items):
            size = len(payload)
            if cursor > _UINT32_MAX or size > _UINT32_MAX - cursor:
                raise ValueError("FPK/MFWY archive exceeds uint32 offset limit")
            rec_off = idx * _ENTRY_SIZE
            index_table[rec_off : rec_off + len(raw_name)] = raw_name
            struct.pack_into("<II", index_table, rec_off + _NAME_SIZE, size, cursor)
            cursor += size

        output.seek(0)
        output.write(struct.pack("<4siII", _MFWY_MAGIC, count, data_offset, 0))
        output.write(index_table)
        for _raw_name, payload in encoded_items:
            output.write(payload)
