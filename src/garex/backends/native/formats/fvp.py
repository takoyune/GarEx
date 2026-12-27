"""Favorite View Point (FVP) BIN/ACPXPK (.bin) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Favorite/ArcFVP.cs
- Specification: docs/formats/FVP_BIN.md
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
    if ext in ("c", "h", "bin", "txt"):
        return "script"
    if ext in ("bmp", "png", "jpg", "jpeg", "tlg"):
        return "image"
    if ext in ("wav", "ogg", "mp3"):
        return "audio"
    return "unknown"


class _MsbBitReader:
    """MSB-first bit reader."""

    __slots__ = ("data", "pos", "bits", "cached_bits")

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0
        self.bits = 0
        self.cached_bits = 0

    def get_bits(self, count: int) -> int:
        while self.cached_bits < count:
            if self.pos >= len(self.data):
                return -1
            b = self.data[self.pos]
            self.pos += 1
            self.bits = (self.bits << 8) | b
            self.cached_bits += 8
        mask = (1 << count) - 1
        self.cached_bits -= count
        return (self.bits >> self.cached_bits) & mask


def _unpack_fvp_lzw(compressed: bytes, unpacked_size: int) -> bytes:
    """Decompress FVP acp\\0 LZW compressed stream."""
    output = bytearray(unpacked_size)
    dst = 0
    bits = _MsbBitReader(compressed)
    lzw_dict = [0] * 0x8900
    token_width = 9
    dict_pos = 0

    while dst < unpacked_size:
        token = bits.get_bits(token_width)
        if token == -1:
            break
        elif token == 0x100:  # End of input
            break
        elif token == 0x101:  # Increase bit width
            token_width += 1
            if token_width > 24:
                raise CorruptArchiveError("Invalid FVP LZW compressed stream (token_width > 24)")
        elif token == 0x102:  # Reset dictionary
            token_width = 9
            dict_pos = 0
        else:
            if dict_pos >= len(lzw_dict):
                raise CorruptArchiveError("FVP LZW dictionary overflow")
            lzw_dict[dict_pos] = dst
            dict_pos += 1

            if token < 0x100:
                output[dst] = token
                dst += 1
            else:
                token -= 0x103
                if token >= dict_pos:
                    raise CorruptArchiveError("FVP LZW token exceeds dictionary")
                src = lzw_dict[token]
                count = min(unpacked_size - dst, lzw_dict[token + 1] - src + 1)
                if count < 0:
                    raise CorruptArchiveError("Invalid FVP LZW copy count")
                for _ in range(count):
                    output[dst] = output[src]
                    dst += 1
                    src += 1

    return bytes(output)


@register_format
class FvpBinFormat(NativeFormat):
    """Favorite View Point (FVP) BIN/ACPXPK resource archive format handler."""

    tag: ClassVar[str] = "BIN/ACPXPK"
    description: ClassVar[str] = "Favorite View Point resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("bin",)
    aliases: ClassVar[tuple[str, ...]] = ("BIN/ACPXPK", "FVP", "ACPXPK")
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Check if file starts with ACPXPK01 or ACP_PK.1 signature."""
        if reader.length < 12:
            return False

        try:
            reader.seek(0)
            sig = reader.read_exact(8)
            if not (sig.startswith(b"ACP") and (sig[3:8] == b"XPK01" or sig[3:8] == b"_PK.1")):
                return False

            count = reader.read_u32()
            if count <= 0 or count > 0x100000:
                return False

            index_size = 0x28 * count
            if 12 + index_size > reader.length:
                return False

            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all entries in the FVP BIN/ACPXPK archive."""
        file_size = reader.length
        reader.seek(0)
        sig = reader.read_exact(8)
        if not (sig.startswith(b"ACP") and (sig[3:8] == b"XPK01" or sig[3:8] == b"_PK.1")):
            raise CorruptArchiveError("Not a valid FVP BIN/ACPXPK archive")

        count = reader.read_u32()
        if count <= 0 or count > 0x100000:
            raise CorruptArchiveError(f"Invalid FVP entry count: {count}")

        entries: list[Entry] = []
        reader.seek(12)

        for _ in range(count):
            name_raw = reader.read_exact(32)
            null_pos = name_raw.find(b"\x00")
            if null_pos != -1:
                name_raw = name_raw[:null_pos]

            name = name_raw.decode("cp932", errors="replace")
            offset = reader.read_u32()
            size = reader.read_u32()

            if offset < 0 or offset + size > file_size:
                raise CorruptArchiveError(f"Entry '{name}' extends beyond archive boundaries")

            entries.append(
                Entry(
                    name=name,
                    size=size,
                    packed_size=None,
                    offset=offset,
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
        """Extract and decompress a single entry from the FVP archive."""
        if entry.size == 0:
            return b""

        reader.seek(entry.offset)
        if entry.size > 8:
            prefix = reader.read_exact(8)
            if prefix[:4] == b"acp\x00":
                unpacked_sz = struct.unpack(">I", prefix[4:8])[0]
                compressed = reader.read_exact(entry.size - 8)
                return _unpack_fvp_lzw(compressed, unpacked_sz)

        reader.seek(entry.offset)
        return reader.read_exact(entry.size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new FVP BIN/ACPXPK archive."""
        count = len(files)
        base_offset = 12 + count * 0x28

        entries_meta: list[tuple[bytes, int, int, bytes]] = []
        current_offset = base_offset

        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            content = full_path.read_bytes()
            sz = len(content)

            clean_name = os.path.basename(rel_path)
            name_bytes = clean_name.encode("cp932", errors="replace")[:31].ljust(32, b"\x00")

            entries_meta.append((name_bytes, current_offset, sz, content))
            current_offset += sz

        # 1. Header (12 bytes)
        output.write(b"ACPXPK01")
        output.write(struct.pack("<I", count))

        # 2. Directory Index (40 bytes each)
        for name_bytes, offset, sz, _ in entries_meta:
            output.write(name_bytes)
            output.write(struct.pack("<II", offset, sz))

        # 3. Payloads
        for _, _, _, content in entries_meta:
            output.write(content)

