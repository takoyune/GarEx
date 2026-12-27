"""An*tique DAT/ACHV (.dat) archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Antique/ArcDAT.cs
- Specification: docs/formats/DAT_ACHV.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

ACHV_MAGIC = b"ACHV"
HEADER_SIZE = 0x14
ENTRY_RECORD_SIZE = 0x10
MAX_ACHV_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)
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


def _read_header(reader: BinaryReader) -> tuple[int, int, int, int]:
    """Read and validate the ACHV header.

    Returns ``(count, names_offset, names_length, data_start)``.
    Raises ``CorruptArchiveError`` on any invalid magic, count, or bounds.
    """
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"DAT/ACHV archive header truncated (size={file_size})")

    reader.seek(0)
    magic, _unk0, _unk1, count, names_length = struct.unpack("<4sIIiI", reader.read_exact(HEADER_SIZE))
    if magic != ACHV_MAGIC:
        raise CorruptArchiveError(f"Invalid DAT/ACHV magic: {magic!r}")
    if count <= 0 or count >= MAX_ACHV_ENTRIES:
        raise CorruptArchiveError(f"Invalid DAT/ACHV entry count: {count}")

    names_offset = HEADER_SIZE + count * ENTRY_RECORD_SIZE
    if names_offset > file_size:
        raise CorruptArchiveError(
            f"DAT/ACHV index table extends beyond file (names_offset={names_offset}, file_size={file_size})"
        )
    if names_length < count * 2:
        raise CorruptArchiveError(
            f"DAT/ACHV names table too small for {count} non-empty entries (names_length={names_length})"
        )

    data_start = names_offset + names_length
    if data_start > file_size:
        raise CorruptArchiveError(
            f"DAT/ACHV names table extends beyond file (data_start={data_start}, file_size={file_size})"
        )

    return count, names_offset, names_length, data_start


def _read_entries(reader: BinaryReader) -> list[Entry]:
    """Parse and strictly validate the ACHV index and null-terminated names table."""
    file_size = reader.length
    count, names_offset, names_length, data_start = _read_header(reader)

    raw_index = reader.read_exact(count * ENTRY_RECORD_SIZE)
    raw_names = reader.read_exact(names_length)

    entries: list[Entry] = []
    name_pos = 0
    for idx, (offset, size, _reserved0, _reserved1) in enumerate(
        struct.iter_unpack("<IIII", raw_index)
    ):
        if size > 0 and offset < data_start:
            raise CorruptArchiveError(
                f"DAT/ACHV entry #{idx} offset {offset} overlaps metadata (data_start={data_start})"
            )
        if offset > file_size or size > file_size - offset:
            raise CorruptArchiveError(
                f"DAT/ACHV entry #{idx} extends beyond file "
                f"(offset={offset}, size={size}, file_size={file_size})"
            )

        nul = raw_names.find(b"\x00", name_pos)
        if nul == -1:
            raise CorruptArchiveError(f"DAT/ACHV entry #{idx} name is not null-terminated")
        if nul == name_pos:
            raise CorruptArchiveError(f"DAT/ACHV entry #{idx} has an empty name")

        name = raw_names[name_pos:nul].decode("cp932", errors="replace").replace("\\", "/")
        name_pos = nul + 1

        entries.append(
            Entry(
                name=name,
                size=size,
                packed_size=None,
                offset=offset,
                type=_detect_type(name),
            )
        )

    return entries


@register_format
class AntiqueDatAchvFormat(NativeFormat):
    """An*tique DAT/ACHV resource archive decoder and creator."""

    tag: ClassVar[str] = "DAT/ACHV"
    description: ClassVar[str] = "An*tique resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("dat",)
    aliases: ClassVar[tuple[str, ...]] = ("ACHV", "ANTIQUE/DAT")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for ACHV magic, sane count, bounded index/names tables, and first entry."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            _count, _names_offset, _names_length, data_start = _read_header(reader)
            reader.seek(HEADER_SIZE)
            offset, size = struct.unpack("<II", reader.read_exact(8))
            if size > 0 and offset < data_start:
                return False
            return offset <= reader.length and size <= reader.length - offset
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the DAT/ACHV archive directory and return metadata and entries."""
        entries = _read_entries(reader)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract raw uncompressed entry bytes with strict bounds checks."""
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
                f"Entry '{entry.name}' extends beyond DAT/ACHV archive bounds "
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
        """Create a new uncompressed DAT/ACHV archive."""
        count = len(files)
        if count <= 0 or count >= MAX_ACHV_ENTRIES:
            raise ValueError(
                f"DAT/ACHV entry count must be between 1 and {MAX_ACHV_ENTRIES - 1}"
            )

        encoded_items: list[tuple[bytes, bytes]] = []
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name or "\x00" in clean_name:
                raise ValueError(f"Invalid DAT/ACHV entry name: {clean_name!r}")
            try:
                raw_name = clean_name.encode("cp932")
            except UnicodeEncodeError as exc:
                raise ValueError(
                    f"DAT/ACHV entry name is not encodable as cp932: {clean_name!r}"
                ) from exc
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > UINT32_MAX:
                raise ValueError(
                    f"DAT/ACHV entry '{clean_name}' exceeds uint32 size limit"
                )
            encoded_items.append((raw_name + b"\x00", payload))

        names_blob = b"".join(raw_name for raw_name, _ in encoded_items)
        names_length = len(names_blob)
        if names_length > UINT32_MAX:
            raise ValueError("DAT/ACHV names table exceeds uint32 length limit")

        data_start = HEADER_SIZE + count * ENTRY_RECORD_SIZE + names_length
        index = bytearray()
        cursor = data_start
        for _raw_name, payload in encoded_items:
            size = len(payload)
            if cursor > UINT32_MAX or size > UINT32_MAX - cursor:
                raise ValueError("DAT/ACHV archive exceeds uint32 offset limit")
            index += struct.pack("<IIII", cursor, size, 0, 0)
            cursor += size

        output.seek(0)
        output.write(struct.pack("<4sIIiI", ACHV_MAGIC, 0, 0, count, names_length))
        output.write(index)
        output.write(names_blob)
        for _raw_name, payload in encoded_items:
            output.write(payload)
