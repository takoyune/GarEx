"""Winters CFP/CAPYBARA resource archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Winters/ArcCFP.cs
- Specification: docs/formats/CFP_CAPYBARA.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

CFP_MAGIC_PREFIX = b"CAPY"
CFP_MAGIC = b"CAPYBARA DAT 002"
CFP_HEADER_SIZE = 0x20
CFP_ENTRY_SIZE = 0x0C
MAX_CFP_ENTRIES = 0x40000  # 262,144 upper bound against malformed name tables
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


def _split_crlf_lines(text: str) -> list[str]:
    """Split text strictly on CRLF, LF, or CR to match .NET StreamReader.ReadLine()."""
    if not text:
        return []
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def _read_header(reader: BinaryReader) -> tuple[int, int]:
    """Validate and parse the 32-byte CFP header, returning (names_offset, names_length)."""
    file_size = reader.length
    if file_size < CFP_HEADER_SIZE:
        raise CorruptArchiveError(
            f"CFP/CAPYBARA archive header truncated (size={file_size})"
        )

    reader.seek(0)
    magic = reader.read_exact(16)
    if not magic.startswith(CFP_MAGIC_PREFIX) or magic != CFP_MAGIC:
        raise CorruptArchiveError(f"Invalid CFP/CAPYBARA magic: {magic!r}")

    _reserved0, names_offset, names_length, _reserved1 = struct.unpack(
        "<IIII", reader.read_exact(16)
    )
    if names_offset < CFP_HEADER_SIZE or names_offset > file_size:
        raise CorruptArchiveError(
            f"CFP/CAPYBARA names_offset {names_offset} out of bounds "
            f"(file_size={file_size})"
        )
    if names_length == 0 or names_length > file_size - names_offset:
        raise CorruptArchiveError(
            f"CFP/CAPYBARA names_length {names_length} out of bounds "
            f"(names_offset={names_offset}, file_size={file_size})"
        )
    return names_offset, names_length


@register_format
class CfpCapybaraFormat(NativeFormat):
    """Winters resource archive (`CFP/CAPYBARA`, `.cfp`) decoder and creator."""

    tag: ClassVar[str] = "CFP/CAPYBARA"
    description: ClassVar[str] = "Winters resource archive"
    extensions: ClassVar[tuple[str, ...]] = (".cfp",)
    aliases: ClassVar[tuple[str, ...]] = ("CAPYBARA/CFP",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for `CAPY` / `CAPYBARA DAT 002` magic and valid directory structure."""
        if reader.length < CFP_HEADER_SIZE:
            return False
        try:
            reader.seek(0)
            magic = reader.read_exact(16)
            if not magic.startswith(CFP_MAGIC_PREFIX) or magic != CFP_MAGIC:
                return False
            _reserved0, names_offset, names_length, _reserved1 = struct.unpack(
                "<IIII", reader.read_exact(16)
            )
            file_size = reader.length
            if names_offset < CFP_HEADER_SIZE + CFP_ENTRY_SIZE or names_offset > file_size:
                return False
            if names_length == 0 or names_length > file_size - names_offset:
                return False

            reader.seek(names_offset)
            names_text = reader.read_exact(names_length).decode("cp932", errors="replace")
            index_offset = CFP_HEADER_SIZE
            for name in _split_crlf_lines(names_text):
                if index_offset >= names_offset:
                    break
                if index_offset + CFP_ENTRY_SIZE > names_offset:
                    return False
                if name:
                    reader.seek(index_offset)
                    offset, size, _reserved = struct.unpack(
                        "<III", reader.read_exact(CFP_ENTRY_SIZE)
                    )
                    if offset > file_size or size > file_size - offset:
                        return False
                    if size > 0 and offset < CFP_HEADER_SIZE:
                        return False
                    return True
                index_offset += CFP_ENTRY_SIZE
            return False
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the CFP/CAPYBARA index and names tables."""
        file_size = reader.length
        names_offset, names_length = _read_header(reader)

        reader.seek(names_offset)
        names_text = reader.read_exact(names_length).decode("cp932", errors="replace")
        lines = _split_crlf_lines(names_text)

        entries: list[Entry] = []
        index_offset = CFP_HEADER_SIZE
        for line_idx, name in enumerate(lines):
            if index_offset >= names_offset:
                break
            if line_idx >= MAX_CFP_ENTRIES:
                raise CorruptArchiveError(
                    f"CFP/CAPYBARA entry count exceeds limit ({MAX_CFP_ENTRIES})"
                )
            if index_offset + CFP_ENTRY_SIZE > names_offset:
                raise CorruptArchiveError(
                    f"CFP/CAPYBARA index entry at 0x{index_offset:X} overlaps names table "
                    f"(names_offset=0x{names_offset:X})"
                )
            if name:
                reader.seek(index_offset)
                offset, size, _reserved = struct.unpack(
                    "<III", reader.read_exact(CFP_ENTRY_SIZE)
                )
                if offset > file_size or size > file_size - offset:
                    raise CorruptArchiveError(
                        f"CFP/CAPYBARA entry '{name}' extends beyond file "
                        f"(offset={offset}, size={size}, file_size={file_size})"
                    )
                if size > 0 and offset < CFP_HEADER_SIZE:
                    raise CorruptArchiveError(
                        f"CFP/CAPYBARA entry '{name}' offset {offset} overlaps header"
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
            index_offset += CFP_ENTRY_SIZE

        if not entries:
            raise CorruptArchiveError("CFP/CAPYBARA archive contains no valid entries")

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
                f"Negative size {entry.size} for CFP/CAPYBARA entry '{entry.name}'"
            )
        if entry.size == 0:
            return b""
        if (
            entry.offset < 0
            or entry.offset > reader.length
            or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"CFP/CAPYBARA entry '{entry.name}' extends beyond archive bounds "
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
        """Create a new CFP/CAPYBARA archive."""
        count = len(files)
        if count <= 0 or count >= MAX_CFP_ENTRIES:
            raise ValueError(
                f"CFP/CAPYBARA entry count must be between 1 and {MAX_CFP_ENTRIES - 1}"
            )

        clean_names: list[str] = []
        payloads: list[bytes] = []
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name or not clean_name.strip():
                raise ValueError(f"CFP/CAPYBARA entry name cannot be empty: {rel_path!r}")
            if "\r" in clean_name or "\n" in clean_name:
                raise ValueError(
                    f"CFP/CAPYBARA entry name cannot contain newlines: {rel_path!r}"
                )
            # Validate CP932 encodability before reading/writing payloads.
            clean_name.encode("cp932")
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > _MAX_U32:
                raise ValueError(
                    f"CFP/CAPYBARA entry '{clean_name}' exceeds uint32 size limit"
                )
            clean_names.append(clean_name)
            payloads.append(payload)

        names_bytes = "\r\n".join(clean_names).encode("cp932") + b"\r\n"
        names_offset = CFP_HEADER_SIZE + count * CFP_ENTRY_SIZE
        names_length = len(names_bytes)
        data_offset = names_offset + names_length
        if names_offset > _MAX_U32 or names_length > _MAX_U32 or data_offset > _MAX_U32:
            raise ValueError("CFP/CAPYBARA table exceeds uint32 offset/size limit")

        index_table = bytearray(count * CFP_ENTRY_SIZE)
        cur_offset = data_offset
        for idx, payload in enumerate(payloads):
            if cur_offset > _MAX_U32 or len(payload) > _MAX_U32 - cur_offset:
                raise ValueError("CFP/CAPYBARA archive offset exceeds uint32 limit")
            struct.pack_into(
                "<III", index_table, idx * CFP_ENTRY_SIZE, cur_offset, len(payload), 0
            )
            cur_offset += len(payload)

        header = struct.pack("<16sIIII", CFP_MAGIC, 0, names_offset, names_length, 0)
        output.seek(0)
        output.write(header)
        output.write(index_table)
        output.write(names_bytes)
        for payload in payloads:
            output.write(payload)
