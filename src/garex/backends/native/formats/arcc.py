"""Hexenhaus ARCC (.arc) resource archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Hexenhaus/ArcARCC.cs
- Specification: docs/formats/ARCC.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

ARCC_MAGIC = b"ARCC"
NAME_MAGIC = b"NAME"
NIDX_MAGIC = b"NIDX"
EIDX_MAGIC = b"EIDX"
CINF_MAGIC = b"CINF"
ADDR_MAGIC = b"ADDR"
FILE_MAGIC = b"FILE"

HEADER_SIZE = 0x2A
NAME_SECTION_OFFSET = 0x2A
NAME_SECTION_SIZE = 0x0E
NIDX_RECORD_SIZE = 8
EIDX_RECORD_SIZE = 8
ADDR_RECORD_SIZE = 12
FILE_HEADER_SIZE = 0x22
FILE_SIZE_OFFSET = 0x18
COUNT_OFFSET = 0x14
NAME_XOR_KEY = 0x69

MAX_ARCC_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)
UINT16_MAX = 0xFFFF
UINT32_MAX = 0xFFFFFFFF

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "flac", "opus", "m4a", "wma", "mid"})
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


def _xor_bytes(data: bytes) -> bytes:
    return bytes(b ^ NAME_XOR_KEY for b in data)


def _decode_name(raw_name: bytes) -> str:
    return _xor_bytes(raw_name).decode("cp932", errors="replace")


def _validate_header(reader: BinaryReader) -> tuple[int, int]:
    """Validate ARCC header, NAME, and NIDX headers; return (count, addr_offset)."""
    file_size = reader.length
    min_size = HEADER_SIZE + NAME_SECTION_SIZE + 4
    if file_size < min_size:
        raise CorruptArchiveError(f"ARCC archive truncated (size={file_size})")

    reader.seek(0)
    magic = reader.read_exact(4)
    if magic != ARCC_MAGIC:
        raise CorruptArchiveError(f"Invalid ARCC magic: {magic!r}")

    reader.seek(COUNT_OFFSET)
    count = reader.read_i32_le()
    if count <= 0 or count >= MAX_ARCC_ENTRIES:
        raise CorruptArchiveError(f"Invalid ARCC entry count: {count}")

    reader.seek(NAME_SECTION_OFFSET)
    if reader.read_exact(4) != NAME_MAGIC:
        raise CorruptArchiveError("Missing ARCC NAME section header")

    addr_offset = reader.read_i64_le()
    if addr_offset < 0 or addr_offset > file_size:
        raise CorruptArchiveError(
            f"ARCC ADDR offset out of bounds (addr_offset={addr_offset}, file_size={file_size})"
        )

    addr_table_size = 4 + ADDR_RECORD_SIZE * count
    if addr_table_size > file_size - addr_offset:
        raise CorruptArchiveError(
            f"ARCC ADDR table exceeds file bounds (addr_offset={addr_offset}, count={count}, file_size={file_size})"
        )

    nidx_offset = NAME_SECTION_OFFSET + NAME_SECTION_SIZE
    reader.seek(nidx_offset)
    if reader.read_exact(4) != NIDX_MAGIC:
        raise CorruptArchiveError("Missing ARCC NIDX section header")

    min_index_size = (
        nidx_offset
        + 4
        + count * NIDX_RECORD_SIZE
        + 4
        + count * EIDX_RECORD_SIZE
        + 4
        + count * 12
    )
    if min_index_size > file_size:
        raise CorruptArchiveError(
            f"ARCC index minimum size exceeds file length (count={count}, file_size={file_size})"
        )

    return count, addr_offset


@register_format
class HexenhausArccFormat(NativeFormat):
    """Hexenhaus ARCC (.arc) resource archive decoder and creator."""

    tag: ClassVar[str] = "ARCC"
    description: ClassVar[str] = "Hexenhaus resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("arc",)
    aliases: ClassVar[tuple[str, ...]] = ("HEXENHAUS/ARCC",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for ARCC magic, sane entry count, NAME/NIDX tags, and valid ADDR bounds."""
        if reader.length < HEADER_SIZE + NAME_SECTION_SIZE + 4:
            return False
        try:
            _validate_header(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse ARCC directory sections and return archive metadata and non-empty entries."""
        file_size = reader.length
        count, addr_offset = _validate_header(reader)

        # Skip NIDX entries (4-byte tag already validated)
        nidx_entries_offset = NAME_SECTION_OFFSET + NAME_SECTION_SIZE + 4
        eidx_offset = nidx_entries_offset + count * NIDX_RECORD_SIZE
        if eidx_offset + 4 + count * EIDX_RECORD_SIZE > file_size:
            raise CorruptArchiveError("ARCC EIDX section truncated")

        reader.seek(eidx_offset)
        if reader.read_exact(4) != EIDX_MAGIC:
            raise CorruptArchiveError("Missing ARCC EIDX section header")

        cinf_offset = eidx_offset + 4 + count * EIDX_RECORD_SIZE
        if cinf_offset + 4 > file_size:
            raise CorruptArchiveError("ARCC CINF section truncated")

        reader.seek(cinf_offset)
        if reader.read_exact(4) != CINF_MAGIC:
            raise CorruptArchiveError("Missing ARCC CINF section header")

        names: list[str] = []
        for idx in range(count):
            if reader.remaining() < 12:
                raise CorruptArchiveError(f"ARCC CINF record #{idx} truncated")
            reader.read_exact(6)
            name_length = reader.read_u16_le()
            reader.read_exact(2)
            if reader.remaining() < name_length + 2:
                raise CorruptArchiveError(
                    f"ARCC CINF name payload truncated at entry #{idx} (name_length={name_length})"
                )
            raw_name = reader.read_exact(name_length)
            reader.read_exact(2)
            name = _decode_name(raw_name)
            if not name:
                raise CorruptArchiveError(f"ARCC entry #{idx} has an empty filename")
            names.append(name)

        reader.seek(addr_offset)
        if reader.read_exact(4) != ADDR_MAGIC:
            raise CorruptArchiveError("Missing ARCC ADDR section header")

        raw_offsets: list[int] = []
        for idx in range(count):
            if reader.remaining() < ADDR_RECORD_SIZE:
                raise CorruptArchiveError(f"ARCC ADDR record #{idx} truncated")
            record = reader.read_exact(ADDR_RECORD_SIZE)
            file_offset = struct.unpack_from("<q", record, 2)[0]
            if file_offset < 0 or file_offset > file_size:
                raise CorruptArchiveError(
                    f"ARCC entry '{names[idx]}' (#{idx}) offset out of bounds "
                    f"(offset={file_offset}, file_size={file_size})"
                )
            raw_offsets.append(file_offset)

        entries: list[Entry] = []
        for idx, (name, file_offset) in enumerate(zip(names, raw_offsets, strict=True)):
            if file_size - file_offset < 4:
                continue
            reader.seek(file_offset)
            if reader.read_exact(4) != FILE_MAGIC:
                continue
            if file_size - file_offset < FILE_HEADER_SIZE:
                raise CorruptArchiveError(
                    f"ARCC FILE header truncated for entry '{name}' (#{idx}) at offset {file_offset}"
                )
            reader.seek(file_offset + FILE_SIZE_OFFSET)
            size = reader.read_u32_le()
            data_offset = file_offset + FILE_HEADER_SIZE
            if size > file_size - data_offset:
                raise CorruptArchiveError(
                    f"ARCC entry '{name}' (#{idx}) extends beyond archive bounds "
                    f"(offset={data_offset}, size={size}, file_size={file_size})"
                )
            if size == 0:
                continue
            entries.append(
                Entry(
                    name=name,
                    size=size,
                    offset=data_offset,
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
        """Read raw entry bytes with strict bounds checking."""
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
                f"Entry '{entry.name}' extends beyond ARCC archive bounds "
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
        """Create a new Hexenhaus ARCC archive with XOR-0x69 CP932 entry names."""
        count = len(files)
        if count <= 0 or count >= MAX_ARCC_ENTRIES:
            raise ValueError(
                f"ARCC entry count must be between 1 and {MAX_ARCC_ENTRIES - 1}"
            )

        nidx = bytearray(NIDX_MAGIC)
        eidx = bytearray(EIDX_MAGIC)
        cinf = bytearray(CINF_MAGIC)
        encoded_items: list[tuple[str, bytes]] = []
        rel_cinf_offset = 0

        for rel_path in files:
            clean_name = Path(rel_path.replace("\\", "/")).name
            if not clean_name or "\x00" in clean_name:
                raise ValueError(f"Invalid ARCC entry name: {rel_path!r}")
            try:
                raw_name = clean_name.encode("cp932")
            except UnicodeEncodeError as exc:
                raise ValueError(
                    f"ARCC entry name is not encodable as cp932: {clean_name!r}"
                ) from exc
            if len(raw_name) > UINT16_MAX:
                raise ValueError(
                    f"ARCC entry name exceeds {UINT16_MAX} bytes when encoded as cp932: {clean_name!r}"
                )

            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > UINT32_MAX:
                raise ValueError(f"ARCC entry '{clean_name}' exceeds uint32 size limit")

            if rel_cinf_offset > UINT32_MAX:
                raise ValueError("ARCC CINF table exceeds uint32 offset limit")
            nidx.extend(struct.pack("<HIH", 0, rel_cinf_offset, 0))
            eidx.extend(b"\x00" * EIDX_RECORD_SIZE)
            cinf_rec = (
                b"\x00" * 6
                + struct.pack("<HH", len(raw_name), 0)
                + _xor_bytes(raw_name)
                + b"\x00\x00"
            )
            cinf.extend(cinf_rec)
            rel_cinf_offset += len(cinf_rec)
            encoded_items.append((clean_name, payload))

        addr_offset = HEADER_SIZE + NAME_SECTION_SIZE + len(nidx) + len(eidx) + len(cinf)
        data_cursor = addr_offset + 4 + count * ADDR_RECORD_SIZE

        addr = bytearray(ADDR_MAGIC)
        for _name, payload in encoded_items:
            addr.extend(struct.pack("<HqH", 0, data_cursor, 0))
            data_cursor += FILE_HEADER_SIZE + len(payload)

        header = ARCC_MAGIC + b"\x00" * 16 + struct.pack("<i", count) + b"\x00" * 18
        name_section = NAME_MAGIC + struct.pack("<q", addr_offset) + b"\x00\x00"

        output.seek(0)
        output.write(header)
        output.write(name_section)
        output.write(nidx)
        output.write(eidx)
        output.write(cinf)
        output.write(addr)
        for _name, payload in encoded_items:
            output.write(FILE_MAGIC)
            output.write(b"\x00" * 20)
            output.write(struct.pack("<I", len(payload)))
            output.write(b"\x00" * 6)
            output.write(payload)
