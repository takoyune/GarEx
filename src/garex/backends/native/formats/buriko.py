"""BGI / Ethornell Buriko ARC (.arc) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Ethornell/ArcBGI.cs
- Specification: docs/formats/BURIKO_ARC.md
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
    if ext in ("_bp", "scr", "txt", "dat"):
        return "script"
    if ext in ("bmp", "png", "jpg", "jpeg", "cbg"):
        return "image"
    if ext in ("wav", "ogg", "mp3", "bw"):
        return "audio"
    return "unknown"


# --- DSC Huffman + LZ Decompressor ---


class _MsbBitReader:
    """MSB-first bitstream reader."""

    __slots__ = ("data", "pos", "bits", "cached_bits")

    def __init__(self, data: bytes, start_pos: int = 0) -> None:
        self.data = data
        self.pos = start_pos
        self.bits = 0
        self.cached_bits = 0

    def get_bits(self, count: int) -> int:
        while self.cached_bits < count:
            if self.pos >= len(self.data):
                return -1
            b = self.data[self.pos]
            self.pos += 1
            self.bits = ((self.bits << 8) | b) & 0xFFFFFFFF
            self.cached_bits += 8
        mask = (1 << count) - 1
        self.cached_bits -= count
        return (self.bits >> self.cached_bits) & mask

    def get_next_bit(self) -> int:
        return self.get_bits(1)


class _HuffmanNode:
    __slots__ = ("is_parent", "code", "left", "right")

    def __init__(self, is_parent: bool = False, code: int = 0, left: int = 0, right: int = 0) -> None:
        self.is_parent = is_parent
        self.code = code
        self.left = left
        self.right = right


def _decompress_dsc(raw: bytes) -> bytes:
    """Decompress DSC FORMAT 1.00 stream."""
    if len(raw) < 0x20:
        return raw

    magic = struct.unpack("<H", raw[:2])[0] << 16
    key, output_size, dec_count = struct.unpack("<III", raw[0x10:0x1C])

    def update_key() -> int:
        nonlocal key
        v0 = (20021 * (key & 0xFFFF)) & 0xFFFFFFFF
        v1 = (magic | (key >> 16)) & 0xFFFFFFFF
        v1 = (v1 * 20021 + key * 346) & 0xFFFFFFFF
        v1 = (v1 + (v0 >> 16)) & 0xFFFF
        key = ((v1 << 16) + (v0 & 0xFFFF) + 1) & 0xFFFFFFFF
        return v1 & 0xFF

    pos = 0x20
    if len(raw) < pos + 512:
        return raw

    hcodes: list[tuple[int, int]] = []
    for i in range(512):
        src = raw[pos]
        pos += 1
        uk = update_key()
        depth = (src - uk) & 0xFF
        if depth != 0:
            hcodes.append((depth, i))

    hcodes.sort()

    hnodes = [_HuffmanNode() for _ in range(1023)]
    nodes_index = [[0] * 512, [0] * 512]
    next_node_index = 1
    depth_nodes = 1
    depth = 0
    child_index = 0
    nodes_index[0][0] = 0

    n = 0
    node_count = len(hcodes)
    while n < node_count:
        huffman_nodes_index = child_index
        child_index ^= 1
        depth_existed_nodes = 0
        while n < node_count and hcodes[n][0] == depth:
            hnodes[nodes_index[huffman_nodes_index][depth_existed_nodes]] = _HuffmanNode(False, hcodes[n][1])
            depth_existed_nodes += 1
            n += 1
        depth_nodes_to_create = depth_nodes - depth_existed_nodes
        for i in range(depth_nodes_to_create):
            left = next_node_index
            right = next_node_index + 1
            next_node_index += 2
            nodes_index[child_index][i * 2] = left
            nodes_index[child_index][i * 2 + 1] = right
            hnodes[nodes_index[huffman_nodes_index][depth_existed_nodes + i]] = _HuffmanNode(True, 0, left, right)
        depth += 1
        depth_nodes = depth_nodes_to_create * 2

    stream = _MsbBitReader(raw, pos)
    out = bytearray(output_size)
    dst_ptr = 0

    for _ in range(dec_count):
        node_idx = 0
        while hnodes[node_idx].is_parent:
            bit = stream.get_next_bit()
            if bit == -1:
                break
            if bit == 0:
                node_idx = hnodes[node_idx].left
            else:
                node_idx = hnodes[node_idx].right
        code = hnodes[node_idx].code
        if code >= 256:
            offset = stream.get_bits(12)
            if offset == -1:
                break
            count = (code & 0xFF) + 2
            offset += 2
            src_ptr = dst_ptr - offset
            for _ in range(count):
                out[dst_ptr] = out[src_ptr]
                dst_ptr += 1
                src_ptr += 1
        else:
            out[dst_ptr] = code
            dst_ptr += 1

    return bytes(out[:dst_ptr])


# --- BSE Obfuscation Decryptor ---


def _decrypt_bse(raw: bytes) -> bytes:
    """Descramble BSE 1.x header and return decrypted payload stream."""
    if len(raw) < 0x50:
        return raw

    version, _checksum, key = struct.unpack("<HHI", raw[8:16])
    header = bytearray(raw[0x10:0x50])

    m_key = key

    def next_key_100() -> int:
        nonlocal m_key
        v = (((m_key * 257 >> 8) + m_key * 97 + 23) ^ 0xA6CD9B75) & 0xFFFFFFFF
        m_key = ((v >> 16) | (v << 16)) & 0xFFFFFFFF
        return m_key

    def next_key_101() -> int:
        nonlocal m_key
        v = (((m_key * 127 >> 7) + m_key * 83 + 53) ^ 0xB97A7E5C) & 0xFFFFFFFF
        m_key = ((v >> 16) | (v << 16)) & 0xFFFFFFFF
        return m_key

    generator = next_key_101 if version == 0x101 else next_key_100

    decoded = [False] * 0x40
    for _ in range(0x40):
        dst = generator() & 0x3F
        while decoded[dst]:
            dst = (dst + 1) & 0x3F
        shift = generator() & 7
        right_shift = (generator() & 1) == 0
        symbol = (header[dst] - generator()) & 0xFF
        if right_shift:
            header[dst] = ((symbol >> shift) | (symbol << (8 - shift))) & 0xFF
        else:
            header[dst] = ((symbol << shift) | (symbol >> (8 - shift))) & 0xFF
        decoded[dst] = True

    return bytes(header) + raw[0x50:]


@register_format
class BurikoArcFormat(NativeFormat):
    """BGI / Ethornell Buriko ARC resource archive decoder and creator."""

    tag: ClassVar[str] = "BURIKO ARC"
    description: ClassVar[str] = "BGI/Ethornell engine resource archive v2"
    extensions: ClassVar[tuple[str, ...]] = ("arc",)
    aliases: ClassVar[tuple[str, ...]] = ("BURIKO", "BURIKO_ARC", "BGI")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for BURIKO ARC20 or PackFile signatures."""
        if reader.length < 16:
            return False
        try:
            reader.seek(0)
            magic = reader.read_exact(12)
            if magic == b"BURIKO ARC20":
                count = reader.read_i32()
                if count <= 0 or count > 500000:
                    return False
                return 0x10 + count * 0x80 <= reader.length
            elif magic == b"PackFile    ":
                count = reader.read_u32()
                if count <= 0 or count > 500000:
                    return False
                return 0x10 + count * 0x20 <= reader.length
            return False
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse Buriko ARC v1 or v2 directory index."""
        if reader.length < 16:
            raise CorruptArchiveError(f"File too small to be a Buriko ARC archive '{path.name}'")

        reader.seek(0)
        magic = reader.read_exact(12)
        count = reader.read_i32()

        if magic == b"BURIKO ARC20":
            entry_size = 0x80
            name_len = 0x60
            base_offset = 0x10 + count * entry_size
        elif magic == b"PackFile    ":
            entry_size = 0x20
            name_len = 0x10
            base_offset = 0x10 + count * entry_size
        else:
            raise CorruptArchiveError(f"Invalid Buriko archive magic: {magic!r}")

        if count <= 0 or count > 500000 or base_offset > reader.length:
            raise CorruptArchiveError(f"Invalid entry count or index size in '{path.name}'")

        entries: list[Entry] = []
        for i in range(count):
            reader.seek(0x10 + i * entry_size)
            name_bytes = reader.read_exact(name_len)
            clean_name = name_bytes.split(b"\x00")[0].decode("cp932", errors="replace").replace("\\", "/")

            off_rel = reader.read_u32()
            sz = reader.read_u32()
            abs_off = base_offset + off_rel

            if abs_off + sz > reader.length:
                raise CorruptArchiveError(
                    f"Entry '{clean_name}' extends beyond file boundary: {abs_off} + {sz} > {reader.length}"
                )

            entry_type = _detect_type(clean_name)
            entries.append(
                Entry(
                    name=clean_name,
                    size=sz,
                    packed_size=None,
                    offset=abs_off,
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
        """Read and decode entry payload (handling DSC compression and BSE encryption)."""
        if entry.size == 0:
            return b""
        reader.seek(entry.offset)
        raw = reader.read_exact(entry.size)

        # 1. DSC Huffman + LZ compressed stream
        if entry.size > 0x20 and raw.startswith(b"DSC FORMAT 1.00\x00"):
            try:
                return _decompress_dsc(raw)
            except Exception as exc:
                raise CorruptArchiveError(
                    f"Failed to decompress Buriko DSC entry '{entry.name}': {exc}"
                ) from exc

        # 2. BSE scrambled stream
        if entry.size >= 0x50 and raw.startswith(b"BSE 1."):
            try:
                return _decrypt_bse(raw)
            except Exception as exc:
                raise CorruptArchiveError(
                    f"Failed to decrypt Buriko BSE entry '{entry.name}': {exc}"
                ) from exc

        # 3. Raw uncompressed payload
        return raw

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a standard Version 2 BURIKO ARC archive."""
        count = len(files)
        base_offset = 0x10 + count * 0x80

        entries_meta: list[tuple[bytes, int, int, bytes]] = []
        curr_rel = 0
        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            content = full_path.read_bytes()
            sz = len(content)

            clean_name = os.path.basename(rel_path)
            name_bytes = clean_name.encode("cp932", errors="replace")[:95] + b"\x00"

            entries_meta.append((name_bytes, curr_rel, sz, content))
            curr_rel += sz

        # 1. Header (16 bytes)
        output.write(b"BURIKO ARC20")
        output.write(struct.pack("<I", count))

        # 2. Directory Index (0x80 bytes per entry)
        for name_bytes, off_rel, sz, _ in entries_meta:
            rec = bytearray(0x80)
            rec[: len(name_bytes)] = name_bytes
            struct.pack_into("<II", rec, 0x60, off_rel, sz)
            output.write(rec)

        # 3. Payloads
        for _, _, _, content in entries_meta:
            output.write(content)

