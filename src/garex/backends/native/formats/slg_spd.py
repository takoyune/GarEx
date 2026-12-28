"""SLG system audio archive (SPD/SLG) format implementation (Pure Python).

Reference:
- Upstream C# implementation: https://github.com/morkt/GARbro/blob/master/ArcFormats/Slg/ArcSPD.cs
- Specification: docs/formats/SPD_SLG.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_SPL_MAGIC = b"SFP\x00"
_INDEX_OFFSET = 0x20
_MIN_SPL_SIZE = _INDEX_OFFSET + 4
_ENTRY_SIZE = 0x10
_MAX_ENTRY_COUNT = 0x40000
_CACHE_KEY_INDEX = "slg_spd.index"


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("wav", "ogg", "mp3", "flac", "pcm", "adp", "snd"):
        return "audio"
    if ext in ("bmp", "png", "jpg", "jpeg", "tga"):
        return "image"
    return "unknown"


def _find_spl_path(archive_path: Path) -> Path | None:
    """Locate the companion .SPL index file for an archive path."""
    if archive_path.suffix.lower() == ".spl":
        return None

    for ext in (".SPL", ".spl"):
        candidate = archive_path.with_suffix(ext)
        if candidate.is_file():
            return candidate

    parent = archive_path.parent
    if not parent.is_dir():
        return None

    target_stem = archive_path.stem.lower()
    for item in parent.iterdir():
        if item.is_file() and item.suffix.lower() == ".spl" and item.stem.lower() == target_stem:
            return item
    return None


def _parse_spl_index(index_path: Path, archive_length: int, archive_name: str) -> list[tuple[str, int, int]]:
    """Parse and validate a companion .SPL index file."""
    try:
        data = index_path.read_bytes()
    except OSError as exc:
        raise CorruptArchiveError(f"Failed to read companion SPL index '{index_path.name}': {exc}") from exc

    spl_len = len(data)
    if spl_len < _MIN_SPL_SIZE:
        raise CorruptArchiveError(
            f"Companion SPL index '{index_path.name}' is truncated ({spl_len} bytes)"
        )

    magic = data[:4]
    if magic != _SPL_MAGIC:
        raise CorruptArchiveError(
            f"Invalid SPL signature in '{index_path.name}': {magic!r}"
        )

    align = struct.unpack_from("<I", data, 0x0C)[0]
    if align == 0:
        raise CorruptArchiveError(
            f"Invalid zero alignment in SPL index '{index_path.name}'"
        )

    names_offset = struct.unpack_from("<I", data, _INDEX_OFFSET)[0]
    if names_offset <= _INDEX_OFFSET or names_offset > spl_len:
        raise CorruptArchiveError(
            f"Invalid names offset {names_offset:#x} in SPL index '{index_path.name}' (size {spl_len:#x})"
        )

    count = (names_offset - _INDEX_OFFSET) // _ENTRY_SIZE
    if count <= 0 or count >= _MAX_ENTRY_COUNT:
        raise CorruptArchiveError(
            f"Invalid entry count {count} in SPL index '{index_path.name}'"
        )

    records: list[tuple[str, int, int]] = []
    rec_off = _INDEX_OFFSET
    for i in range(count):
        if rec_off + _ENTRY_SIZE > spl_len:
            raise CorruptArchiveError(
                f"SPL index '{index_path.name}' truncated while reading entry {i}"
            )
        name_offset, size, offset_blocks = struct.unpack_from("<III", data, rec_off)
        if name_offset >= spl_len:
            raise CorruptArchiveError(
                f"Entry {i} name offset {name_offset:#x} out of bounds in SPL index '{index_path.name}'"
            )

        null_pos = data.find(b"\x00", name_offset)
        raw_name = data[name_offset:null_pos] if null_pos != -1 else data[name_offset:]
        name = raw_name.decode("cp932", errors="replace")
        if not name.strip():
            raise CorruptArchiveError(
                f"Empty or whitespace filename for entry {i} in SPL index '{index_path.name}'"
            )

        offset = offset_blocks * align
        if archive_length >= 0 and (offset > archive_length or size > archive_length - offset):
            raise CorruptArchiveError(
                f"Entry '{name}' ({offset}+{size}) extends beyond archive '{archive_name}' ({archive_length})"
            )

        records.append((name, size, offset))
        rec_off += _ENTRY_SIZE

    return records


def _load_index(reader: BinaryReader, path: Path) -> list[tuple[str, int, int]]:
    """Load and cache parsed SPL index records on ``reader.cache``."""
    cached = reader.cache.get(_CACHE_KEY_INDEX)
    if cached is not None:
        return cached

    if path.suffix.lower() == ".spl":
        raise CorruptArchiveError(f"'{path.name}' is an SPL index file, not an SPD archive")

    spl_path = _find_spl_path(path)
    if spl_path is None:
        raise CorruptArchiveError(f"Companion SPL index file not found for '{path.name}'")

    records = _parse_spl_index(spl_path, reader.length, path.name)
    reader.cache[_CACHE_KEY_INDEX] = records
    return records


@register_format
class SlgSpdFormat(NativeFormat):
    """SLG system audio archive (.spd) backed by a companion .SPL index."""

    tag: ClassVar[str] = "SPD/SLG"
    description: ClassVar[str] = "SLG system audio archive"
    extensions: ClassVar[tuple[str, ...]] = ("spd",)
    aliases: ClassVar[tuple[str, ...]] = ()
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for a valid companion .SPL index file matching this archive."""
        path = reader.path
        if path is None or path.suffix.lower() == ".spl":
            return False

        try:
            _load_index(reader, path)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse companion .SPL index and return archive metadata and entries."""
        records = _load_index(reader, path)
        entries = [
            Entry(
                name=name,
                size=size,
                packed_size=None,
                offset=offset,
                type=_detect_type(name),
            )
            for name, size, offset in records
        ]
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read a raw uncompressed entry payload from the SPD archive."""
        if entry.offset < 0 or entry.size < 0:
            raise CorruptArchiveError(
                f"Invalid negative offset/size for entry '{entry.name}': {entry.offset}/{entry.size}"
            )
        if reader.length >= 0 and (entry.offset > reader.length or entry.size > reader.length - entry.offset):
            raise CorruptArchiveError(
                f"Entry '{entry.name}' ({entry.offset}+{entry.size}) exceeds archive size ({reader.length})"
            )
        if entry.size == 0:
            return b""

        reader.seek(entry.offset)
        return reader.read_exact(entry.size)
