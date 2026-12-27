"""Xuse XARC/XUSE resource archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Xuse/ArcXARC.cs
- Specification: docs/formats/XARC_XUSE.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

XARC_MAGIC = b"XARC"
DATA_MAGIC = b"DATA"
HEADER_SIZE = 8
HEADER_GAP_SIZE = 2
DATA_HEADER_SIZE = 0x22  # 4 magic + 0x14 meta + 2 name_len + 2 reserved + 4 size + 2 pad
DATA_META_SIZE = 0x14
DATA_NAME_LEN_OFFSET = 0x18
DATA_SIZE_OFFSET = 0x1C
DATA_NAME_OFFSET = 0x20
MAX_XARC_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)
UINT16_MAX = 0xFFFF
UINT32_MAX = 0xFFFFFFFF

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


def _rotl4(data: bytes) -> bytes:
    """Rotate each byte left by 4 bits (involution used for XARC/XUSE names)."""
    return bytes(((b << 4) | (b >> 4)) & 0xFF for b in data)


def _read_header(reader: BinaryReader) -> tuple[int, int]:
    """Read and validate the XARC header and expected first entry offset.

    Returns ``(count, first_offset)``.
    Raises ``CorruptArchiveError`` on invalid magic, count, or bounds.
    """
    file_size = reader.length
    if file_size < HEADER_SIZE + 4 + HEADER_GAP_SIZE:
        raise CorruptArchiveError(f"XARC/XUSE archive header truncated (size={file_size})")

    reader.seek(0)
    magic, count = struct.unpack("<4si", reader.read_exact(HEADER_SIZE))
    if magic != XARC_MAGIC:
        raise CorruptArchiveError(f"Invalid XARC/XUSE magic: {magic!r}")
    if count <= 0 or count >= MAX_XARC_ENTRIES:
        raise CorruptArchiveError(f"Invalid XARC/XUSE entry count: {count}")

    expected_first = count * 4 + 10
    if expected_first > file_size:
        raise CorruptArchiveError(
            f"XARC/XUSE offset table extends beyond file "
            f"(expected_first={expected_first}, file_size={file_size})"
        )

    first_offset = reader.read_u32_le()
    if first_offset != expected_first:
        raise CorruptArchiveError(
            f"XARC/XUSE first_offset mismatch (got={first_offset}, expected={expected_first})"
        )

    return count, expected_first


def _read_entry_record(
    reader: BinaryReader,
    record_offset: int,
    first_offset: int,
    file_size: int,
    idx: int,
) -> Entry:
    """Parse and validate a single DATA entry record at ``record_offset``."""
    if record_offset < first_offset or record_offset > file_size:
        raise CorruptArchiveError(
            f"XARC/XUSE entry #{idx} record_offset {record_offset} out of bounds "
            f"(first_offset={first_offset}, file_size={file_size})"
        )
    if file_size - record_offset < DATA_HEADER_SIZE:
        raise CorruptArchiveError(
            f"XARC/XUSE entry #{idx} DATA header truncated at offset {record_offset} "
            f"(file_size={file_size})"
        )

    reader.seek(record_offset)
    header = reader.read_exact(DATA_NAME_OFFSET)
    if header[:4] != DATA_MAGIC:
        raise CorruptArchiveError(
            f"XARC/XUSE entry #{idx} missing DATA magic at offset {record_offset}: {header[:4]!r}"
        )

    name_length = struct.unpack_from("<H", header, DATA_NAME_LEN_OFFSET)[0]
    size = struct.unpack_from("<I", header, DATA_SIZE_OFFSET)[0]

    header_total = DATA_HEADER_SIZE + name_length
    if file_size - record_offset < header_total:
        raise CorruptArchiveError(
            f"XARC/XUSE entry #{idx} name extends beyond file "
            f"(offset={record_offset}, name_length={name_length}, file_size={file_size})"
        )

    enc_name = reader.read_exact(name_length)
    name = _rotl4(enc_name).decode("cp932", errors="replace").replace("\\", "/")

    data_offset = record_offset + header_total
    if size > file_size - data_offset:
        raise CorruptArchiveError(
            f"XARC/XUSE entry '{name}' (#{idx}) payload extends beyond file "
            f"(data_offset={data_offset}, size={size}, file_size={file_size})"
        )

    return Entry(
        name=name,
        size=size,
        packed_size=None,
        offset=data_offset,
        type=_detect_type(name),
    )


def _read_entries(reader: BinaryReader) -> list[Entry]:
    """Parse and strictly validate the XARC/XUSE offset table and DATA records."""
    file_size = reader.length
    count, first_offset = _read_header(reader)

    reader.seek(HEADER_SIZE)
    raw_offsets = reader.read_exact(count * 4)
    offsets = struct.unpack(f"<{count}I", raw_offsets)

    return [
        _read_entry_record(reader, record_offset, first_offset, file_size, idx)
        for idx, record_offset in enumerate(offsets)
    ]


@register_format
class XarcXuseFormat(NativeFormat):
    """Xuse XARC/XUSE resource archive decoder and creator."""

    tag: ClassVar[str] = "XARC/XUSE"
    description: ClassVar[str] = "Xuse resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("arc",)
    aliases: ClassVar[tuple[str, ...]] = ("XUSE/XARC", "XARC")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for XARC magic, exact first_offset, and valid first DATA record."""
        if reader.length < HEADER_SIZE + 4 + HEADER_GAP_SIZE + DATA_HEADER_SIZE:
            return False
        try:
            _count, first_offset = _read_header(reader)
            entry = _read_entry_record(reader, first_offset, first_offset, reader.length, 0)
            return bool(entry.name)
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the XARC/XUSE directory and return archive metadata and entries."""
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
        min_offset = HEADER_SIZE + 4 + HEADER_GAP_SIZE + DATA_HEADER_SIZE
        if (
            entry.offset < min_offset
            or entry.offset > reader.length
            or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond XARC/XUSE archive bounds "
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
        """Create a new uncompressed XARC/XUSE archive with rotl4-encoded CP932 names."""
        count = len(files)
        if count <= 0 or count >= MAX_XARC_ENTRIES:
            raise ValueError(
                f"XARC/XUSE entry count must be between 1 and {MAX_XARC_ENTRIES - 1}"
            )

        first_offset = count * 4 + 10
        if first_offset > UINT32_MAX:
            raise ValueError("XARC/XUSE offset table exceeds uint32 limit")

        records: list[tuple[bytes, bytes, bytes]] = []
        offsets: list[int] = []
        cursor = first_offset

        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name or "\x00" in clean_name:
                raise ValueError(f"Invalid XARC/XUSE entry name: {clean_name!r}")
            try:
                raw_name = clean_name.encode("cp932")
            except UnicodeEncodeError as exc:
                raise ValueError(
                    f"XARC/XUSE entry name is not encodable as cp932: {clean_name!r}"
                ) from exc
            if len(raw_name) > UINT16_MAX:
                raise ValueError(
                    f"XARC/XUSE entry name exceeds {UINT16_MAX} bytes when encoded as cp932: {clean_name!r}"
                )

            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > UINT32_MAX:
                raise ValueError(
                    f"XARC/XUSE entry '{clean_name}' exceeds uint32 size limit"
                )

            record_size = DATA_HEADER_SIZE + len(raw_name) + len(payload)
            if cursor > UINT32_MAX or record_size > UINT32_MAX - cursor:
                raise ValueError("XARC/XUSE archive exceeds uint32 offset limit")

            offsets.append(cursor)
            enc_name = _rotl4(raw_name)
            rec_header = (
                DATA_MAGIC
                + (b"\x00" * DATA_META_SIZE)
                + struct.pack("<HHI", len(enc_name), 0, len(payload))
            )
            records.append((rec_header, enc_name, payload))
            cursor += record_size

        output.seek(0)
        output.write(XARC_MAGIC)
        output.write(struct.pack("<i", count))
        output.write(struct.pack(f"<{count}I", *offsets))
        output.write(b"\x00" * HEADER_GAP_SIZE)
        for rec_header, enc_name, payload in records:
            output.write(rec_header)
            output.write(enc_name)
            output.write(b"\x00\x00")
            output.write(payload)
