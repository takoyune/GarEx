"""Caramel BOX ARC3 (.bin / .ar3 / .ac3) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/CaramelBox/ArcARC3.cs
- Specification: docs/formats/CARAMEL_ARC3.md
"""

from __future__ import annotations

import dataclasses
import io
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry


def _detect_type_from_ext(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("wav", "ogg", "mp3"):
        return "audio"
    if ext in ("png", "bmp", "jpg", "jpeg", "lze"):
        return "image"
    if ext in ("scb", "txt", "anb"):
        return "script"
    return "unknown"


class _LzBitStream:
    """MSB bitstream reading from a binary stream two bytes at a time."""

    def __init__(self, stream: BinaryIO) -> None:
        self.stream = stream
        self.bits = 0
        self.cached_bits = 0

    def reset(self) -> None:
        self.bits = 0
        self.cached_bits = 0

    def get_bits(self, count: int) -> int:
        while self.cached_bits < count:
            b1 = self.stream.read(1)
            if not b1:
                return -1
            self.bits = (self.bits << 8) | b1[0]
            self.cached_bits += 8
            b2 = self.stream.read(1)
            if b2:
                self.bits = (self.bits << 8) | b2[0]
                self.cached_bits += 8
        mask = (1 << count) - 1
        self.cached_bits -= count
        return (self.bits >> self.cached_bits) & mask

    def get_next_bit(self) -> int:
        return self.get_bits(1)


def _lze_get_integer(bits: _LzBitStream) -> int:
    length = 0
    for _ in range(16):
        if bits.get_next_bit() != 0:
            break
        length += 1
    v = 1 << length
    if length > 0:
        extra = bits.get_bits(length)
        if extra == -1:
            return -1
        v |= extra
    return v


def _unpack_lze(stream: BinaryIO, unpacked_size: int) -> bytes:
    """Decompress a Caramel BOX LZE compressed stream."""
    output = bytearray(unpacked_size)
    dst = 0
    bits = _LzBitStream(stream)

    while dst < len(output):
        hdr = stream.read(4)
        if len(hdr) < 4:
            break
        if hdr[:2] != b"ze":
            raise CorruptArchiveError(f"Malformed LZE chunk header: {hdr[:2]!r}")

        chunk_length = (hdr[2] << 8) | hdr[3]
        bits.reset()
        output_end = dst + chunk_length

        while dst < output_end:
            count = _lze_get_integer(bits)
            if count == -1:
                break
            count -= 1
            while count > 0:
                data = bits.get_bits(8)
                if data == -1:
                    break
                if dst < output_end:
                    output[dst] = data
                    dst += 1
                count -= 1

            if count > 0 or dst >= output_end:
                break

            offset = _lze_get_integer(bits)
            if offset == -1:
                break
            count = _lze_get_integer(bits)
            if count == -1:
                break

            # Copy overlapped bytes from history window
            for _ in range(count):
                if dst < output_end:
                    output[dst] = output[dst - offset]
                    dst += 1

    return bytes(output)


@dataclass
class _RawIndexEntry:
    name: str
    offset: int


@register_format
class CaramelArc3Format(NativeFormat):
    """Caramel BOX ARC3 resource archive format handler."""

    tag: ClassVar[str] = "ARC3"
    description: ClassVar[str] = "Caramel BOX resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("bin", "ar3", "ac3")
    aliases: ClassVar[tuple[str, ...]] = ("ARC3", "CARAMEL", "CARAMELBOX")
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Check if file has ARC3 magic and valid index structure."""
        if reader.length < 0x20:
            return False

        try:
            reader.seek(0)
            magic = reader.read_exact(4)
            if magic != b"arc3":
                return False

            version, cluster_size, base_offset = struct.unpack(">III", reader.read_exact(12))
            reader.seek(0x18)
            index_offset, index_size = struct.unpack(">II", reader.read_exact(8))

            if index_size == 0 or cluster_size == 0:
                return False

            index_start = index_offset * cluster_size
            if index_start + index_size > reader.length:
                return False

            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all entries in the Caramel BOX ARC3 archive."""
        file_size = reader.length
        reader.seek(0)
        magic = reader.read_exact(4)
        if magic != b"arc3":
            raise CorruptArchiveError("Not a valid ARC3 archive")

        version, cluster_size, base_offset = struct.unpack(">III", reader.read_exact(12))
        reader.seek(0x18)
        index_offset, index_size = struct.unpack(">II", reader.read_exact(8))

        if index_size == 0 or cluster_size == 0:
            raise CorruptArchiveError("Invalid ARC3 index dimensions")

        index_start = index_offset * cluster_size
        reader.seek(index_start)
        index_bytes = reader.read_exact(index_size)

        cur = 0
        name_buffer = bytearray(0x10)
        current_name_length = 0
        new_name = False
        last_entry_offset = 0x7FFFFFFF
        raw_entries: list[_RawIndexEntry] = []
        prev_entry: _RawIndexEntry | None = None

        # 1. Parse delta-encoded filename index
        while cur < index_size:
            b = index_bytes[cur]
            cur += 1
            name_offset = b >> 4
            name_length = b & 0xF

            if name_offset != 0xF:
                chunk = index_bytes[cur : cur + name_length]
                name_buffer[name_offset : name_offset + name_length] = chunk
                cur += name_length
                current_name_length = name_offset + name_length
            elif name_length == 0xF:
                name_buffer[current_name_length - 1] = (name_buffer[current_name_length - 1] + 1) & 0xFF
            elif name_length != 0:
                chunk = index_bytes[cur : cur + name_length]
                name_buffer[:name_length] = chunk
                cur += name_length
                current_name_length = name_length
                new_name = True
            else:
                off = (index_bytes[cur] << 16) | (index_bytes[cur + 1] << 8) | index_bytes[cur + 2]
                off_adj = abs(off - index_offset)
                if off_adj < last_entry_offset:
                    last_entry_offset = off_adj
                if prev_entry is not None:
                    prev_entry.offset = (last_entry_offset + base_offset) * cluster_size

            last_entry_offset = (index_bytes[cur] << 16) | (index_bytes[cur + 1] << 8) | index_bytes[cur + 2]
            cur += 3
            if new_name:
                cur += 3
                new_name = False

            if current_name_length > 3:
                stem = name_buffer[3:current_name_length].decode("cp932", errors="replace")
                ext = name_buffer[:3].decode("cp932", errors="replace")
                name = f"{stem}.{ext}"
            else:
                name = name_buffer[:current_name_length].decode("cp932", errors="replace")

            ent_offset = (last_entry_offset + base_offset) * cluster_size
            if ent_offset >= file_size:
                raise CorruptArchiveError(f"Entry offset exceeds file bounds: {ent_offset}")

            raw_ent = _RawIndexEntry(name=name, offset=ent_offset)
            raw_entries.append(raw_ent)
            prev_entry = raw_ent

        # 2. Read attributes from per-file descriptor headers (0x20 bytes each)
        entries: list[Entry] = []
        long_info_entry: Entry | None = None

        for raw_ent in raw_entries:
            reader.seek(raw_ent.offset + 8)
            raw_size = reader.read_u32_be()
            reader.seek(raw_ent.offset + 0x14)
            flags = reader.read_u32_be()
            is_encrypted = (flags == 2)

            payload_offset = raw_ent.offset + 0x20
            reader.seek(payload_offset)
            sig_bytes = reader.read_exact(4)
            if is_encrypted:
                sig_bytes = bytes((b ^ 0xFF) for b in sig_bytes)

            if sig_bytes[:2] == b"lz":
                # Packed LZE file
                reader.seek(payload_offset + 2)
                unpacked_sz = reader.read_u32_be()
                if is_encrypted:
                    unpacked_sz ^= 0xFFFFFFFF
                real_offset = payload_offset + 6
                size = unpacked_sz
                packed_size = raw_size - 6
            else:
                real_offset = payload_offset
                size = raw_size
                packed_size = None

            entry_type = _detect_type_from_ext(raw_ent.name)
            ent = Entry(
                name=raw_ent.name,
                size=size,
                packed_size=packed_size,
                offset=real_offset,
                type=entry_type,
            )
            entries.append(ent)
            if long_info_entry is None and raw_ent.name == "longinfo.$$$":
                long_info_entry = ent

        # 3. Apply longinfo.$$$ mapping if available
        if version > 1 and long_info_entry is not None:
            try:
                table = self.read_entry(reader, long_info_entry)
                count = struct.unpack("<I", table[:4])[0]
                names_pos = 4 + count * 8
                name_map: dict[str, str] = {}
                idx_pos = 4
                for _ in range(count):
                    k_off, v_off = struct.unpack("<II", table[idx_pos : idx_pos + 8])
                    idx_pos += 8
                    k = table[names_pos + k_off :].split(b"\x00")[0].decode("cp932", errors="replace")
                    v = table[names_pos + v_off :].split(b"\x00")[0].decode("cp932", errors="replace")
                    name_map[k] = v

                mapped_entries: list[Entry] = []
                for e in entries:
                    if e.name in name_map:
                        new_name = name_map[e.name]
                        mapped_entries.append(dataclasses.replace(e, name=new_name, type=_detect_type_from_ext(new_name)))
                    else:
                        mapped_entries.append(e)
                entries = mapped_entries
            except Exception:
                pass  # Fall back to original entry names

        # Replace any remaining invalid filename character '*' with fullwidth '＊'
        sanitized_entries: list[Entry] = []
        for e in entries:
            if "*" in e.name:
                sanitized_entries.append(dataclasses.replace(e, name=e.name.replace("*", "\uff0a")))
            else:
                sanitized_entries.append(e)
        entries = sanitized_entries

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract and decompress an entry from the Caramel BOX ARC3 archive."""
        if entry.size == 0 and entry.packed_size is None:
            return b""

        # Check encryption flag from header at base of entry
        # If packed, base is entry.offset - 0x26; if unpacked, base is entry.offset - 0x20
        header_base = (entry.offset - 0x26) if entry.packed_size is not None else (entry.offset - 0x20)
        reader.seek(header_base + 0x14)
        flags = reader.read_u32_be()
        is_encrypted = (flags == 2)

        data_size = entry.packed_size if entry.packed_size is not None else entry.size
        reader.seek(entry.offset)
        raw_payload = reader.read_exact(data_size)

        if is_encrypted:
            raw_payload = bytes((b ^ 0xFF) for b in raw_payload)

        if entry.packed_size is not None:
            return _unpack_lze(io.BytesIO(raw_payload), entry.size)

        return raw_payload
