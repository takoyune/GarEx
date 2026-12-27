"""AliceSoft System 4 AFA archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/AliceSoft/ArcAFA.cs
- Specification: docs/formats/AFA.md
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader, DEFAULT_MAX_DECOMPRESS_SIZE, safe_zlib_decompress
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

AFA_SIGNATURE = b"AFAH"
ALIC_ARCH_MAGIC = b"AlicArch"
INFO_MAGIC = b"INFO"
AFF_MAGIC = b"AFF\x00"

AFF_KEY = bytes([
    0xC8, 0xBB, 0x8F, 0xB7, 0xED, 0x43, 0x99, 0x4A,
    0xA2, 0x7E, 0x5B, 0xB0, 0x68, 0x18, 0xF8, 0x88,
])


def _get_entry_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("qnt", "ajp", "bmp", "png", "jpg", "jpeg"):
        return "image"
    if ext in ("ogg", "wav"):
        return "audio"
    if ext in ("dcf", "txt", "ain"):
        return "script"
    return "unknown"


class _MsbBitStream:
    """MSB-first bit reader for AFA v3 decompression."""

    __slots__ = ("_data", "_pos", "_bits", "_cached_bits")

    def __init__(self, data: bytes) -> None:
        self._data = data
        self._pos = 0
        self._bits = 0
        self._cached_bits = 0

    def get_bits(self, count: int) -> int:
        while self._cached_bits < count:
            if self._pos >= len(self._data):
                return -1
            b = self._data[self._pos]
            self._pos += 1
            self._bits = (self._bits << 8) | b
            self._cached_bits += 8
        mask = (1 << count) - 1
        self._cached_bits -= count
        return (self._bits >> self._cached_bits) & mask

    def get_next_bit(self) -> int:
        return self.get_bits(1)


class _AfaRandomGenerator:
    """Pseudo-random permutation generator for AFA v3 dictionaries."""

    def __init__(self, seed: int) -> None:
        self._state = [0] * 521
        self._current = -1
        self._init(seed & 0xFFFFFFFF)

    def _init(self, seed: int) -> None:
        val = 0
        for i in range(17):
            for _ in range(32):
                seed = (1566083941 * seed + 1) & 0xFFFFFFFF
                val = (seed & 0x80000000) | (val >> 1)
            self._state[i] = val
        self._state[16] = (
            self._state[15] ^ (self._state[0] >> 9) ^ ((self._state[16] << 23) & 0xFFFFFFFF)
        ) & 0xFFFFFFFF
        for i in range(17, 521):
            self._state[i] = (
                self._state[i - 1] ^ (self._state[i - 16] >> 9) ^ ((self._state[i - 17] << 23) & 0xFFFFFFFF)
            ) & 0xFFFFFFFF
        self._shuffle()
        self._shuffle()
        self._shuffle()
        self._shuffle()
        self._current = -1

    def _shuffle(self) -> None:
        for i in range(0, 32, 4):
            self._state[i] ^= self._state[i + 489]
            self._state[i + 1] ^= self._state[i + 490]
            self._state[i + 2] ^= self._state[i + 491]
            self._state[i + 3] ^= self._state[i + 492]
        for i in range(32, 521, 3):
            self._state[i] ^= self._state[i - 32]
            self._state[i + 1] ^= self._state[i - 31]
            self._state[i + 2] ^= self._state[i - 30]

    def get_next(self) -> int:
        self._current += 1
        if self._current >= 521:
            self._shuffle()
            self._current = 0
        return self._state[self._current]


@register_format
class AfaFormat(NativeFormat):
    """AliceSoft System 4 AFA archive decoder and creator."""

    tag: ClassVar[str] = "AFA"
    description: ClassVar[str] = "AliceSoft System 4 resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("afa",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for AliceSoft AFA archive signatures."""
        if reader.length < 0x2C:
            return False
        try:
            reader.seek(0)
            sig = reader.read_bytes(4)
            if sig != AFA_SIGNATURE:
                return False
            reader.seek(8)
            id_magic = reader.read_bytes(8)
            if id_magic == ALIC_ARCH_MAGIC:
                return True
            reader.seek(8)
            if reader.read_i32() == 3:
                return True
            return False
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse directory index of AliceSoft AFA archive."""
        reader.seek(0)
        sig = reader.read_bytes(4)
        if sig != AFA_SIGNATURE:
            raise CorruptArchiveError(f"Invalid AFA signature in '{path.name}'")

        reader.seek(8)
        id_magic = reader.read_bytes(8)
        if id_magic == ALIC_ARCH_MAGIC:
            return self._list_entries_v1_v2(reader, path)

        reader.seek(8)
        if reader.read_i32() == 3:
            return self._list_entries_v3(reader, path)

        raise CorruptArchiveError(f"Unrecognized AFA archive variant in '{path.name}'")

    def _list_entries_v1_v2(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        reader.seek(0x10)
        version = reader.read_i32()
        flags = reader.read_u32()
        base_offset = reader.read_u32()
        info_sig = reader.read_bytes(4)
        if info_sig != INFO_MAGIC:
            raise CorruptArchiveError(f"Missing INFO block in AFA archive '{path.name}'")

        packed_size = reader.read_u32()
        unpacked_size = reader.read_i32()
        count = reader.read_i32()

        if count <= 0 or count > 500000 or 0x2C + packed_size > reader.length:
            raise CorruptArchiveError(f"Corrupt or invalid AFA header in '{path.name}'")

        reader.seek(0x2C)
        packed_data = reader.read_bytes(packed_size)
        index_data = safe_zlib_decompress(packed_data)

        offset = 0
        entries: list[Entry] = []
        for _ in range(count):
            if offset + 8 > len(index_data):
                raise CorruptArchiveError(f"Premature end of AFA directory table in '{path.name}'")
            name_len, index_step = struct.unpack_from("<ii", index_data, offset)
            offset += 8
            if offset + index_step > len(index_data):
                raise CorruptArchiveError(f"Entry filename exceeds index buffer in '{path.name}'")

            name_raw = index_data[offset:offset + name_len]
            offset += index_step

            try:
                name = name_raw.decode("cp932")
            except UnicodeDecodeError:
                name = name_raw.decode("utf-8", errors="replace")

            # Unknown metadata ints: 2 ints in v2, 3 ints in v1
            offset += 8
            if version < 2:
                offset += 4

            if offset + 8 > len(index_data):
                raise CorruptArchiveError(f"Premature end of entry metadata in '{path.name}'")
            rel_offset, size = struct.unpack_from("<II", index_data, offset)
            offset += 8

            abs_offset = base_offset + rel_offset
            entries.append(
                Entry(
                    name=name,
                    size=size,
                    packed_size=None,
                    offset=abs_offset,
                    type=_get_entry_type(name),
                )
            )

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def _list_entries_v3(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        reader.seek(4)
        index_size = reader.read_u32()
        data_offset = index_size + 8

        reader.seek(12)
        raw_packed_index = reader.read_bytes(data_offset - 12)
        bits = _MsbBitStream(raw_packed_index)
        bits.get_next_bit()

        # Read dictionary
        dict_size = struct.unpack("<i", bytes([bits.get_bits(8) for _ in range(4)]))[0]
        if dict_size < 0 or dict_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(f"Invalid AFA v3 dictionary size {dict_size} in '{path.name}'")
        dict_buf = bytearray(dict_size)
        rnd = _AfaRandomGenerator(dict_size)
        for i in range(dict_size):
            count = rnd.get_next() & 3
            bits.get_bits(count + 1)
            rnd.get_next()
            dict_buf[i] = bits.get_bits(8)

        packed_size = struct.unpack("<i", bytes([bits.get_bits(8) for _ in range(4)]))[0]
        unpacked_size = struct.unpack("<i", bytes([bits.get_bits(8) for _ in range(4)]))[0]
        if packed_size < 0 or packed_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(f"Invalid AFA v3 packed index size {packed_size} in '{path.name}'")

        packed_bytes = bytearray(packed_size)
        for i in range(packed_size):
            packed_bytes[i] = bits.get_bits(8)

        zlib_index = safe_zlib_decompress(bytes(packed_bytes))
        index_bits = _MsbBitStream(zlib_index)
        index_bits.get_next_bit()

        count = struct.unpack("<i", bytes([index_bits.get_bits(8) for _ in range(4)]))[0]
        entries: list[Entry] = []

        for _ in range(count):
            if index_bits.get_bits(2) == -1:
                break
            name_len = struct.unpack("<i", bytes([index_bits.get_bits(8) for _ in range(4)]))[0]
            name_ushorts = []
            rnd_name = _AfaRandomGenerator(name_len)
            for _ in range(name_len):
                cnt = rnd_name.get_next() & 3
                index_bits.get_bits(cnt + 1)
                rnd_name.get_next()
                lo = index_bits.get_bits(8)
                hi = index_bits.get_bits(8)
                name_ushorts.append(lo | (hi << 8))

            name_bytes = bytes([dict_buf[us] ^ 0xA4 for us in name_ushorts])
            try:
                name = name_bytes.decode("cp932")
            except UnicodeDecodeError:
                name = name_bytes.decode("utf-8", errors="replace")

            # Skip unknown int32s
            for _ in range(8):
                index_bits.get_bits(8)

            rel_offset = struct.unpack("<i", bytes([index_bits.get_bits(8) for _ in range(4)]))[0]
            file_size = struct.unpack("<i", bytes([index_bits.get_bits(8) for _ in range(4)]))[0]

            entries.append(
                Entry(
                    name=name,
                    size=file_size,
                    packed_size=None,
                    offset=data_offset + rel_offset,
                    type=_get_entry_type(name),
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
        """Extract and descramble a single entry's bytes."""
        reader.seek(entry.offset)
        if entry.size <= 0x10:
            return reader.read_bytes(entry.size)

        magic = reader.peek(4)
        if magic == AFF_MAGIC:
            # Skip 16-byte AFF header
            reader.seek(entry.offset + 0x10)
            data_size = entry.size - 0x10
            enc_len = min(0x40, data_size)
            prefix = bytearray(reader.read_bytes(enc_len))
            for i in range(len(prefix)):
                prefix[i] ^= AFF_KEY[i & 0xF]

            if data_size <= 0x40:
                return bytes(prefix)

            rest = reader.read_bytes(data_size - enc_len)
            return bytes(prefix) + rest

        return reader.read_bytes(entry.size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new AliceSoft System 4 (v2) AFA archive."""
        entries_data: list[tuple[str, bytes, bytes]] = []
        for rel_path in files:
            norm_name = rel_path.replace("/", "\\").lstrip("\\")
            try:
                name_bytes = norm_name.encode("cp932")
            except UnicodeEncodeError:
                name_bytes = norm_name.encode("utf-8")

            full_path = (Path(base_dir) / rel_path) if base_dir else Path(rel_path)
            raw_data = full_path.read_bytes()
            entries_data.append((norm_name, name_bytes, raw_data))

        # First pass: build index to determine packed size and aligned base_offset
        def build_index_data(base_offset: int) -> tuple[bytes, list[tuple[int, int]]]:
            index_buf = bytearray()
            entry_positions: list[tuple[int, int]] = []
            curr_offset = base_offset
            for _, name_bytes, raw_data in entries_data:
                name_len = len(name_bytes)
                index_step = (name_len + 3) & ~3
                padded_name = name_bytes.ljust(index_step, b"\x00")

                rel_offset = curr_offset - base_offset
                size = len(raw_data)
                index_buf.extend(struct.pack("<ii", name_len, index_step))
                index_buf.extend(padded_name)
                index_buf.extend(struct.pack("<iiII", 0, 0, rel_offset, size))

                entry_positions.append((curr_offset, size))
                curr_offset += size
            return bytes(index_buf), entry_positions

        # Estimate base offset aligned to 4KB (0x1000)
        temp_idx, _ = build_index_data(0x1000)
        temp_packed = zlib.compress(temp_idx, level=9)
        needed_header_size = 0x2C + len(temp_packed)
        base_offset = ((needed_header_size + 4095) // 4096) * 4096

        final_idx, entry_positions = build_index_data(base_offset)
        final_packed = zlib.compress(final_idx, level=9)

        # Write AFAH header
        output.seek(0)
        header = struct.pack(
            "<4sI8sIII4sIII",
            AFA_SIGNATURE,
            0x1C,
            ALIC_ARCH_MAGIC,
            2,  # version 2
            1,  # flags
            base_offset,
            INFO_MAGIC,
            len(final_packed),
            len(final_idx),
            len(entries_data),
        )
        output.write(header)
        output.write(final_packed)

        # Pad up to base_offset
        curr_pos = output.tell()
        if curr_pos < base_offset:
            output.write(b"\x00" * (base_offset - curr_pos))

        # Write file payloads
        for _, _, raw_data in entries_data:
            output.write(raw_data)

