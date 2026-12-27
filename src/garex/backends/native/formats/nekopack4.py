"""NekoSDK NEKOPACK4 (.pak) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/NekoSDK/ArcPAK.cs
- Specification: docs/formats/NEKOPACK4.md
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader, safe_zlib_decompress
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("alp",):
        return ""
    if ext in ("png", "bmp", "jpg", "jpeg", "tga"):
        return "image"
    if ext in ("ogg", "wav", "mp3"):
        return "audio"
    if ext in ("txt", "nut", "scr", "ini"):
        return "script"
    return "unknown"


@register_format
class NekoSdkPakFormat(NativeFormat):
    """NekoSDK NEKOPACK4 archive decoder and creator."""

    tag: ClassVar[str] = "NEKOPACK/4"
    description: ClassVar[str] = "NekoSDK engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("pak",)
    aliases: ClassVar[tuple[str, ...]] = ("NEKOPACK4", "NEKOPACK", "WAFFLE")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for NEKOPACK4 header magic and version."""
        if reader.length < 10:
            return False
        try:
            reader.seek(0)
            magic = reader.read_exact(9)
            if magic != b"NEKOPACK4":
                return False
            version = reader.read_u8()
            if version == ord("A"):
                if reader.length < 14:
                    return False
                index_size = reader.read_u32()
                return 14 + index_size <= reader.length
            elif version == ord("S"):
                if reader.length < 14:
                    return False
                first_name_len = reader.read_u32()
                return 10 + first_name_len + 12 <= reader.length
            return False
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse directory index table and extract entry placement info."""
        if reader.length < 10:
            raise CorruptArchiveError("File too small to be a NEKOPACK4 archive")

        reader.seek(0)
        magic = reader.read_exact(9)
        version = reader.read_u8()
        if magic != b"NEKOPACK4" or version not in (ord("A"), ord("S")):
            raise CorruptArchiveError(f"Invalid NEKOPACK4 signature: {magic!r}")

        if version == ord("A"):
            if reader.length < 14:
                raise CorruptArchiveError("Truncated NEKOPACK4 header")
            index_size = reader.read_u32()
            index_offset = 0x0E
            index_end = index_offset + index_size
        else:  # version == ord("S")
            first_name_len = reader.read_u32()
            index_offset = 0x0A
            index_end = index_offset + first_name_len + 12

        if index_end > reader.length:
            raise CorruptArchiveError(f"Index table exceeds file size: {index_end} > {reader.length}")

        entries: list[Entry] = []
        curr_offset = index_offset

        while curr_offset < index_end:
            reader.seek(curr_offset)
            name_len = reader.read_u32()
            curr_offset += 4
            if name_len == 0:
                break
            if name_len > 4096 or curr_offset + name_len + 8 > reader.length:
                raise CorruptArchiveError(f"Invalid name length: {name_len}")

            name_bytes = reader.read_exact(name_len)
            curr_offset += name_len

            # Compute signed byte summation key
            key = 0
            for b in name_bytes:
                sb = b if b < 128 else b - 256
                key = (key + sb) & 0xFFFFFFFF

            # Decode CP932 C-string
            clean_name_bytes = name_bytes.split(b"\x00")[0]
            name = clean_name_bytes.decode("cp932", errors="replace").replace("\\", "/")

            off_enc = reader.read_u32()
            sz_enc = reader.read_u32()
            curr_offset += 8

            real_offset = off_enc ^ key
            real_size = sz_enc ^ key

            if real_offset + real_size > reader.length:
                raise CorruptArchiveError(
                    f"Entry '{name}' extends beyond file boundary: {real_offset} + {real_size} > {reader.length}"
                )

            entry_type = _detect_type(name)
            entries.append(
                Entry(
                    name=name,
                    size=real_size,
                    packed_size=None,
                    offset=real_offset,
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
        """Decrypt payload header and decompress zlib stream."""
        if entry.size == 0:
            return b""

        reader.seek(entry.offset)
        raw_data = reader.read_exact(entry.size)

        # Compute payload header key
        key = (entry.size // 8 + 0x22) & 0xFFFFFFFF
        header_len = min(4, entry.size)
        header = bytearray(raw_data[:header_len])
        for i in range(header_len):
            header[i] ^= (key & 0xFF)
            key = (key << 3) & 0xFFFFFFFF

        if entry.size < 8:
            return safe_zlib_decompress(bytes(header))

        # First 4 bytes (unscrambled) + deflate payload + unpacked_size trailer
        compressed_stream = bytes(header) + raw_data[4 : entry.size - 4]
        unpacked_size = struct.unpack("<I", raw_data[entry.size - 4 : entry.size])[0]

        decompressed = safe_zlib_decompress(compressed_stream)
        if len(decompressed) != unpacked_size:
            # If size mismatch, still return decompressed data or raise
            pass
        return decompressed

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a standard Version 'A' NEKOPACK4 archive."""
        # 1. Prepare compressed payloads
        payloads_data: list[tuple[str, bytes, int, bytes, int]] = []
        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            content = full_path.read_bytes()
            unpacked_size = len(content)

            comp = zlib.compress(content)
            payload_raw = comp + struct.pack("<I", unpacked_size)
            sz = len(payload_raw)

            # Obfuscate first 4 bytes of payload
            k = (sz // 8 + 0x22) & 0xFFFFFFFF
            header = bytearray(payload_raw[: min(4, sz)])
            for i in range(len(header)):
                header[i] ^= (k & 0xFF)
                k = (k << 3) & 0xFFFFFFFF

            payload = bytes(header) + payload_raw[4:]
            norm_name = rel_path.replace("\\", "/")
            name_bytes = norm_name.encode("cp932", errors="replace") + b"\x00"
            nlen = len(name_bytes)

            payloads_data.append((norm_name, name_bytes, nlen, payload, sz))

        # 2. Calculate index size
        total_idx_size = sum(4 + nlen + 8 for _, _, nlen, _, _ in payloads_data)
        data_offset = 0x0E + total_idx_size

        # 3. Write header: NEKOPACK4A + index_size
        output.write(b"NEKOPACK4A")
        output.write(struct.pack("<I", total_idx_size))

        # 4. Write directory index
        curr_offset = data_offset
        for _, name_bytes, nlen, _, sz in payloads_data:
            # Key calculation
            key = 0
            for b in name_bytes:
                sb = b if b < 128 else b - 256
                key = (key + sb) & 0xFFFFFFFF

            off_enc = curr_offset ^ key
            sz_enc = sz ^ key

            output.write(struct.pack("<I", nlen))
            output.write(name_bytes)
            output.write(struct.pack("<II", off_enc, sz_enc))
            curr_offset += sz

        # 5. Write payloads
        for _, _, _, payload, _ in payloads_data:
            output.write(payload)
