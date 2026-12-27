"""LiLiM / Le.Chocolat engine resource archive (AOS and AOSv2) implementation (Pure Python).

Reference:
- Upstream C# implementation: https://github.com/morkt/GARbro/blob/master/ArcFormats/Lilim/ArcAOS.cs
- Upstream C# Huffman implementation: https://github.com/morkt/GARbro/blob/master/ArcFormats/HuffmanCompression.cs
- Specification: docs/formats/LILIM_AOS.md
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
    if ext in ("bmp", "abm", "cmp", "png", "jpg"):
        return "image"
    if ext in ("wav", "ogg", "mp3"):
        return "audio"
    if ext in ("txt", "scr", "dat"):
        return "script"
    return "unknown"


class _MsbBitReader:
    """MSB-first bit reader for reading variable-length Huffman codes."""

    def __init__(self, data: bytes) -> None:
        self._data = data
        self._pos = 0
        self._bits = 0
        self._cached = 0

    def get_bits(self, count: int) -> int:
        while self._cached < count:
            if self._pos >= len(self._data):
                return -1
            b = self._data[self._pos]
            self._pos += 1
            self._bits = (self._bits << 8) | b
            self._cached += 8

        self._cached -= count
        val = (self._bits >> self._cached) & ((1 << count) - 1)
        return val


def decompress_lilim_huffman(data: bytes, uncompressed_size: int) -> bytes:
    """Decompress LiLiM dynamic Huffman-encoded bitstream."""
    reader = _MsbBitReader(data)
    tree_size = 512
    lhs = [0] * tree_size
    rhs = [0] * tree_size
    token = 256

    def create_tree() -> int:
        nonlocal token
        bit = reader.get_bits(1)
        if bit == -1:
            raise CorruptArchiveError("Unexpected end of Huffman-compressed stream while reading tree")
        if bit != 0:
            v = token
            token += 1
            if v >= tree_size:
                raise CorruptArchiveError("Huffman tree token overflow")
            lhs[v] = create_tree()
            rhs[v] = create_tree()
            return v
        else:
            leaf_symbol = reader.get_bits(8)
            if leaf_symbol == -1:
                raise CorruptArchiveError("Unexpected end of Huffman stream reading leaf")
            return leaf_symbol

    root = create_tree()
    out = bytearray()

    while len(out) < uncompressed_size:
        symbol = root
        while symbol >= 0x100:
            bit = reader.get_bits(1)
            if bit == -1:
                break
            if bit != 0:
                symbol = rhs[symbol]
            else:
                symbol = lhs[symbol]

        out.append(symbol)

    return bytes(out)


@register_format
class Aos2Format(NativeFormat):
    """LiLiM / Le.Chocolat engine resource archive version 2 (AOSv2)."""

    tag: ClassVar[str] = "AOSv2"
    description: ClassVar[str] = "LiLiM resource archive version 2"
    extensions: ClassVar[tuple[str, ...]] = ("aos",)
    aliases: ClassVar[tuple[str, ...]] = ("AOSV2", "AOS2")
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Check if archive matches AOSv2 header and index layout."""
        if reader.length < 0x111 + 40:
            return False

        try:
            reader.seek(0)
            sig = reader.read_i32()
            if sig != 0:
                return False

            base_offset = reader.read_u32()
            index_size = reader.read_i32()
            index_offset = 0x111

            if (
                base_offset >= reader.length
                or index_offset + index_size > reader.length
                or base_offset < index_offset + index_size
            ):
                return False

            if index_size <= 0 or index_size % 40 != 0:
                return False

            count = index_size // 40
            if count <= 0 or count > 0xFFFFF:
                return False

            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all entries in the AOSv2 archive."""
        reader.seek(0)
        reader.read_i32()  # sig (0)
        base_offset = reader.read_u32()
        index_size = reader.read_i32()
        index_offset = 0x111

        count = index_size // 40
        reader.seek(index_offset)
        entries: list[Entry] = []

        for _ in range(count):
            name_raw = reader.read_exact(32)
            null_pos = name_raw.find(b"\x00")
            if null_pos != -1:
                name_raw = name_raw[:null_pos]

            name = name_raw.decode("cp932", errors="replace")
            rel_offset = reader.read_u32()
            size = reader.read_u32()
            abs_offset = base_offset + rel_offset

            if abs_offset + size > reader.length:
                raise CorruptArchiveError(f"Entry '{name}' extends beyond AOSv2 archive bounds")

            packed_size = None
            entry_type = _detect_type(name)

            if name.lower().endswith(".cmp"):
                packed_size = size
                name = str(Path(name).with_suffix(".abm"))
                entry_type = "image"
            elif name.lower().endswith(".scr"):
                packed_size = size

            entries.append(
                Entry(
                    name=name,
                    size=size if packed_size is None else 0,
                    packed_size=packed_size,
                    offset=abs_offset,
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
        """Extract a single entry, unpacking Huffman compression if packed."""
        stored_size = entry.packed_size or entry.size
        if stored_size == 0:
            return b""

        reader.seek(entry.offset)

        # Decompress if Huffman packed (.scr or renamed .abm/.cmp)
        if entry.packed_size is not None or entry.name.lower().endswith((".scr", ".cmp", ".abm")):
            # First 4 bytes are unpacked_size
            unpacked_sz = reader.read_u32()
            if 0 < unpacked_sz < 0x20000000 and stored_size > 4:
                compressed_payload = reader.read_exact(stored_size - 4)
                try:
                    return decompress_lilim_huffman(compressed_payload, unpacked_sz)
                except Exception as exc:
                    raise CorruptArchiveError(
                        f"Failed to decompress AOSv2 Huffman entry '{entry.name}': {exc}"
                    ) from exc

        return reader.read_exact(stored_size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new AOSv2 archive with directory table at offset 0x111."""
        count = len(files)
        index_size = count * 40
        index_offset = 0x111
        base_offset = index_offset + index_size

        entries_meta: list[tuple[bytes, int, int, bytes]] = []
        curr_rel = 0

        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            content = full_path.read_bytes()
            sz = len(content)

            clean_name = os.path.basename(rel_path)
            name_bytes = clean_name.encode("cp932", errors="replace")[:31].ljust(32, b"\x00")

            entries_meta.append((name_bytes, curr_rel, sz, content))
            curr_rel += sz

        # 1. Header (12 bytes at 0x00)
        output.write(struct.pack("<iII", 0, base_offset, index_size))

        # 2. Header padding from 0x0C to 0x111 (261 bytes)
        output.write(b"\x00" * (index_offset - 12))

        # 3. Directory table (40 bytes per entry)
        for name_bytes, rel_offset, sz, _ in entries_meta:
            output.write(name_bytes)
            output.write(struct.pack("<II", rel_offset, sz))

        # 4. Payloads starting at base_offset
        for _, _, _, content in entries_meta:
            output.write(content)


@register_format
class AosFormat(NativeFormat):
    """LiLiM / Le.Chocolat engine resource archive version 1 (AOS)."""

    tag: ClassVar[str] = "AOS"
    description: ClassVar[str] = "LiLiM/Le.Chocolat engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("aos",)
    aliases: ClassVar[tuple[str, ...]] = ("AOS", "LILIM")
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Check if archive matches AOS v1 link/sentinel layout."""
        if reader.length < 0x20:
            return False

        try:
            reader.seek(0)
            if reader.read_u8() == 0:
                return False

            reader.seek(0x10)
            first_offset = reader.read_u32()
            if first_offset >= reader.length or (first_offset & 0x1F) != 0:
                return False

            reader.seek(first_offset)
            name_buf = reader.read_bytes(0x10)
            if name_buf == b"\xFF" * 0x10 or name_buf == b"\x00" * 0x10:
                return True

            return False
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all entries in the AOS v1 chained archive."""
        entries: list[Entry] = []
        current_offset = 0

        while current_offset < reader.length:
            reader.seek(current_offset)
            name_buf = reader.read_bytes(0x10)
            if len(name_buf) < 0x10:
                break

            if name_buf == b"\xFF" * 0x10:
                next_offset = reader.read_u32()
                current_offset += 0x20 + next_offset
            else:
                null_pos = name_buf.find(b"\x00")
                if null_pos == 0:
                    break
                if null_pos != -1:
                    name_raw = name_buf[:null_pos]
                else:
                    name_raw = name_buf

                name = name_raw.decode("cp932", errors="replace").strip()
                if not name:
                    break

                rel_offset = reader.read_u32()
                size = reader.read_u32()
                current_offset += 0x20
                abs_offset = current_offset + rel_offset

                if abs_offset + size > reader.length:
                    raise CorruptArchiveError(f"Entry '{name}' extends beyond AOS archive bounds")

                packed_size = None
                if name.lower().endswith(".scr"):
                    packed_size = size

                entries.append(
                    Entry(
                        name=name,
                        size=size if packed_size is None else 0,
                        packed_size=packed_size,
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
        """Extract a single entry, unpacking Huffman compression if packed."""
        stored_size = entry.packed_size or entry.size
        if stored_size == 0:
            return b""

        reader.seek(entry.offset)

        if entry.packed_size is not None or entry.name.lower().endswith(".scr"):
            unpacked_sz = reader.read_u32()
            if 0 < unpacked_sz < 0x20000000 and stored_size > 4:
                compressed_payload = reader.read_exact(stored_size - 4)
                try:
                    return decompress_lilim_huffman(compressed_payload, unpacked_sz)
                except Exception as exc:
                    raise CorruptArchiveError(
                        f"Failed to decompress AOS Huffman entry '{entry.name}': {exc}"
                    ) from exc

        return reader.read_exact(stored_size)

