"""Liar-soft LWG (.lwg) image archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Liar/ArcLWG.cs
- Specification: docs/formats/LWG.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

LWG_SIGNATURE = 0x0001474C  # b"LG\x01\x00" little-endian
HEADER_SIZE = 24
DATA_SIZE_FIELD_LEN = 4
ENTRY_FIXED_SIZE = 18  # PosX(4) + PosY(4) + BPP(1) + Offset(4) + Size(4) + NameLen(1)
MAX_LWG_ENTRIES = 0x40000  # GARbro IsSaneCount upper bound

_HEADER_STRUCT = struct.Struct("<IIIiII")
_DATA_SIZE_STRUCT = struct.Struct("<I")
_ENTRY_HEADER_STRUCT = struct.Struct("<iiBIIB")


def _parse_directory(reader: BinaryReader) -> list[Entry]:
    """Read and strictly validate the LWG header, directory table, and data bounds.

    Returns a list of non-empty ``Entry`` objects matching upstream ``LwgOpener``.
    Raises ``CorruptArchiveError`` on invalid signature, count, or bounds.
    """
    file_size = reader.length
    if file_size < HEADER_SIZE + DATA_SIZE_FIELD_LEN:
        raise CorruptArchiveError(f"LWG header truncated (size={file_size})")

    reader.seek(0)
    signature, _height, _width, count, _reserved, dir_size = _HEADER_STRUCT.unpack(
        reader.read_exact(HEADER_SIZE)
    )
    if signature != LWG_SIGNATURE:
        raise CorruptArchiveError(f"Invalid LWG signature: 0x{signature:08X}")
    if count <= 0 or count >= MAX_LWG_ENTRIES:
        raise CorruptArchiveError(f"Invalid LWG entry count: {count}")

    dir_end = HEADER_SIZE + dir_size
    if dir_end + DATA_SIZE_FIELD_LEN > file_size:
        raise CorruptArchiveError(
            f"LWG directory extends beyond archive bounds "
            f"(dir_end={dir_end}, file_size={file_size})"
        )

    reader.seek(dir_end)
    (data_size,) = _DATA_SIZE_STRUCT.unpack(reader.read_exact(DATA_SIZE_FIELD_LEN))
    data_offset = dir_end + DATA_SIZE_FIELD_LEN
    data_end = data_offset + data_size
    if data_end > file_size:
        raise CorruptArchiveError(
            f"LWG data section extends beyond archive bounds "
            f"(data_offset={data_offset}, data_size={data_size}, file_size={file_size})"
        )

    cur_offset = HEADER_SIZE
    entries: list[Entry] = []
    for index in range(count):
        if cur_offset + ENTRY_FIXED_SIZE > dir_end:
            raise CorruptArchiveError(
                f"LWG directory entry #{index} header overruns directory bounds "
                f"(offset={cur_offset}, dir_end={dir_end})"
            )

        reader.seek(cur_offset)
        _pos_x, _pos_y, _bpp, rel_offset, size, name_length = _ENTRY_HEADER_STRUCT.unpack(
            reader.read_exact(ENTRY_FIXED_SIZE)
        )
        cur_offset += ENTRY_FIXED_SIZE

        if cur_offset + name_length > dir_end:
            raise CorruptArchiveError(
                f"LWG directory entry #{index} name overruns directory bounds "
                f"(offset={cur_offset}, name_length={name_length}, dir_end={dir_end})"
            )

        name_bytes = reader.read_exact(name_length)
        cur_offset += name_length

        name = name_bytes.decode("cp932", errors="replace")
        abs_offset = data_offset + rel_offset
        if size > 0:
            if abs_offset < data_offset or abs_offset + size > data_end:
                raise CorruptArchiveError(
                    f"LWG entry '{name}.wcg' extends beyond data section "
                    f"(offset={abs_offset}, size={size}, data_end={data_end})"
                )
            entries.append(
                Entry(
                    name=f"{name}.wcg",
                    size=size,
                    packed_size=None,
                    offset=abs_offset,
                    type="image",
                )
            )

    if not entries:
        raise CorruptArchiveError("LWG archive contains no non-empty entries")

    return entries


@register_format
class LiarLwgFormat(NativeFormat):
    """Liar-soft LWG image archive decoder and creator."""

    tag: ClassVar[str] = "LWG"
    description: ClassVar[str] = "Liar-soft LWG image archive"
    extensions: ClassVar[tuple[str, ...]] = ("lwg",)
    aliases: ClassVar[tuple[str, ...]] = ()
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for the 0x0001474C signature and valid directory/data bounds."""
        if reader.length < HEADER_SIZE + DATA_SIZE_FIELD_LEN:
            return False
        try:
            _parse_directory(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the LWG directory table and return archive metadata and entries."""
        entries = _parse_directory(reader)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract a raw uncompressed WCG payload with strict bounds checks."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")
        if entry.size == 0:
            return b""
        if entry.offset < 0 or entry.offset + entry.size > reader.length:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond LWG archive bounds "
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
        """Create a new Liar-soft LWG archive from a sequence of input files."""
        count = len(files)
        if count <= 0 or count >= MAX_LWG_ENTRIES:
            raise ValueError(f"LWG entry count must be in 1..{MAX_LWG_ENTRIES - 1}, got {count}")

        dir_buf = bytearray()
        data_buf = bytearray()

        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir is not None else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > 0xFFFFFFFF:
                raise ValueError(f"Entry '{rel_path}' exceeds uint32 size limit")

            normalized = rel_path.replace("\\", "/")
            if normalized.lower().endswith(".wcg"):
                stored_name = normalized[:-4]
            else:
                stored_name = normalized

            name_bytes = stored_name.encode("cp932")
            if len(name_bytes) > 0xFF:
                raise ValueError(f"Entry name '{stored_name}' exceeds 255-byte LWG limit")

            rel_offset = len(data_buf)
            if rel_offset > 0xFFFFFFFF:
                raise ValueError("LWG data section exceeds uint32 offset limit")

            dir_buf.extend(_ENTRY_HEADER_STRUCT.pack(0, 0, 0, rel_offset, len(payload), len(name_bytes)))
            dir_buf.extend(name_bytes)
            data_buf.extend(payload)

        if len(dir_buf) > 0xFFFFFFFF:
            raise ValueError("LWG directory section exceeds uint32 size limit")
        if len(data_buf) > 0xFFFFFFFF:
            raise ValueError("LWG data section exceeds uint32 size limit")

        output.seek(0)
        output.write(_HEADER_STRUCT.pack(LWG_SIGNATURE, 0, 0, count, 0, len(dir_buf)))
        output.write(dir_buf)
        output.write(_DATA_SIZE_STRUCT.pack(len(data_buf)))
        output.write(data_buf)
