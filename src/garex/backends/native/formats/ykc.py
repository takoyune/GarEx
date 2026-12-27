"""Yuka Script Engine YKC (.ykc) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Yuka/ArcYKC.cs
- Specification: docs/formats/YKC.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

YKC_MAGIC = b"YKC0"
YKC_VER_01 = 0x3130  # CP932 / Shift-JIS
YKC_VER_02 = 0x3230  # UTF-8
YKC_HEADER_SIZE = 0x18
YKC_ENTRY_SIZE = 0x14
MAX_YKC_ENTRIES = 500_000


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("bmp", "png", "jpg", "jpeg", "ykg"):
        return "image"
    if ext in ("wav", "ogg", "mp3"):
        return "audio"
    if ext in ("yks", "txt", "scr"):
        return "script"
    return "unknown"


def _decode_name(raw: bytes, encoding: str) -> str:
    null_pos = raw.find(b"\x00")
    if null_pos != -1:
        raw = raw[:null_pos]
    return raw.decode(encoding, errors="replace").replace("\\", "/")


@register_format
class YkcFormat(NativeFormat):
    """Yuka Script Engine YKC resource archive decoder and creator."""

    tag: ClassVar[str] = "YKC"
    description: ClassVar[str] = "Yuka engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("ykc", "dat")
    aliases: ClassVar[tuple[str, ...]] = ("YKC001", "YKC002", "YUKA")
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for YKC0 magic, valid version, and bounded index table."""
        if reader.length < YKC_HEADER_SIZE:
            return False
        try:
            reader.seek(0)
            magic = reader.read_bytes(4)
            if magic != YKC_MAGIC:
                return False
            version = reader.read_u32()
            if version not in (YKC_VER_01, YKC_VER_02):
                return False
            reader.seek(0x10)
            index_offset = reader.read_u32()
            index_length = reader.read_u32()
            if index_offset >= reader.length or index_length < YKC_ENTRY_SIZE:
                return False
            if index_offset + index_length > reader.length:
                return False
            count = index_length // YKC_ENTRY_SIZE
            return 0 < count <= MAX_YKC_ENTRIES
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all entries in the YKC archive."""
        if reader.length < YKC_HEADER_SIZE:
            raise CorruptArchiveError("YKC archive header truncated")

        reader.seek(0)
        magic = reader.read_bytes(4)
        if magic != YKC_MAGIC:
            raise CorruptArchiveError("Invalid YKC archive signature")

        version = reader.read_u32()
        if version == YKC_VER_01:
            encoding = "cp932"
        elif version == YKC_VER_02:
            encoding = "utf-8"
        else:
            raise CorruptArchiveError(f"Unsupported YKC version: 0x{version:08X}")

        reader.seek(0x10)
        index_offset = reader.read_u32()
        index_length = reader.read_u32()
        count = index_length // YKC_ENTRY_SIZE

        if (
            index_offset >= reader.length
            or index_length == 0
            or index_offset + index_length > reader.length
            or count <= 0
            or count > MAX_YKC_ENTRIES
        ):
            raise CorruptArchiveError(
                f"Invalid YKC index table bounds (offset={index_offset}, length={index_length})"
            )

        raw_records: list[tuple[int, int, int, int]] = []
        reader.seek(index_offset)
        for _ in range(count):
            name_offset, name_length, offset, size, _reserved = struct.unpack(
                "<IIIII", reader.read_exact(YKC_ENTRY_SIZE)
            )
            if offset + size > reader.length:
                raise CorruptArchiveError(
                    f"YKC entry payload out of bounds (offset={offset}, size={size})"
                )
            if name_offset + name_length > reader.length:
                raise CorruptArchiveError(
                    f"YKC entry name out of bounds (offset={name_offset}, length={name_length})"
                )
            raw_records.append((name_offset, name_length, offset, size))

        entries: list[Entry] = []
        for name_offset, name_length, offset, size in raw_records:
            reader.seek(name_offset)
            name = _decode_name(reader.read_exact(name_length), encoding)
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
        """Extract a single entry, decrypting YKS001 script bytecode when flagged."""
        if entry.size == 0:
            return b""
        if entry.offset < 0 or entry.offset + entry.size > reader.length:
            raise CorruptArchiveError(f"Entry '{entry.name}' extends beyond YKC archive bounds")

        reader.seek(entry.offset)
        raw = reader.read_exact(entry.size)

        if (
            len(raw) >= 0x24
            and entry.name.lower().endswith(".yks")
            and raw[0:6] == b"YKS001"
            and struct.unpack_from("<H", raw, 6)[0] == 1
        ):
            text_offset = struct.unpack_from("<I", raw, 0x20)[0]
            if text_offset <= len(raw):
                buf = bytearray(raw)
                for i in range(text_offset, len(buf)):
                    buf[i] ^= 0xAA
                buf[6] = 0
                return bytes(buf)

        return raw

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new YKC001 (CP932) archive."""
        output.seek(0)
        output.write(b"\x00" * YKC_HEADER_SIZE)

        payload_meta: list[tuple[str, int, int]] = []
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            content = full_path.read_bytes()
            offset = output.tell()
            output.write(content)
            payload_meta.append((clean_name, offset, len(content)))

        name_table: list[tuple[int, int]] = []
        for clean_name, _, _ in payload_meta:
            raw_name = clean_name.encode("cp932", errors="replace") + b"\x00"
            name_offset = output.tell()
            output.write(raw_name)
            name_table.append((name_offset, len(raw_name)))

        index_offset = output.tell()
        for (_, pay_off, pay_size), (name_off, name_len) in zip(payload_meta, name_table):
            output.write(struct.pack("<IIIII", name_off, name_len, pay_off, pay_size, 0))
        index_length = output.tell() - index_offset

        output.seek(0)
        output.write(b"YKC001\x00\x00")
        output.write(struct.pack("<IIII", YKC_HEADER_SIZE, 0, index_offset, index_length))
