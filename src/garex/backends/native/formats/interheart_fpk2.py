"""Interheart resource archive (FPK/2.00) format implementation (Pure Python).

Reference:
- Upstream C# implementation: https://github.com/morkt/GARbro/blob/master/ArcFormats/Interheart/ArcFPK2.cs
- Specification: docs/formats/FPK_200.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_FPK2_SIGNATURE = b"FPK "  # 0x204B5046 little-endian
_FPK2_VERSION = b"2.00"
_HEADER_SIZE = 0x20
_COUNT_OFFSET = 0x1C
_ENTRY_SIZE = 0x20
_NAME_OFFSET = 0x08
_NAME_SIZE = 0x18
_MAX_ENTRY_COUNT = 0x40000  # GARbro IsSaneCount upper bound

_ZLC2_MAGIC = b"ZLC2"  # 0x32434C5A little-endian
_ZLC2_MAX_LAYERS = 16
_ZLC2_MAX_OUTPUT_SIZE = 256 * 1024 * 1024  # 256 MiB safety cap

_IMAGE_EXTS = frozenset({"bmp", "kg", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "flac", "opus", "m4a", "wma"})
_SCRIPT_EXTS = frozenset({"txt", "scr", "spt", "ks", "xml", "json", "csv", "ini"})


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


def _decode_name(raw_field: bytes) -> str:
    trimmed = raw_field.split(b"\x00", 1)[0]
    return trimmed.decode("cp932", errors="replace")


def _read_header(reader: BinaryReader) -> int:
    """Validate the FPK/2.00 header and return the entry count."""
    file_size = reader.length
    if file_size < _HEADER_SIZE:
        raise CorruptArchiveError(f"FPK/2.00 archive header truncated (size={file_size})")

    reader.seek(0)
    header = reader.read_exact(_HEADER_SIZE)
    if header[:4] != _FPK2_SIGNATURE or header[4:8] != _FPK2_VERSION:
        raise CorruptArchiveError(f"Invalid FPK/2.00 signature: {header[:8]!r}")

    (count,) = struct.unpack_from("<i", header, _COUNT_OFFSET)
    if count <= 0 or count >= _MAX_ENTRY_COUNT:
        raise CorruptArchiveError(f"Invalid FPK/2.00 entry count: {count}")

    index_size = count * _ENTRY_SIZE
    if _HEADER_SIZE + index_size > file_size:
        raise CorruptArchiveError(
            f"FPK/2.00 index table extends beyond archive boundary "
            f"(index_end={_HEADER_SIZE + index_size}, file_size={file_size})"
        )

    return count


def _unpack_zlc2(data: bytes) -> bytes:
    """Decompress a single ZLC2-compressed stream inherited from FpkOpener."""
    if len(data) < 8 or data[:4] != _ZLC2_MAGIC:
        raise CorruptArchiveError("Invalid ZLC2 stream header")

    (output_length,) = struct.unpack_from("<I", data, 4)
    if output_length > _ZLC2_MAX_OUTPUT_SIZE:
        raise CorruptArchiveError(
            f"ZLC2 declared output size {output_length} exceeds safety limit "
            f"({_ZLC2_MAX_OUTPUT_SIZE})"
        )

    output = bytearray(output_length)
    src = 8
    src_len = len(data)
    dst = 0

    while src < src_len and dst < output_length:
        ctl = data[src]
        src += 1
        mask = 0x80
        while mask != 0 and src < src_len and dst < output_length:
            if ctl & mask:
                if src_len - src < 2:
                    return bytes(output)
                lo = data[src]
                hi = data[src + 1]
                src += 2

                offset = lo | ((hi & 0xF0) << 4)
                count = (hi & 0x0F) + 3
                if offset == 0:
                    offset = 4096

                if offset > dst:
                    raise CorruptArchiveError(
                        f"ZLC2 back-reference underflow (dst={dst}, offset={offset})"
                    )

                if dst + count > output_length:
                    count = output_length - dst

                src_pos = dst - offset
                for _ in range(count):
                    output[dst] = output[src_pos]
                    dst += 1
                    src_pos += 1
            else:
                output[dst] = data[src]
                dst += 1
                src += 1
            mask >>= 1

    return bytes(output)


@register_format
class InterheartFpk2Format(NativeFormat):
    """Interheart resource archive (.fpk) identified by 'FPK 2.00' magic."""

    tag: ClassVar[str] = "FPK/2.00"
    description: ClassVar[str] = "Interheart resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("fpk",)
    aliases: ClassVar[tuple[str, ...]] = ()
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe stream for 'FPK 2.00' signature and valid count/index bounds."""
        if reader.length < _HEADER_SIZE:
            return False
        try:
            _read_header(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the FPK/2.00 header and fixed-size 32-byte index table."""
        file_size = reader.length
        count = _read_header(reader)

        reader.seek(_HEADER_SIZE)
        raw_index = reader.read_exact(count * _ENTRY_SIZE)
        entries: list[Entry] = []

        for idx in range(count):
            rec_off = idx * _ENTRY_SIZE
            record = raw_index[rec_off : rec_off + _ENTRY_SIZE]
            name = _decode_name(record[_NAME_OFFSET : _NAME_OFFSET + _NAME_SIZE])
            if name.startswith("/"):
                continue

            offset, size = struct.unpack_from("<II", record, 0)
            if offset > file_size or size > file_size - offset:
                raise CorruptArchiveError(
                    f"FPK/2.00 entry '{name}' in '{path.name}' exceeds archive bounds "
                    f"(offset={offset}, size={size}, file_size={file_size})"
                )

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
        """Read a single entry payload, decompressing nested ZLC2 layers if present."""
        if entry.offset < 0 or entry.size < 0:
            raise CorruptArchiveError(
                f"Invalid negative offset/size for FPK/2.00 entry '{entry.name}': "
                f"{entry.offset}/{entry.size}"
            )
        if reader.length >= 0 and (
            entry.offset > reader.length or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"FPK/2.00 entry '{entry.name}' extends beyond archive bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )
        if entry.size == 0:
            return b""

        reader.seek(entry.offset)
        data = reader.read_exact(entry.size)

        layers = 0
        while len(data) > 8 and data[:4] == _ZLC2_MAGIC:
            layers += 1
            if layers > _ZLC2_MAX_LAYERS:
                raise CorruptArchiveError(
                    f"FPK/2.00 entry '{entry.name}' exceeded maximum ZLC2 nesting depth "
                    f"({_ZLC2_MAX_LAYERS})"
                )
            data = _unpack_zlc2(data)

        return data
