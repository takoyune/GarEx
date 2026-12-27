"""Valkyria DAT (.dat) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Valkyria/ArcDAT.cs
- Specification: docs/formats/VALKYRIA_DAT.md
"""

from __future__ import annotations

import os
import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("mg2", "bmp", "png", "jpg"):
        return "image"
    if ext in ("wav", "ogg", "mp3"):
        return "audio"
    if ext in ("txt", "scr", "dat"):
        return "script"
    return "unknown"


@register_format
class ValkyriaDatFormat(NativeFormat):
    """Valkyria DAT resource archive format handler."""

    tag: ClassVar[str] = "DAT/VALKYRIA"
    description: ClassVar[str] = "Valkyria resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("dat",)
    aliases: ClassVar[tuple[str, ...]] = ("DAT/VALKYRIA", "VALKYRIA")
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Check if file starts with valid Valkyria index size."""
        if reader.length < 4:
            return False

        try:
            reader.seek(0)
            index_size = reader.read_u32()
            if index_size == 0 or index_size >= reader.length:
                return False

            count = index_size // 0x10C
            if index_size != count * 0x10C or count <= 0:
                return False

            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all entries in the Valkyria DAT archive."""
        file_size = reader.length
        reader.seek(0)
        index_size = reader.read_u32()
        count = index_size // 0x10C

        if index_size != count * 0x10C or count <= 0:
            raise CorruptArchiveError(f"Invalid Valkyria index size: {index_size}")

        base_offset = 4 + index_size
        entries: list[Entry] = []
        reader.seek(4)

        for _ in range(count):
            name_raw = reader.read_exact(0x104)
            null_pos = name_raw.find(b"\x00")
            if null_pos != -1:
                name_raw = name_raw[:null_pos]

            name = name_raw.decode("cp932", errors="replace")
            rel_offset = reader.read_u32()
            size = reader.read_u32()
            abs_offset = base_offset + rel_offset

            if abs_offset < 0 or abs_offset + size > file_size:
                raise CorruptArchiveError(f"Entry '{name}' extends beyond archive boundaries")

            entries.append(
                Entry(
                    name=name,
                    size=size,
                    packed_size=None,
                    offset=abs_offset,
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
        """Extract a single uncompressed entry from the Valkyria archive."""
        if entry.size == 0:
            return b""

        reader.seek(entry.offset)
        return reader.read_exact(entry.size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new Valkyria DAT archive."""
        count = len(files)
        index_size = count * 0x10C

        entries_meta: list[tuple[bytes, int, int, bytes]] = []
        curr_rel = 0

        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            content = full_path.read_bytes()
            sz = len(content)

            clean_name = os.path.basename(rel_path)
            name_bytes = clean_name.encode("cp932", errors="replace")[:259].ljust(260, b"\x00")

            entries_meta.append((name_bytes, curr_rel, sz, content))
            curr_rel += sz

        # 1. Header (4 bytes): index_size
        output.write(struct.pack("<I", index_size))

        # 2. Directory Index (268 bytes each)
        for name_bytes, rel_offset, sz, _ in entries_meta:
            output.write(name_bytes)
            output.write(struct.pack("<II", rel_offset, sz))

        # 3. Payloads
        for _, _, _, content in entries_meta:
            output.write(content)

