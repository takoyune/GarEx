"""DJSYSTEM engine DAT/DJSYSTEM (.dat) archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/DjSystem/ArcDAT.cs
- Specification: docs/formats/DAT_DJSYSTEM.md
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

DJSYSTEM_MAGIC = b"FILECMB-DATA-LIST-IN\n"
LIST_END_MARKER = b"LIST-END"
LIST_END_LINE = b"LIST-END\n"

DJCODE_MAGIC = b"DJCODE NLINE-"
DJCODE_ENCODE_SUFFIX = b"ENCODE\n"
DJCODE_NO_ENCODE_SUFFIX = b"NO-ENCODE\n"
DJCODE_ENCODE_PREFIX = DJCODE_MAGIC + DJCODE_ENCODE_SUFFIX
DJCODE_NO_ENCODE_PREFIX = DJCODE_MAGIC + DJCODE_NO_ENCODE_SUFFIX

UINT32_MAX = 0xFFFFFFFF
MAX_DJSYSTEM_ENTRIES = 0x40000  # 262,144 entries sanity cap
MAX_INDEX_LINE_BYTES = 4096
MAX_INDEX_BYTES = 16 * 1024 * 1024  # 16 MiB cap on text index scan
_READ_CHUNK_SIZE = 4096

_INDEX_ENTRY_RE = re.compile(r"^(\S+)\t([0-9]+)\s*\t([0-9]+)")

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp", "tex"})
_AUDIO_EXTS = frozenset({"vic", "wav", "ogg", "mp3", "flac", "opus", "m4a", "wma"})
_SCRIPT_EXTS = frozenset({"txt", "scr", "ks", "xml", "json", "csv", "ini", "lua"})


def _detect_type(name: str) -> str:
    """Detect entry type from filename extension ('.vic' is always 'audio')."""
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


def _iter_index_lines(reader: BinaryReader, start_pos: int) -> tuple[list[tuple[str, int, int]], int]:
    """Read and parse cp932 index lines starting at ``start_pos``.

    Reads in bounded chunks so large archives are never buffered into memory.
    Returns ``(raw_entries, index_end_offset)`` where each raw entry is
    ``(name, start, end)``.
    """
    file_size = reader.length
    reader.seek(start_pos)
    pos = start_pos
    buf = bytearray()
    eof = False
    raw_entries: list[tuple[str, int, int]] = []
    index_end = start_pos

    while True:
        # Locate the next line terminator (LF or CR) in the buffer.
        nl_idx = -1
        for i, b in enumerate(buf):
            if b == 0x0A or b == 0x0D:
                nl_idx = i
                break

        if nl_idx == -1 and not eof:
            if len(buf) > MAX_INDEX_LINE_BYTES:
                raise CorruptArchiveError(
                    f"DAT/DJSYSTEM index line exceeds maximum length ({MAX_INDEX_LINE_BYTES} bytes)"
                )
            remaining = file_size - pos
            if remaining <= 0:
                eof = True
            else:
                chunk = reader.read_exact(min(_READ_CHUNK_SIZE, remaining))
                pos += len(chunk)
                buf.extend(chunk)
                if pos >= file_size:
                    eof = True
            continue

        if nl_idx == -1:
            if not buf:
                index_end = pos - len(buf)
                break
            line_bytes = bytes(buf)
            line_consumed = len(buf)
            buf.clear()
        else:
            line_bytes = bytes(buf[:nl_idx])
            if buf[nl_idx] == 0x0D:
                if nl_idx + 1 < len(buf):
                    line_consumed = nl_idx + 2 if buf[nl_idx + 1] == 0x0A else nl_idx + 1
                elif not eof and pos < file_size:
                    # Peek one byte to handle CRLF split across chunk boundaries.
                    nxt = reader.read_exact(1)
                    pos += 1
                    buf.extend(nxt)
                    if pos >= file_size:
                        eof = True
                    line_consumed = nl_idx + 2 if nxt == b"\n" else nl_idx + 1
                else:
                    line_consumed = nl_idx + 1
            else:
                line_consumed = nl_idx + 1
            del buf[:line_consumed]

        line_start_in_file = pos - len(buf) - line_consumed
        line_end_in_file = pos - len(buf)
        if line_end_in_file - start_pos > MAX_INDEX_BYTES:
            raise CorruptArchiveError(
                f"DAT/DJSYSTEM index exceeds maximum size ({MAX_INDEX_BYTES} bytes)"
            )
        if len(line_bytes) > MAX_INDEX_LINE_BYTES:
            raise CorruptArchiveError(
                f"DAT/DJSYSTEM index line exceeds maximum length ({MAX_INDEX_LINE_BYTES} bytes)"
            )

        if line_bytes == LIST_END_MARKER:
            index_end = line_end_in_file
            break

        try:
            line = line_bytes.decode("cp932")
        except UnicodeDecodeError as exc:
            raise CorruptArchiveError(
                f"DAT/DJSYSTEM index line at offset {line_start_in_file} is not valid cp932"
            ) from exc

        match = _INDEX_ENTRY_RE.match(line)
        if not match:
            raise CorruptArchiveError(
                f"Malformed DAT/DJSYSTEM index line at offset {line_start_in_file}: {line!r}"
            )

        name = match.group(1)
        start = int(match.group(2))
        end = int(match.group(3))
        if start > UINT32_MAX or end > UINT32_MAX:
            raise CorruptArchiveError(
                f"DAT/DJSYSTEM entry '{name}' exceeds uint32 offset range ({start}..{end})"
            )
        raw_entries.append((name, start, end))
        if len(raw_entries) >= MAX_DJSYSTEM_ENTRIES:
            raise CorruptArchiveError(
                f"DAT/DJSYSTEM entry count exceeds limit ({MAX_DJSYSTEM_ENTRIES})"
            )
        index_end = line_end_in_file

    return raw_entries, index_end


def _read_entries(reader: BinaryReader) -> tuple[list[Entry], int]:
    """Parse and strictly validate the DAT/DJSYSTEM header and text index."""
    file_size = reader.length
    magic_len = len(DJSYSTEM_MAGIC)
    if file_size < magic_len:
        raise CorruptArchiveError(
            f"DAT/DJSYSTEM archive header truncated (size={file_size})"
        )

    reader.seek(0)
    magic = reader.read_exact(magic_len)
    if magic != DJSYSTEM_MAGIC:
        raise CorruptArchiveError(f"Invalid DAT/DJSYSTEM magic: {magic!r}")

    raw_entries, index_end = _iter_index_lines(reader, magic_len)
    if not raw_entries:
        raise CorruptArchiveError("DAT/DJSYSTEM archive contains no entries")

    entries: list[Entry] = []
    for idx, (name, start, end) in enumerate(raw_entries):
        if end < start:
            raise CorruptArchiveError(
                f"DAT/DJSYSTEM entry #{idx} '{name}' has inverted range "
                f"(start={start}, end={end})"
            )
        size = end - start
        if start > file_size or size > file_size - start:
            raise CorruptArchiveError(
                f"DAT/DJSYSTEM entry #{idx} '{name}' extends beyond file "
                f"(offset={start}, size={size}, file_size={file_size})"
            )
        if size > 0 and start < index_end:
            raise CorruptArchiveError(
                f"DAT/DJSYSTEM entry #{idx} '{name}' offset {start} overlaps header/index "
                f"(index_end={index_end})"
            )
        entries.append(
            Entry(
                name=name,
                size=size,
                packed_size=None,
                offset=start,
                type=_detect_type(name),
            )
        )

    return entries, index_end


def _decode_djcode(raw: bytes) -> bytes:
    """Decode optional ``DJCODE NLINE-`` entry payload wrapping."""
    if raw.startswith(DJCODE_ENCODE_PREFIX):
        return bytes(b ^ 0xFF for b in raw[len(DJCODE_ENCODE_PREFIX) :])
    if raw.startswith(DJCODE_NO_ENCODE_PREFIX):
        data = bytearray(raw[len(DJCODE_NO_ENCODE_PREFIX) :])
        i = 0
        length = len(data)
        while i < length:
            if data[i] == 0x0D and i + 1 < length and data[i + 1] == 0x0A:
                i += 2
            else:
                data[i] ^= 0xFF
                i += 1
        return bytes(data)
    return raw


@register_format
class DjSystemDatFormat(NativeFormat):
    """DJSYSTEM engine DAT/DJSYSTEM resource archive decoder and creator."""

    tag: ClassVar[str] = "DAT/DJSYSTEM"
    description: ClassVar[str] = "DJSYSTEM engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("dat",)
    aliases: ClassVar[tuple[str, ...]] = ("DJSYSTEM/DAT",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for ``FILECMB-DATA-LIST-IN\\n`` magic and a valid bounded index."""
        if reader.length < len(DJSYSTEM_MAGIC):
            return False
        try:
            _entries, _index_end = _read_entries(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the DAT/DJSYSTEM archive directory and return metadata and entries."""
        entries, _index_end = _read_entries(reader)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract raw or ``DJCODE NLINE-`` decoded entry bytes with strict bounds checks."""
        if entry.offset < 0 or entry.size < 0:
            raise CorruptArchiveError(
                f"Invalid negative bounds for DAT/DJSYSTEM entry '{entry.name}' "
                f"(offset={entry.offset}, size={entry.size})"
            )
        if entry.size == 0:
            return b""
        if entry.offset > reader.length or entry.size > reader.length - entry.offset:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond DAT/DJSYSTEM archive bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )

        reader.seek(entry.offset)
        raw = reader.read_exact(entry.size)
        return _decode_djcode(raw)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new uncompressed DAT/DJSYSTEM archive."""
        count = len(files)
        if count <= 0 or count >= MAX_DJSYSTEM_ENTRIES:
            raise ValueError(
                f"DAT/DJSYSTEM entry count must be between 1 and {MAX_DJSYSTEM_ENTRIES - 1}"
            )

        encoded_items: list[tuple[bytes, bytes]] = []
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name or "\x00" in clean_name:
                raise ValueError(f"Invalid DAT/DJSYSTEM entry name: {clean_name!r}")
            if any(ch.isspace() for ch in clean_name):
                raise ValueError(
                    f"DAT/DJSYSTEM entry name must not contain whitespace: {clean_name!r}"
                )
            try:
                raw_name = clean_name.encode("cp932")
            except UnicodeEncodeError as exc:
                raise ValueError(
                    f"DAT/DJSYSTEM entry name is not encodable as cp932: {clean_name!r}"
                ) from exc
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > UINT32_MAX:
                raise ValueError(
                    f"DAT/DJSYSTEM entry '{clean_name}' exceeds uint32 size limit"
                )
            encoded_items.append((raw_name, payload))

        data_start = 0
        index_bytes = b""
        for _ in range(16):
            cursor = data_start
            buf = bytearray()
            for raw_name, payload in encoded_items:
                size = len(payload)
                if cursor > UINT32_MAX or size > UINT32_MAX - cursor:
                    raise ValueError("DAT/DJSYSTEM archive exceeds uint32 offset limit")
                start = cursor
                end = cursor + size
                buf += raw_name + b"\t" + str(start).encode("ascii") + b"\t"
                buf += str(end).encode("ascii") + b"\n"
                cursor = end
            new_data_start = len(DJSYSTEM_MAGIC) + len(buf) + len(LIST_END_LINE)
            if new_data_start > UINT32_MAX:
                raise ValueError("DAT/DJSYSTEM index exceeds uint32 offset limit")
            index_bytes = bytes(buf)
            if new_data_start == data_start:
                break
            data_start = new_data_start
        else:
            raise ValueError("DAT/DJSYSTEM index offset calculation failed to converge")

        output.seek(0)
        output.write(DJSYSTEM_MAGIC)
        output.write(index_bytes)
        output.write(LIST_END_LINE)
        for _raw_name, payload in encoded_items:
            output.write(payload)
