"""Studio Miris GLNK/MIRIS resource archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Eternity/ArcGLNK.cs
- Specification: docs/formats/GLNK_MIRIS.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

GLNK_MAGIC = b"GLNK"
HEADER_SIZE = 0x12
DEFAULT_VERSION = 0x6E
MAX_GLNK_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)
INT32_MAX = 0x7FFFFFFF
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


def _entry_tail_size(version: int) -> int:
    """Return the per-entry metadata size after the name bytes."""
    return 12 if version >= DEFAULT_VERSION else 8


def _validate_placement(
    offset: int,
    size: int,
    file_size: int,
    index_offset: int,
    index_end: int,
    label: str,
) -> None:
    """Strictly validate an entry's payload offset and size against file and index bounds."""
    if offset < 0 or size < 0 or offset > file_size or size > file_size - offset:
        raise CorruptArchiveError(
            f"GLNK/MIRIS {label} extends beyond file "
            f"(offset={offset}, size={size}, file_size={file_size})"
        )
    if size > 0:
        if offset < HEADER_SIZE:
            raise CorruptArchiveError(
                f"GLNK/MIRIS {label} offset {offset} overlaps header (header_size={HEADER_SIZE})"
            )
        if not (offset + size <= index_offset or offset >= index_end):
            raise CorruptArchiveError(
                f"GLNK/MIRIS {label} overlaps index table "
                f"(offset={offset}, size={size}, index=[{index_offset}, {index_end}))"
            )


def _read_header(reader: BinaryReader) -> tuple[int, int, int, int, int]:
    """Read and validate the 18-byte GLNK header.

    Returns ``(version, count, index_offset, index_length, tail_size)``.
    Raises ``CorruptArchiveError`` on invalid magic, count, or index bounds.
    """
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"GLNK/MIRIS archive header truncated (size={file_size})")

    reader.seek(0)
    magic, version, count, index_offset, index_length = struct.unpack(
        "<4sHiIi", reader.read_exact(HEADER_SIZE)
    )
    if magic != GLNK_MAGIC:
        raise CorruptArchiveError(f"Invalid GLNK/MIRIS magic: {magic!r}")
    if count <= 0 or count >= MAX_GLNK_ENTRIES:
        raise CorruptArchiveError(f"Invalid GLNK/MIRIS entry count: {count}")
    if index_offset < HEADER_SIZE or index_offset > file_size:
        raise CorruptArchiveError(
            f"GLNK/MIRIS index_offset {index_offset} out of bounds (file_size={file_size})"
        )
    if index_length <= 0 or index_length > file_size - index_offset:
        raise CorruptArchiveError(
            f"GLNK/MIRIS index_length {index_length} out of bounds "
            f"(index_offset={index_offset}, file_size={file_size})"
        )
    tail_size = _entry_tail_size(version)
    return version, count, index_offset, index_length, tail_size


def _read_entries(reader: BinaryReader) -> list[Entry]:
    """Parse and strictly validate the GLNK/MIRIS directory index table."""
    file_size = reader.length
    _version, count, index_offset, index_length, tail_size = _read_header(reader)
    index_end = index_offset + index_length

    reader.seek(index_offset)
    index_data = reader.read_exact(index_length)

    entries: list[Entry] = []
    pos = 0
    for idx in range(count):
        remaining = index_length - pos
        if remaining < 1 + tail_size:
            raise CorruptArchiveError(
                f"GLNK/MIRIS index truncated before entry #{idx} (remaining={remaining})"
            )

        name_length = index_data[pos]
        pos += 1
        if name_length == 0:
            raise CorruptArchiveError(f"GLNK/MIRIS entry #{idx} has an empty name")

        needed = name_length + tail_size
        if index_length - pos < needed:
            raise CorruptArchiveError(
                f"GLNK/MIRIS index truncated inside entry #{idx} "
                f"(needed={needed}, remaining={index_length - pos})"
            )

        raw_name = index_data[pos : pos + name_length]
        pos += name_length
        name = raw_name.decode("cp932", errors="replace").replace("\\", "/")

        offset, size = struct.unpack_from("<II", index_data, pos)
        pos += tail_size

        _validate_placement(
            offset,
            size,
            file_size,
            index_offset,
            index_end,
            f"entry '{name}' (#{idx})",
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

    return entries


@register_format
class GlnkMirisFormat(NativeFormat):
    """Studio Miris GLNK/MIRIS resource archive decoder and creator."""

    tag: ClassVar[str] = "GLNK/MIRIS"
    description: ClassVar[str] = "Studio Miris resource archive"
    extensions: ClassVar[tuple[str, ...]] = (
        "dat",
        "glk",
        "mlk",
        "slk",
        "gl",
        "ml",
        "sl",
        "ets",
        "etg",
        "etm",
    )
    aliases: ClassVar[tuple[str, ...]] = ("GLNK", "ETERNITY/GLNK")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for GLNK magic, valid header bounds, and sane first directory record."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            _version, _count, index_offset, index_length, tail_size = _read_header(reader)
            if index_length < 1 + tail_size:
                return False

            reader.seek(index_offset)
            name_length = reader.read_u8()
            if name_length == 0 or 1 + name_length + tail_size > index_length:
                return False

            reader.seek(index_offset + 1 + name_length)
            offset, size = struct.unpack("<II", reader.read_exact(8))
            _validate_placement(
                offset,
                size,
                reader.length,
                index_offset,
                index_offset + index_length,
                "probe entry #0",
            )
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the GLNK/MIRIS directory index and return archive metadata and entries."""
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
        if (
            entry.offset < HEADER_SIZE
            or entry.offset > reader.length
            or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond GLNK/MIRIS archive bounds "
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
        """Create a new uncompressed GLNK/MIRIS archive (version 0x6E)."""
        count = len(files)
        if count <= 0 or count >= MAX_GLNK_ENTRIES:
            raise ValueError(
                f"GLNK/MIRIS entry count must be between 1 and {MAX_GLNK_ENTRIES - 1}"
            )

        tail_size = _entry_tail_size(DEFAULT_VERSION)
        encoded_items: list[tuple[bytes, bytes]] = []
        index_length = 0

        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name or "\x00" in clean_name:
                raise ValueError(f"Invalid GLNK/MIRIS entry name: {clean_name!r}")
            try:
                raw_name = clean_name.encode("cp932")
            except UnicodeEncodeError as exc:
                raise ValueError(
                    f"GLNK/MIRIS entry name is not encodable as cp932: {clean_name!r}"
                ) from exc
            if len(raw_name) > 255:
                raise ValueError(
                    f"GLNK/MIRIS entry name exceeds 255 bytes when encoded as cp932: {clean_name!r}"
                )

            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > UINT32_MAX:
                raise ValueError(
                    f"GLNK/MIRIS entry '{clean_name}' exceeds uint32 size limit"
                )

            index_length += 1 + len(raw_name) + tail_size
            if index_length > INT32_MAX:
                raise ValueError("GLNK/MIRIS index table exceeds int32 length limit")
            encoded_items.append((raw_name, payload))

        index_offset = HEADER_SIZE
        data_start = index_offset + index_length
        if data_start > UINT32_MAX:
            raise ValueError("GLNK/MIRIS archive header/index exceeds uint32 offset limit")

        index = bytearray()
        cursor = data_start
        for raw_name, payload in encoded_items:
            size = len(payload)
            if cursor > UINT32_MAX or size > UINT32_MAX - cursor:
                raise ValueError("GLNK/MIRIS archive exceeds uint32 offset limit")
            index.append(len(raw_name))
            index.extend(raw_name)
            index.extend(struct.pack("<III", cursor, size, 0))
            cursor += size

        output.seek(0)
        output.write(
            struct.pack("<4sHiIi", GLNK_MAGIC, DEFAULT_VERSION, count, index_offset, index_length)
        )
        output.write(index)
        for _raw_name, payload in encoded_items:
            output.write(payload)
