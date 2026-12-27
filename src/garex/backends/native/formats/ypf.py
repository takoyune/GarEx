"""YU-RIS YPF archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Yuris/ArcYPF.cs
- Specification: docs/formats/YPF.md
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

YPF_SIGNATURE = b"YPF\x00"

SWAP_TABLE_00 = bytes([
    0x03, 0x48, 0x06, 0x35,
    0x0C, 0x10, 0x11, 0x19, 0x1C, 0x1E,
    0x09, 0x0B, 0x0D, 0x13, 0x15, 0x1B, 0x20, 0x23, 0x26, 0x29, 0x2C, 0x2F, 0x2E, 0x32,
])
SWAP_TABLE_04 = bytes([
    0x0C, 0x10, 0x11, 0x19, 0x1C, 0x1E,
    0x09, 0x0B, 0x0D, 0x13, 0x15, 0x1B, 0x20, 0x23, 0x26, 0x29, 0x2C, 0x2F, 0x2E, 0x32,
])
SWAP_TABLE_10 = bytes([
    0x09, 0x0B, 0x0D, 0x13, 0x15, 0x1B, 0x20, 0x23, 0x26, 0x29, 0x2C, 0x2F, 0x2E, 0x32,
])


def _decrypt_swap(table: bytes, val: int) -> int:
    try:
        idx = table.index(val)
        return table[idx - 1] if (idx & 1 != 0) else table[idx + 1]
    except ValueError:
        return val


def _decrypt_length(table: bytes, enc_byte: int) -> int:
    return _decrypt_swap(table, enc_byte ^ 0xFF)


def _encrypt_length(table: bytes, length: int) -> int:
    return (_decrypt_swap(table, length) ^ 0xFF) & 0xFF


def _get_swap_table(version: int) -> bytes:
    if version < 0x100:
        return SWAP_TABLE_04
    elif 0x12C <= version < 0x196:
        return SWAP_TABLE_10
    else:
        return SWAP_TABLE_00


def _get_file_type(version: int, name: str) -> int:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext == "ybn":
        return 0
    if ext == "bmp":
        return 1
    if ext == "png":
        return 2
    if ext in ("jpg", "jpeg"):
        return 3
    if ext == "gif":
        return 4
    if ext == "avi" and version == 0xF7:
        return 5
    if ext == "ycg":
        return 8
    if ext == "psb":
        return 9
    type_id = 0
    if ext == "wav":
        type_id = 5
    elif ext == "ogg":
        type_id = 6
    elif ext == "psd":
        type_id = 7
    if version == 0xF7 and type_id != 0:
        type_id += 1
    return type_id


@register_format
class YpfFormat(NativeFormat):
    """YU-RIS YPF archive decoder and creator."""

    tag: ClassVar[str] = "YPF"
    description: ClassVar[str] = "Yu-Ris game engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("ypf",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for YU-RIS YPF archive signature and sane directory structure."""
        if reader.length < 0x20:
            return False
        try:
            reader.seek(0)
            sig = reader.read_bytes(4)
            if sig != YPF_SIGNATURE:
                return False
            version = reader.read_u32()
            count = reader.read_i32()
            dir_size = reader.read_u32()
            if count <= 0 or count > 500000:
                return False
            if dir_size < count * 0x17 or dir_size > reader.length:
                return False
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse directory table of YU-RIS YPF archive."""
        reader.seek(0)
        sig = reader.read_bytes(4)
        if sig != YPF_SIGNATURE:
            raise CorruptArchiveError(f"Invalid YPF signature in '{path.name}'")

        version = reader.read_u32()
        count = reader.read_i32()
        dir_size = reader.read_u32()

        if count <= 0 or count > 500000 or dir_size < count * 0x17 or dir_size > reader.length:
            raise CorruptArchiveError(f"Corrupt or invalid YPF directory header in '{path.name}'")

        table = _get_swap_table(version)
        extra_header_size = 4 if version >= 0x1D9 else (8 if version == 0xDE else 0)
        extra_size = 0x12 + extra_header_size

        reader.seek(0x20)
        dir_read_len = min(dir_size, reader.remaining())
        dir_bytes = reader.read_bytes(dir_read_len)
        dir_offset = 0
        entries: list[Entry] = []
        guess_key = True
        key = 0

        for _ in range(count):
            if dir_offset + 5 + extra_size > len(dir_bytes):
                raise CorruptArchiveError(f"Premature end of YPF directory in '{path.name}'")

            name_hash, enc_len = struct.unpack_from("<IB", dir_bytes, dir_offset)
            raw_len = _decrypt_length(table, enc_len)
            dir_offset += 5

            if dir_offset + raw_len + extra_size > len(dir_bytes):
                raise CorruptArchiveError(f"Entry filename exceeds directory size in '{path.name}'")

            raw_name = bytearray(dir_bytes[dir_offset:dir_offset + raw_len])
            dir_offset += raw_len

            if guess_key:
                if raw_len >= 4:
                    key = raw_name[-4] ^ ord(".")
                guess_key = False

            if key != 0:
                for j in range(len(raw_name)):
                    raw_name[j] ^= key

            try:
                name = raw_name.decode("cp932")
            except UnicodeDecodeError:
                name = raw_name.decode("utf-8", errors="replace")

            type_id, is_packed, unpacked_sz, packed_sz, file_off, file_chk = struct.unpack_from(
                "<BBI III", dir_bytes, dir_offset
            )
            dir_offset += extra_size

            if type_id == 0:
                entry_type = "script"
            elif type_id in (1, 2, 3, 4, 8, 9):
                entry_type = "image"
            elif type_id == 5:
                entry_type = "video" if version == 0xF7 else "audio"
            elif type_id == 6:
                entry_type = "audio"
            elif type_id == 7:
                entry_type = "audio" if version == 0xF7 else "image"
            else:
                entry_type = "unknown"

            entries.append(
                Entry(
                    name=name,
                    size=unpacked_sz,
                    packed_size=packed_sz if is_packed != 0 else None,
                    offset=file_off,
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
        """Extract and decompress a single entry's bytes."""
        reader.seek(entry.offset)
        if entry.packed_size is not None and entry.packed_size > 0:
            compressed = reader.read_bytes(entry.packed_size)
            return safe_zlib_decompress(compressed)
        elif entry.size > 0:
            return reader.read_bytes(entry.size)
        return b""

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new YU-RIS YPF archive."""
        version = 0x122
        table = _get_swap_table(version)
        key = 0

        entries_meta: list[dict[str, object]] = []
        for rel_path in files:
            norm_name = rel_path.replace("/", "\\").lstrip("\\")
            try:
                name_bytes = norm_name.encode("cp932")
            except UnicodeEncodeError:
                name_bytes = norm_name.encode("utf-8")

            if len(name_bytes) > 255:
                raise ValueError(f"Filename too long for YPF format: '{rel_path}'")

            name_hash = zlib.crc32(name_bytes) & 0xFFFFFFFF
            file_type = _get_file_type(version, norm_name)
            is_packed = 1 if file_type == 0 else 0

            entries_meta.append({
                "rel_path": rel_path,
                "norm_name": norm_name,
                "name_bytes": name_bytes,
                "name_hash": name_hash,
                "file_type": file_type,
                "is_packed": is_packed,
            })

        # Upstream GARbro sorts directory entries by NameHash
        entries_meta.sort(key=lambda x: int(x["name_hash"]))

        # In upstream YPF, data_offset is written into header field 3 (dir_size)
        table_bytes_len = sum(0x17 + len(e["name_bytes"]) for e in entries_meta)
        data_offset = 0x20 + table_bytes_len

        output.seek(data_offset)
        for e in entries_meta:
            rel_path = str(e["rel_path"])
            full_path = (Path(base_dir) / rel_path) if base_dir else Path(rel_path)
            raw_data = full_path.read_bytes()

            unpacked_sz = len(raw_data)
            if e["is_packed"]:
                compressed = zlib.compress(raw_data, level=9)
                stored_data = compressed
                packed_sz = len(compressed)
            else:
                stored_data = raw_data
                packed_sz = unpacked_sz

            checksum = zlib.adler32(stored_data) & 0xFFFFFFFF
            entry_offset = output.tell()
            output.write(stored_data)

            e["unpacked_sz"] = unpacked_sz
            e["packed_sz"] = packed_sz
            e["checksum"] = checksum
            e["offset"] = entry_offset

        # Seek to beginning to write header and directory index
        output.seek(0)
        output.write(struct.pack("<4sIII16s", YPF_SIGNATURE, version, len(entries_meta), data_offset, b"\x00" * 16))

        for e in entries_meta:
            name_bytes = bytes(e["name_bytes"])
            enc_len = _encrypt_length(table, len(name_bytes))
            # XOR name bytes with key
            obf_name = bytes([b ^ key for b in name_bytes])

            output.write(struct.pack("<IB", int(e["name_hash"]), enc_len))
            output.write(obf_name)
            output.write(struct.pack(
                "<BBI III",
                int(e["file_type"]),
                int(e["is_packed"]),
                int(e["unpacked_sz"]),
                int(e["packed_sz"]),
                int(e["offset"]),
                int(e["checksum"]),
            ))
