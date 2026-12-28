"""Winters DAT/CAPYBARA resource archive decoder (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Winters/ArcDAT.cs
- Specification: docs/formats/DAT_CAPYBARA.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

DAT_MAGIC_PREFIX = b"CAPY"
DAT_MAGIC = b"CAPYBARA DAT 001"
DAT_HEADER_SIZE = 0x18
DAT_ENTRY_SIZE = 0x08
DAT_END_SENTINEL = ":END"
MAX_DAT_ENTRIES = 0x40000  # 262,144 upper bound against malformed name tables


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("bmp", "png", "jpg", "jpeg", "tga", "dds"):
        return "image"
    if ext in ("wav", "ogg", "mp3", "flac"):
        return "audio"
    if ext in ("txt", "scr", "ks", "xml", "json"):
        return "script"
    return "unknown"


def _split_lines(text: str) -> list[str]:
    """Split text on CRLF, LF, or CR to match .NET StreamReader.ReadLine()."""
    if not text:
        return []
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def _read_header(reader: BinaryReader) -> tuple[int, int]:
    """Validate and parse the 24-byte DAT/CAPYBARA header."""
    file_size = reader.length
    if file_size < DAT_HEADER_SIZE:
        raise CorruptArchiveError(
            f"DAT/CAPYBARA archive header truncated (size={file_size})"
        )

    reader.seek(0)
    magic = reader.read_exact(16)
    if not magic.startswith(DAT_MAGIC_PREFIX) or magic != DAT_MAGIC:
        raise CorruptArchiveError(f"Invalid DAT/CAPYBARA magic: {magic!r}")

    names_offset, names_length = struct.unpack("<II", reader.read_exact(8))
    if names_offset < DAT_HEADER_SIZE or names_offset > file_size:
        raise CorruptArchiveError(
            f"DAT/CAPYBARA names_offset {names_offset} out of bounds "
            f"(file_size={file_size})"
        )
    if names_length == 0 or names_length > file_size - names_offset:
        raise CorruptArchiveError(
            f"DAT/CAPYBARA names_length {names_length} out of bounds "
            f"(names_offset={names_offset}, file_size={file_size})"
        )
    return names_offset, names_length


@register_format
class DatCapybaraFormat(NativeFormat):
    """Winters resource archive (`DAT/CAPYBARA`, `.dat`) decoder."""

    tag: ClassVar[str] = "DAT/CAPYBARA"
    description: ClassVar[str] = "Winters resource archive"
    extensions: ClassVar[tuple[str, ...]] = (".dat",)
    aliases: ClassVar[tuple[str, ...]] = ()
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for `CAPYBARA DAT 001` magic and valid directory structure."""
        if reader.length < DAT_HEADER_SIZE:
            return False
        try:
            reader.seek(0)
            magic = reader.read_exact(16)
            if not magic.startswith(DAT_MAGIC_PREFIX) or magic != DAT_MAGIC:
                return False
            names_offset, names_length = struct.unpack("<II", reader.read_exact(8))
            file_size = reader.length
            if names_offset < DAT_HEADER_SIZE + DAT_ENTRY_SIZE or names_offset > file_size:
                return False
            if names_length == 0 or names_length > file_size - names_offset:
                return False

            reader.seek(names_offset)
            names_text = reader.read_exact(names_length).decode("cp932", errors="replace")
            index_offset = DAT_HEADER_SIZE
            for name in _split_lines(names_text):
                if index_offset >= names_offset or name == DAT_END_SENTINEL:
                    break
                if index_offset + DAT_ENTRY_SIZE > names_offset:
                    return False
                if name:
                    reader.seek(index_offset)
                    offset, size = struct.unpack("<II", reader.read_exact(DAT_ENTRY_SIZE))
                    if offset > file_size or size > file_size - offset:
                        return False
                    if size > 0 and offset < DAT_HEADER_SIZE:
                        return False
                    return True
                index_offset += DAT_ENTRY_SIZE
            return False
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the DAT/CAPYBARA index and CP932 names tables."""
        file_size = reader.length
        names_offset, names_length = _read_header(reader)

        reader.seek(names_offset)
        names_text = reader.read_exact(names_length).decode("cp932", errors="replace")
        lines = _split_lines(names_text)

        entries: list[Entry] = []
        index_offset = DAT_HEADER_SIZE
        for line_idx, name in enumerate(lines):
            if index_offset >= names_offset:
                break
            if name == DAT_END_SENTINEL:
                break
            if line_idx >= MAX_DAT_ENTRIES:
                raise CorruptArchiveError(
                    f"DAT/CAPYBARA entry count exceeds limit ({MAX_DAT_ENTRIES})"
                )
            if index_offset + DAT_ENTRY_SIZE > names_offset:
                raise CorruptArchiveError(
                    f"DAT/CAPYBARA index entry at 0x{index_offset:X} overlaps names table "
                    f"(names_offset=0x{names_offset:X})"
                )
            if name:
                reader.seek(index_offset)
                offset, size = struct.unpack("<II", reader.read_exact(DAT_ENTRY_SIZE))
                if offset > file_size or size > file_size - offset:
                    raise CorruptArchiveError(
                        f"DAT/CAPYBARA entry '{name}' extends beyond file "
                        f"(offset={offset}, size={size}, file_size={file_size})"
                    )
                if size > 0 and offset < DAT_HEADER_SIZE:
                    raise CorruptArchiveError(
                        f"DAT/CAPYBARA entry '{name}' offset {offset} overlaps header"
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
            index_offset += DAT_ENTRY_SIZE

        if not entries:
            raise CorruptArchiveError("DAT/CAPYBARA archive contains no valid entries")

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
                f"Negative size {entry.size} for DAT/CAPYBARA entry '{entry.name}'"
            )
        if entry.size == 0:
            return b""
        if (
            entry.offset < 0
            or entry.offset > reader.length
            or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"DAT/CAPYBARA entry '{entry.name}' extends beyond archive bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )
        reader.seek(entry.offset)
        return reader.read_exact(entry.size)
