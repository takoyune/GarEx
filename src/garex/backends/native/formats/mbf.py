"""Tanaka Tatsuhiro engine MBF (.mbf) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Tanaka/ArcMBF.cs
- Specification: docs/formats/MBF.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

MBF_MAGIC_0 = b"MBF0"
MBF_MAGIC_1 = b"MBF1"
MBF_MAGICS = (MBF_MAGIC_0, MBF_MAGIC_1)
MBF_HEADER_SIZE = 0x20
MAX_MBF_ENTRIES = 0x40000
MAX_UINT16 = 0xFFFF
MAX_UINT32 = 0xFFFFFFFF
BC_MAGIC = b"BC"
BC_HEADER_SIZE = 6
SEQ_MAGIC = b"$SEQ"
SEQ_HEADER_SIZE = 8

_HEADER_STRUCT = struct.Struct("<4siIB")
_UINT16_STRUCT = struct.Struct("<H")
_UINT32_STRUCT = struct.Struct("<I")


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("bc", "bmp", "png", "jpg", "jpeg", "tga", "wip", "msk"):
        return "image"
    if ext in ("wav", "ogg", "mp3", "mid"):
        return "audio"
    if ext in ("txt", "scr", "ini", "ks", "mes", "seq"):
        return "script"
    return "unknown"


def _decode_name(raw: bytes) -> str:
    null_pos = raw.find(b"\x00")
    if null_pos != -1:
        raw = raw[:null_pos]
    return raw.decode("cp932", errors="replace").replace("\\", "/")


def _validate_chunk_payload(name: str, payload: bytes) -> None:
    """Validate that payload is a self-sized BC or $SEQ chunk matching its file size."""
    total_len = len(payload)
    if total_len > MAX_UINT32:
        raise ValueError(f"MBF entry '{name}' exceeds 32-bit size limit ({total_len} bytes)")

    if payload.startswith(BC_MAGIC):
        if total_len < BC_HEADER_SIZE:
            raise ValueError(f"MBF BC chunk '{name}' is truncated ({total_len} bytes, minimum {BC_HEADER_SIZE})")
        (declared_size,) = _UINT32_STRUCT.unpack_from(payload, 2)
        if declared_size != total_len:
            raise ValueError(
                f"MBF BC chunk '{name}' embedded size ({declared_size}) does not match file size ({total_len})"
            )
        return

    if payload.startswith(SEQ_MAGIC):
        if total_len < SEQ_HEADER_SIZE:
            raise ValueError(f"MBF $SEQ chunk '{name}' is truncated ({total_len} bytes, minimum {SEQ_HEADER_SIZE})")
        (declared_size,) = _UINT32_STRUCT.unpack_from(payload, 4)
        if declared_size != total_len:
            raise ValueError(
                f"MBF $SEQ chunk '{name}' embedded size ({declared_size}) does not match file size ({total_len})"
            )
        return

    raise ValueError(
        f"MBF entry '{name}' must start with a valid 'BC' or '$SEQ' chunk header"
    )


def _parse_mbf_entries(reader: BinaryReader) -> list[Entry]:
    """Parse and strictly validate MBF header, index table, and chunk boundaries."""
    file_size = reader.length
    if file_size < MBF_HEADER_SIZE:
        raise CorruptArchiveError(f"MBF archive header truncated (size={file_size})")

    reader.seek(0)
    magic, count, base_data_offset, flags = _HEADER_STRUCT.unpack(
        reader.read_exact(_HEADER_STRUCT.size)
    )
    if magic not in MBF_MAGICS:
        raise CorruptArchiveError(f"Invalid MBF archive signature: {magic!r}")
    if count <= 0 or count >= MAX_MBF_ENTRIES:
        raise CorruptArchiveError(f"Invalid MBF entry count: {count}")
    if base_data_offset < MBF_HEADER_SIZE or base_data_offset > file_size:
        raise CorruptArchiveError(
            f"MBF data_offset out of bounds (data_offset={base_data_offset}, file_size={file_size})"
        )

    index_offset = MBF_HEADER_SIZE
    if (flags & 1) != 0 and count > 1:
        if index_offset + 2 > file_size:
            raise CorruptArchiveError("MBF skipped index record length truncated")
        reader.seek(index_offset)
        (skip_len,) = _UINT16_STRUCT.unpack(reader.read_exact(2))
        if skip_len > file_size - index_offset:
            raise CorruptArchiveError(
                f"MBF skipped index record exceeds archive bounds (skip_len={skip_len}, offset={index_offset})"
            )
        index_offset += skip_len
        count -= 1

    names: list[str] = []
    for i in range(count):
        if index_offset + 2 > file_size:
            raise CorruptArchiveError(f"MBF index record length truncated at entry {i}")
        reader.seek(index_offset)
        (name_length,) = _UINT16_STRUCT.unpack(reader.read_exact(2))
        if name_length < 3:
            raise CorruptArchiveError(f"Invalid MBF name record length {name_length} at entry {i}")
        if name_length > file_size - index_offset:
            raise CorruptArchiveError(
                f"MBF name record extends past archive bounds at entry {i} "
                f"(offset={index_offset}, length={name_length}, file_size={file_size})"
            )
        raw_name = reader.read_exact(name_length - 2)
        name = _decode_name(raw_name)
        if not name:
            raise CorruptArchiveError(f"Empty MBF entry name at index {i}")
        names.append(name)
        index_offset += name_length

    if base_data_offset < index_offset:
        raise CorruptArchiveError(
            f"MBF data_offset ({base_data_offset}) overlaps index table (index_end={index_offset})"
        )

    entries: list[Entry] = []
    data_offset = base_data_offset
    for name in names:
        remaining = file_size - data_offset
        if remaining < BC_HEADER_SIZE:
            raise CorruptArchiveError(
                f"MBF chunk header truncated for entry '{name}' at offset {data_offset}"
            )
        reader.seek(data_offset)
        probe_bytes = reader.read_exact(min(SEQ_HEADER_SIZE, remaining))

        if probe_bytes.startswith(BC_MAGIC):
            (size,) = _UINT32_STRUCT.unpack_from(probe_bytes, 2)
            if size < BC_HEADER_SIZE:
                raise CorruptArchiveError(
                    f"MBF BC chunk '{name}' declared size {size} smaller than header ({BC_HEADER_SIZE})"
                )
            entry_type = "image"
        elif remaining >= SEQ_HEADER_SIZE and probe_bytes.startswith(SEQ_MAGIC):
            (size,) = _UINT32_STRUCT.unpack_from(probe_bytes, 4)
            if size < SEQ_HEADER_SIZE:
                raise CorruptArchiveError(
                    f"MBF $SEQ chunk '{name}' declared size {size} smaller than header ({SEQ_HEADER_SIZE})"
                )
            entry_type = _detect_type(name)
        else:
            raise CorruptArchiveError(
                f"MBF entry '{name}' has unsupported chunk signature at offset {data_offset}: {probe_bytes[:4]!r}"
            )

        if size > remaining:
            raise CorruptArchiveError(
                f"MBF entry '{name}' extends beyond archive bounds "
                f"(offset={data_offset}, size={size}, file_size={file_size})"
            )

        entries.append(
            Entry(
                name=name,
                size=size,
                packed_size=None,
                offset=data_offset,
                type=entry_type,
            )
        )
        data_offset += size

    return entries


@register_format
class MbfFormat(NativeFormat):
    """Tanaka Tatsuhiro's engine MBF (.mbf) graphic archive decoder and writer."""

    tag: ClassVar[str] = "MBF"
    description: ClassVar[str] = "Tanaka Tatsuhiro's engine image archive"
    extensions: ClassVar[tuple[str, ...]] = ("mbf",)
    aliases: ClassVar[tuple[str, ...]] = ("MBF0", "TANAKA/MBF")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for MBF0/MBF1 magic, valid header/index table, and chunk signatures."""
        if reader.length < MBF_HEADER_SIZE:
            return False
        try:
            reader.seek(0)
            if reader.read_bytes(4) not in MBF_MAGICS:
                return False
            _parse_mbf_entries(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all entries in the Tanaka MBF archive."""
        entries = _parse_mbf_entries(reader)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract raw chunk bytes for a single MBF archive entry."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")
        if entry.size == 0:
            return b""
        if entry.offset < 0 or entry.offset > reader.length or entry.size > reader.length - entry.offset:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond MBF archive bounds "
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
        """Create an MBF0 archive from self-sized BC or $SEQ chunk files."""
        count = len(files)
        if count <= 0 or count >= MAX_MBF_ENTRIES:
            raise ValueError(f"MBF entry count must be in 1..{MAX_MBF_ENTRIES - 1}, got {count}")

        index_records: list[bytes] = []
        payloads: list[bytes] = []

        for rel_path in files:
            entry_name = Path(rel_path).name
            if not entry_name:
                raise ValueError(f"Invalid empty entry name for path: {rel_path!r}")
            raw_name = entry_name.encode("cp932")
            if not raw_name or b"\x00" in raw_name:
                raise ValueError(f"Invalid MBF entry name: {entry_name!r}")
            name_length = len(raw_name) + 3
            if name_length > MAX_UINT16:
                raise ValueError(f"MBF entry name exceeds uint16 record length limit: {entry_name!r}")

            full_path = (base_dir / rel_path) if base_dir is not None else Path(rel_path)
            payload = full_path.read_bytes()
            _validate_chunk_payload(entry_name, payload)

            index_records.append(_UINT16_STRUCT.pack(name_length) + raw_name + b"\x00")
            payloads.append(payload)

        data_offset = MBF_HEADER_SIZE + sum(len(rec) for rec in index_records)
        total_size = data_offset + sum(len(data) for data in payloads)
        if data_offset > MAX_UINT32 or total_size > MAX_UINT32:
            raise ValueError("MBF archive exceeds 32-bit offset limit")

        output.seek(0)
        output.write(struct.pack("<4siIB19s", MBF_MAGIC_0, count, data_offset, 0, b"\x00" * 19))
        for rec in index_records:
            output.write(rec)
        for data in payloads:
            output.write(data)
