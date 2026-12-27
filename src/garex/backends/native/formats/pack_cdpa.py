"""CDPA PACK resource archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/CDPA/ArcPACK.cs
- Specification: docs/formats/PACK_CDPA.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

PACK_CDPA_MAGIC = b"PACK"
PACK_CDPA_HEADER_SIZE = 8
PACK_CDPA_ENTRY_SIZE = 0x28
PACK_CDPA_NAME_SIZE = 0x20
MAX_PACK_CDPA_ENTRIES = 0x40000  # 262,144 (GARbro IsSaneCount upper bound)
_MAX_U32 = 0xFFFFFFFF


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("bmp", "png", "jpg", "jpeg", "tga", "dds"):
        return "image"
    if ext in ("wav", "ogg", "mp3", "flac"):
        return "audio"
    if ext in ("txt", "scr", "ks", "xml", "json"):
        return "script"
    return "unknown"


def _decode_name(raw_field: bytes) -> str:
    trimmed = raw_field.split(b"\x00", 1)[0]
    return trimmed.decode("cp932", errors="replace")


@register_format
class PackCdpaFormat(NativeFormat):
    """CDPA resource archive (`PACK`) decoder and creator."""

    tag: ClassVar[str] = "PACK/CDPA"
    description: ClassVar[str] = "CDPA resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("",)
    aliases: ClassVar[tuple[str, ...]] = ("CDPA/PACK",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for PACK magic, sane entry count, and valid first directory entry."""
        if reader.length < PACK_CDPA_HEADER_SIZE:
            return False
        try:
            reader.seek(0)
            if reader.read_exact(4) != PACK_CDPA_MAGIC:
                return False
            count = reader.read_i32_le()
            if count <= 0 or count >= MAX_PACK_CDPA_ENTRIES:
                return False
            data_offset = PACK_CDPA_HEADER_SIZE + count * PACK_CDPA_ENTRY_SIZE
            if data_offset > reader.length:
                return False
            record = reader.read_exact(PACK_CDPA_ENTRY_SIZE)
            name = _decode_name(record[:PACK_CDPA_NAME_SIZE])
            if not name or not name.strip():
                return False
            size, offset = struct.unpack_from("<II", record, PACK_CDPA_NAME_SIZE)
            return (
                offset >= data_offset
                and offset <= reader.length
                and size <= reader.length - offset
            )
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the PACK/CDPA index table and return archive metadata and entries."""
        file_size = reader.length
        if file_size < PACK_CDPA_HEADER_SIZE:
            raise CorruptArchiveError(
                f"PACK/CDPA archive header truncated (size={file_size})"
            )

        reader.seek(0)
        magic = reader.read_exact(4)
        if magic != PACK_CDPA_MAGIC:
            raise CorruptArchiveError(f"Invalid PACK/CDPA magic: {magic!r}")

        count = reader.read_i32_le()
        if count <= 0 or count >= MAX_PACK_CDPA_ENTRIES:
            raise CorruptArchiveError(f"Invalid PACK/CDPA entry count: {count}")

        index_size = count * PACK_CDPA_ENTRY_SIZE
        data_offset = PACK_CDPA_HEADER_SIZE + index_size
        if data_offset > file_size:
            raise CorruptArchiveError(
                f"PACK/CDPA index table extends beyond file "
                f"(data_offset={data_offset}, file_size={file_size})"
            )

        raw_index = reader.read_exact(index_size)
        entries: list[Entry] = []
        for idx in range(count):
            rec_off = idx * PACK_CDPA_ENTRY_SIZE
            record = raw_index[rec_off : rec_off + PACK_CDPA_ENTRY_SIZE]
            name = _decode_name(record[:PACK_CDPA_NAME_SIZE])
            if not name or not name.strip():
                raise CorruptArchiveError(
                    f"PACK/CDPA entry #{idx} has empty or whitespace-only name"
                )
            size, offset = struct.unpack_from("<II", record, PACK_CDPA_NAME_SIZE)
            if offset < data_offset:
                raise CorruptArchiveError(
                    f"PACK/CDPA entry '{name}' offset {offset} overlaps index table "
                    f"(data_offset={data_offset})"
                )
            if offset > file_size or size > file_size - offset:
                raise CorruptArchiveError(
                    f"PACK/CDPA entry '{name}' extends beyond file "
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
        """Read raw uncompressed entry bytes with strict bounds checks."""
        if entry.size < 0:
            raise CorruptArchiveError(
                f"Negative size {entry.size} for PACK/CDPA entry '{entry.name}'"
            )
        if entry.size == 0:
            return b""
        if (
            entry.offset < 0
            or entry.offset > reader.length
            or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"PACK/CDPA entry '{entry.name}' extends beyond archive bounds "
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
        """Create a new PACK/CDPA archive."""
        count = len(files)
        if count <= 0 or count >= MAX_PACK_CDPA_ENTRIES:
            raise ValueError(
                f"PACK/CDPA entry count must be between 1 and {MAX_PACK_CDPA_ENTRIES - 1}"
            )

        encoded_items: list[tuple[bytes, bytes]] = []
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name or not clean_name.strip():
                raise ValueError(f"PACK/CDPA entry name cannot be empty: {rel_path!r}")
            raw_name = clean_name.encode("cp932")
            if len(raw_name) > PACK_CDPA_NAME_SIZE:
                raise ValueError(
                    f"PACK/CDPA entry name exceeds {PACK_CDPA_NAME_SIZE} CP932 bytes: '{clean_name}'"
                )
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > _MAX_U32:
                raise ValueError(
                    f"PACK/CDPA entry '{clean_name}' exceeds uint32 size limit"
                )
            encoded_items.append((raw_name, payload))

        data_offset = PACK_CDPA_HEADER_SIZE + count * PACK_CDPA_ENTRY_SIZE
        output.seek(0)
        output.write(b"\x00" * data_offset)

        index_table = bytearray(count * PACK_CDPA_ENTRY_SIZE)
        for idx, (raw_name, payload) in enumerate(encoded_items):
            offset = output.tell()
            if offset > _MAX_U32:
                raise ValueError("PACK/CDPA archive offset exceeds uint32 limit")
            output.write(payload)
            rec_off = idx * PACK_CDPA_ENTRY_SIZE
            index_table[rec_off : rec_off + len(raw_name)] = raw_name
            struct.pack_into(
                "<II", index_table, rec_off + PACK_CDPA_NAME_SIZE, len(payload), offset
            )

        output.seek(0)
        output.write(struct.pack("<4si", PACK_CDPA_MAGIC, count))
        output.write(index_table)
