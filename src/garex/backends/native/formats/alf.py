"""Eushully ALF (.alf) archive format implementation (Pure Python).

Eushully archives store raw resource payloads while the directory index lives
in a companion metadata file (``sys4ini.bin``, ``sys3ini.bin``, or ``<name>.AAI``).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Eushully/ArcALF.cs
- Specification: docs/formats/ALF.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE, BinaryReader
from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_MAX_SANE_COUNT = 0x40000
_ARC_NAME_SIZE = 0x100
_ENTRY_NAME_SIZE = 0x40
_ENTRY_RECORD_SIZE = _ENTRY_NAME_SIZE + 16  # name (0x40) + arc_id + file_num + offset + size

_S4AC_OFFSET = 0x114
_S4IC_OFFSET = 0x134
_S3IN_OFFSET = 0x12C


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("agf", "bmp", "png", "jpg", "jpeg"):
        return "image"
    if ext in ("wav", "ogg", "mp3", "aog"):
        return "audio"
    if ext in ("scr", "txt", "bin"):
        return "script"
    return "unknown"


def _candidate_index_names(alf_name: str) -> tuple[str, ...]:
    """Return companion index filenames in upstream lookup order."""
    stem = Path(alf_name).stem
    return ("sys4ini.bin", "sys3ini.bin", f"{stem}.AAI")


def _find_existing_index_paths(alf_path: Path) -> list[Path]:
    """Locate existing companion index files next to ``alf_path``."""
    parent = alf_path.parent
    found: list[Path] = []
    seen: set[str] = set()
    for name in _candidate_index_names(alf_path.name):
        candidate = parent / name
        if candidate.is_file():
            key = str(candidate).lower()
            if key not in seen:
                seen.add(key)
                found.append(candidate)
    return found


def _decode_fixed_cstring(data: bytes, encoding: str = "cp932") -> str:
    return data.split(b"\x00", 1)[0].decode(encoding, errors="replace")


def _parse_sys_ini(raw_index: bytes, ini_name: str) -> dict[str, list[Entry]]:
    """Parse an uncompressed Eushully sys*ini index table into archive -> entries."""
    idx_len = len(raw_index)
    if idx_len < 4:
        raise CorruptArchiveError(f"Truncated ALF index header in '{ini_name}'")

    pos = 0
    (arc_count,) = struct.unpack_from("<i", raw_index, pos)
    pos += 4
    if arc_count <= 0 or arc_count > _MAX_SANE_COUNT:
        raise CorruptArchiveError(f"Invalid ALF archive count {arc_count} in '{ini_name}'")

    arc_table_bytes = arc_count * _ARC_NAME_SIZE
    if pos + arc_table_bytes + 4 > idx_len:
        raise CorruptArchiveError(f"Truncated ALF archive name table in '{ini_name}'")

    file_table: dict[str, list[Entry]] = {}
    arc_list: list[list[Entry]] = []
    for _ in range(arc_count):
        arc_name = _decode_fixed_cstring(raw_index[pos : pos + _ARC_NAME_SIZE])
        pos += _ARC_NAME_SIZE
        entry_list: list[Entry] = []
        file_table[arc_name.lower()] = entry_list
        arc_list.append(entry_list)

    (file_count,) = struct.unpack_from("<i", raw_index, pos)
    pos += 4
    if file_count <= 0 or file_count > _MAX_SANE_COUNT:
        raise CorruptArchiveError(f"Invalid ALF entry count {file_count} in '{ini_name}'")

    if pos + file_count * _ENTRY_RECORD_SIZE > idx_len:
        raise CorruptArchiveError(f"Truncated ALF entry table in '{ini_name}'")

    for _ in range(file_count):
        name = _decode_fixed_cstring(raw_index[pos : pos + _ENTRY_NAME_SIZE])
        pos += _ENTRY_NAME_SIZE
        arc_id, _file_num, offset, size = struct.unpack_from("<iiII", raw_index, pos)
        pos += 16

        if arc_id < 0 or arc_id >= arc_count:
            raise CorruptArchiveError(
                f"ALF entry '{name}' references out-of-range arc_id {arc_id} in '{ini_name}'"
            )

        if name == "@":
            continue

        arc_list[arc_id].append(
            Entry(
                name=name,
                size=size,
                packed_size=None,
                offset=offset,
                type=_detect_type(name),
            )
        )

    return file_table


def _load_index_file(ini_path: Path, reader: BinaryReader) -> dict[str, list[Entry]]:
    """Read, decompress (if needed), and parse a companion ALF index file.

    Caches parsed tables inside ``reader.cache`` (never on the format singleton).
    """
    try:
        stat = ini_path.stat()
    except OSError as exc:
        raise CorruptArchiveError(f"Cannot access ALF index '{ini_path.name}': {exc}") from exc

    if stat.st_size > DEFAULT_MAX_DECOMPRESS_SIZE:
        raise CorruptArchiveError(
            f"ALF index file '{ini_path.name}' exceeds maximum allowed size ({DEFAULT_MAX_DECOMPRESS_SIZE} bytes)"
        )

    cache_key = ("alf_index", str(ini_path).lower(), stat.st_size, stat.st_mtime_ns)
    cached = reader.cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        data = ini_path.read_bytes()
    except OSError as exc:
        raise CorruptArchiveError(f"Cannot read ALF index '{ini_path.name}': {exc}") from exc

    if len(data) < 4:
        raise CorruptArchiveError(f"Truncated ALF index file '{ini_path.name}'")

    magic = data[:4]
    if magic in (b"S4AC", b"S4IC", b"S3IC"):
        header_offset = _S4AC_OFFSET if magic == b"S4AC" else _S4IC_OFFSET
        if header_offset + 4 > len(data):
            raise CorruptArchiveError(
                f"Truncated {magic.decode('ascii')} header in '{ini_path.name}'"
            )
        (packed_size,) = struct.unpack_from("<I", data, header_offset)
        payload_start = header_offset + 4
        if packed_size == 0 or payload_start + packed_size > len(data):
            raise CorruptArchiveError(
                f"Invalid LZSS packed_size {packed_size} in '{ini_path.name}'"
            )
        packed = data[payload_start : payload_start + packed_size]
        raw_index = decompress_lzss(packed)
    elif magic == b"S3IN":
        if _S3IN_OFFSET >= len(data):
            raise CorruptArchiveError(f"Truncated S3IN index in '{ini_path.name}'")
        raw_index = data[_S3IN_OFFSET:]
    else:
        raise CorruptArchiveError(
            f"Unsupported ALF index signature {magic!r} in '{ini_path.name}'"
        )

    table = _parse_sys_ini(raw_index, ini_path.name)
    reader.cache[cache_key] = table
    return table


def _validate_entries(entries: list[Entry], arc_length: int, arc_name: str) -> None:
    """Validate that all entry offsets and sizes stay within the archive file."""
    if arc_length < 0:
        return
    for entry in entries:
        if entry.offset < 0 or entry.size < 0 or entry.offset + entry.size > arc_length:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' (offset=0x{entry.offset:X}, size={entry.size}) "
                f"exceeds archive size {arc_length} in '{arc_name}'"
            )


@register_format
class EushullyAlfFormat(NativeFormat):
    """Eushully ALF resource archive decoder (requires companion index file)."""

    tag: ClassVar[str] = "ALF"
    description: ClassVar[str] = "Eushully resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("alf",)
    aliases: ClassVar[tuple[str, ...]] = ("EUSHULLY/ALF",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe by verifying a companion index exists and lists this archive filename."""
        stream_name = reader.stream_name
        if not stream_name:
            return False
        alf_path = Path(stream_name)
        target_key = alf_path.name.lower()

        for ini_path in _find_existing_index_paths(alf_path):
            try:
                table = _load_index_file(ini_path, reader)
            except CorruptArchiveError:
                continue
            entries = table.get(target_key)
            if entries is not None:
                return True
        return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse companion index and return entries belonging to ``path``."""
        stream_name = reader.stream_name
        alf_path = Path(path) if path else (Path(stream_name) if stream_name else Path())
        target_key = alf_path.name.lower()

        candidates = _find_existing_index_paths(alf_path)
        if not candidates:
            raise CorruptArchiveError(
                f"Missing companion index (sys4ini.bin/sys3ini.bin/.AAI) for ALF archive '{alf_path.name}'"
            )

        for ini_path in candidates:
            table = _load_index_file(ini_path, reader)
            entries = table.get(target_key)
            if entries is not None:
                _validate_entries(entries, reader.length, alf_path.name)
                info = ArchiveInfo(
                    format=self.tag,
                    description=self.description,
                    count=len(entries),
                    backend="native",
                )
                return info, list(entries)

        raise CorruptArchiveError(
            f"ALF archive '{alf_path.name}' not listed in companion index"
        )

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read raw payload bytes for a single ALF entry."""
        if entry.size == 0:
            return b""
        if entry.offset < 0 or entry.size < 0:
            raise CorruptArchiveError(
                f"Invalid bounds for ALF entry '{entry.name}': offset={entry.offset}, size={entry.size}"
            )
        if reader.length >= 0 and entry.offset + entry.size > reader.length:
            raise CorruptArchiveError(
                f"ALF entry '{entry.name}' extends beyond archive boundary "
                f"(offset=0x{entry.offset:X}, size={entry.size}, file={reader.length})"
            )
        reader.seek(entry.offset)
        return reader.read_exact(entry.size)
