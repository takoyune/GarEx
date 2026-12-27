"""AliceSoft System 3 ALD (.ald) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/AliceSoft/ArcALD.cs
- Specification: docs/formats/ALD.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("wav", "ogg", "mp3", "mid"):
        return "audio"
    if ext in ("bmp", "png", "jpg", "jpeg", "qnt", "ajp"):
        return "image"
    if ext in ("txt", "ain", "jaf"):
        return "script"
    return "unknown"


@register_format
class AliceSoftAldFormat(NativeFormat):
    """AliceSoft System 3 ALD archive decoder and creator."""

    tag: ClassVar[str] = "ALD"
    description: ClassVar[str] = "AliceSoft System engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("ald",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for AliceSoft ALD 16-byte trailer and sector index table."""
        if reader.length < 32:
            return False
        try:
            reader.seek(reader.length - 16)
            version = reader.read_u32()
            if version not in (0x014C4E, 0x012020):
                return False
            marker = reader.read_u32()
            if marker != 0x10:
                return False
            _flag = reader.read_u8()
            count = reader.read_u16()
            if count == 0:
                return False

            reader.seek(0)
            b = reader.read_exact(3)
            idx_len = (b[0] | (b[1] << 8) | (b[2] << 16)) << 8
            if idx_len == 0 or idx_len >= reader.length:
                return False
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse trailer, sector index table, and per-file descriptor headers."""
        if reader.length < 32:
            raise CorruptArchiveError(f"File too small to be an AliceSoft ALD archive '{path.name}'")

        # Read 16-byte trailer from EOF
        reader.seek(reader.length - 16)
        version = reader.read_u32()
        marker = reader.read_u32()
        _flag = reader.read_u8()
        count = reader.read_u16()

        if version not in (0x014C4E, 0x012020) or marker != 0x10 or count == 0:
            raise CorruptArchiveError(f"Invalid AliceSoft ALD trailer in '{path.name}'")

        # Verify base offset at position 0
        reader.seek(0)
        b0 = reader.read_exact(3)
        base_off = (b0[0] | (b0[1] << 8) | (b0[2] << 16)) << 8
        if base_off == 0 or base_off >= reader.length:
            raise CorruptArchiveError(f"Invalid ALD base offset {base_off} in '{path.name}'")

        # Read 24-bit sector pointers
        reader.seek(3)
        offsets: list[int] = []
        for _ in range(count):
            raw_ptr = reader.read_exact(3)
            val = raw_ptr[0] | (raw_ptr[1] << 8) | (raw_ptr[2] << 16)
            off = val << 8
            if off == 0:
                break
            if off >= reader.length:
                raise CorruptArchiveError(
                    f"Entry sector offset 0x{off:X} exceeds archive size in '{path.name}'"
                )
            offsets.append(off)

        # Parse each entry's header
        entries: list[Entry] = []
        for off in offsets:
            reader.seek(off)
            header_size = reader.read_u32()
            if header_size <= 0x10 or off + header_size > reader.length:
                raise CorruptArchiveError(
                    f"Invalid entry header size 0x{header_size:X} at offset 0x{off:X} in '{path.name}'"
                )

            file_size = reader.read_u32()
            if off + header_size + file_size > reader.length:
                raise CorruptArchiveError(
                    f"Entry payload extends beyond archive boundary at offset 0x{off:X} in '{path.name}'"
                )

            reader.seek(off + 0x10)
            name_bytes = reader.read_exact(header_size - 0x10)
            clean_name = name_bytes.split(b"\x00")[0].decode("cp932", errors="replace").replace("\\", "/")

            entry_type = _detect_type(clean_name)
            entries.append(
                Entry(
                    name=clean_name,
                    size=file_size,
                    packed_size=None,
                    offset=off + header_size,
                    type=entry_type,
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
        """Read raw payload bytes from entry offset."""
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
        """Create a sector-aligned AliceSoft ALD archive with 16-byte trailer."""
        count = len(files)
        index_raw_size = 3 + count * 3
        first_entry_off = max(256, (index_raw_size + 0xFF) & ~0xFF)

        # 1. Format entry headers and load payloads
        entries_info: list[tuple[bytes, bytes, int]] = []
        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            content = full_path.read_bytes()
            sz = len(content)

            norm_name = rel_path.replace("\\", "/")
            name_bytes = norm_name.encode("cp932", errors="replace") + b"\x00"

            hsize = max(32, (16 + len(name_bytes) + 15) & ~15)
            hdr = bytearray(hsize)
            struct.pack_into("<II", hdr, 0, hsize, sz)
            hdr[16 : 16 + len(name_bytes)] = name_bytes

            entries_info.append((bytes(hdr), content, sz))

        # 2. Layout entries to 256-byte sector boundaries
        entries_meta: list[tuple[int, bytes, bytes, int]] = []
        curr_off = first_entry_off
        for hdr, content, sz in entries_info:
            entries_meta.append((curr_off, hdr, content, sz))
            next_off = curr_off + len(hdr) + sz
            curr_off = (next_off + 0xFF) & ~0xFF

        # 3. Assemble archive buffer
        out = bytearray(curr_off)

        # Base offset pointer at offset 0
        p0 = first_entry_off >> 8
        out[0:3] = bytes([p0 & 0xFF, (p0 >> 8) & 0xFF, (p0 >> 16) & 0xFF])

        # Entry sector pointers at offset 3 + i * 3
        for i, (off, _, _, _) in enumerate(entries_meta):
            p = off >> 8
            pos = 3 + i * 3
            out[pos : pos + 3] = bytes([p & 0xFF, (p >> 8) & 0xFF, (p >> 16) & 0xFF])

        # Write headers and payloads
        for off, hdr, content, sz in entries_meta:
            out[off : off + len(hdr)] = hdr
            out[off + len(hdr) : off + len(hdr) + sz] = content

        # 4. Append 16-byte trailer
        trailer = bytearray(16)
        struct.pack_into("<IIBH", trailer, 0, 0x014C4E, 0x10, 1, count)
        out += trailer

        output.write(out)

