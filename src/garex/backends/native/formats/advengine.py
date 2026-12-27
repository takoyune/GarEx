"""Abel ADVEngine resource archive (ARC/ADVENGINE) format implementation (Pure Python).

Reference:
- Upstream C# implementation: https://github.com/morkt/GARbro/blob/master/ArcFormats/Abel/ArcARC.cs
- Specification: docs/formats/ARC_ADVENGINE.md
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader, DEFAULT_MAX_DECOMPRESS_SIZE
from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_ARC_MAGIC = b"arc\x00"
_ACD_MAGIC = b"ACD\x00"
_CMP_MAGIC = b"CMP\x00"
_HEADER_SIZE = 0x18
_INDEX_ENTRY_SIZE = 0x26
_NAME_FIELD_SIZE = 30
_MAX_ENTRY_COUNT = 0x40000
_CMP_SUBHEADER_SIZE = 0x11


def _detect_type(name: str) -> str:
    lower = name.lower()
    if lower.endswith(".acd"):
        return "script"
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("bmp", "png", "jpg", "jpeg", "tga", "cbf"):
        return "image"
    if ext in ("wav", "ogg", "mp3", "mid", "jcp"):
        return "audio"
    return "unknown"


def _decode_c_string(buf: bytes) -> str:
    nul = buf.find(b"\x00")
    raw = buf if nul == -1 else buf[:nul]
    return raw.decode("cp932", errors="replace")


def _parse_header(reader: BinaryReader, label: str) -> tuple[int, int, int, int]:
    """Read and strictly validate the 24-byte ADVEngine archive header.

    Returns:
        Tuple of (count, base_offset, packed_size, index_size).
    """
    if reader.length < _HEADER_SIZE:
        raise CorruptArchiveError(
            f"ADVEngine archive '{label}' is truncated ({reader.length} bytes)"
        )

    reader.seek(0)
    magic = reader.read_exact(4)
    if magic != _ARC_MAGIC:
        raise CorruptArchiveError(f"Invalid ADVEngine signature in '{label}': {magic!r}")

    _reserved = reader.read_u32()
    count = reader.read_i32()
    if count <= 0 or count >= _MAX_ENTRY_COUNT:
        raise CorruptArchiveError(f"Invalid entry count in ADVEngine archive '{label}': {count}")

    base_offset = reader.read_u32()
    if base_offset <= _HEADER_SIZE or base_offset >= reader.length:
        raise CorruptArchiveError(
            f"Invalid base_offset {base_offset} in ADVEngine archive '{label}' (size {reader.length})"
        )

    packed_size = reader.read_u32()
    index_size = reader.read_i32()
    if packed_size == 0 or _HEADER_SIZE + packed_size > reader.length:
        raise CorruptArchiveError(
            f"Invalid packed index size {packed_size} in ADVEngine archive '{label}' (size {reader.length})"
        )
    if index_size <= 0 or index_size > DEFAULT_MAX_DECOMPRESS_SIZE:
        raise CorruptArchiveError(
            f"Invalid unpacked index size {index_size} in ADVEngine archive '{label}'"
        )
    if index_size // _INDEX_ENTRY_SIZE != count:
        raise CorruptArchiveError(
            f"ADVEngine index size {index_size} does not match entry count {count} in '{label}'"
        )

    return count, base_offset, packed_size, index_size


def _open_acd_entry(data: bytes) -> bytes:
    """Decrypt an ACD\\0 entry by inverting bytes from offset 8 onward (0xFF - b)."""
    out = bytearray(data)
    for i in range(8, len(out)):
        out[i] = 0xFF - out[i]
    return bytes(out)


def _open_cmp_entry(data: bytes) -> bytes:
    """Decode a CMP\\0 entry, decompressing its LZSS payload when flag byte is 0."""
    entry_size = len(data)
    offset = int.from_bytes(data[8:12], "little", signed=False)
    if offset >= entry_size:
        return data

    if data[offset] == 0 and offset + _CMP_SUBHEADER_SIZE <= entry_size:
        packed_size = int.from_bytes(data[offset + 5 : offset + 9], "little", signed=False)
        if packed_size == entry_size - (offset + _CMP_SUBHEADER_SIZE):
            compressed = data[offset + _CMP_SUBHEADER_SIZE : offset + _CMP_SUBHEADER_SIZE + packed_size]
            return decompress_lzss(compressed, None, max_size=DEFAULT_MAX_DECOMPRESS_SIZE)

    return data[offset:]


@register_format
class AdvEngineArcFormat(NativeFormat):
    """Abel ADVEngine resource archive identified by 'arc\\0' magic."""

    tag: ClassVar[str] = "ARC/ADVENGINE"
    description: ClassVar[str] = "ADVEngine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("",)
    aliases: ClassVar[tuple[str, ...]] = ("ADVENGINE", "ABEL/ARC")
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe stream for 'arc\\0' magic and valid header/index bounds."""
        if reader.length <= _HEADER_SIZE:
            return False
        try:
            _parse_header(reader, reader.name or "<stream>")
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the ADVEngine header and LZSS-compressed directory index."""
        count, base_offset, packed_size, index_size = _parse_header(reader, path.name)

        reader.seek(_HEADER_SIZE)
        packed_index = reader.read_exact(packed_size)
        index_data = decompress_lzss(
            packed_index,
            index_size,
            max_size=DEFAULT_MAX_DECOMPRESS_SIZE,
        )

        required_size = count * _INDEX_ENTRY_SIZE
        if len(index_data) < required_size:
            raise CorruptArchiveError(
                f"Decompressed ADVEngine index truncated in '{path.name}': "
                f"got {len(index_data)} bytes, expected at least {required_size}"
            )

        entries: list[Entry] = []
        pos = 0
        for _ in range(count):
            name_raw = index_data[pos : pos + _NAME_FIELD_SIZE]
            pos += _NAME_FIELD_SIZE
            rel_offset = int.from_bytes(index_data[pos : pos + 4], "little", signed=False)
            pos += 4
            size = int.from_bytes(index_data[pos : pos + 4], "little", signed=False)
            pos += 4

            name = _decode_c_string(name_raw)
            if not name:
                raise CorruptArchiveError(
                    f"Empty filename in ADVEngine archive index '{path.name}'"
                )

            abs_offset = base_offset + rel_offset
            if abs_offset < 0 or size < 0 or abs_offset + size > reader.length:
                raise CorruptArchiveError(
                    f"Entry '{name}' ({abs_offset}+{size}) extends beyond ADVEngine "
                    f"archive size ({reader.length}) in '{path.name}'"
                )

            entries.append(
                Entry(
                    name=name,
                    size=size,
                    packed_size=None,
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
        """Read and decode a single entry (.acd decrypt, .cmp LZSS, or raw)."""
        if entry.offset < 0 or entry.size < 0:
            raise CorruptArchiveError(
                f"Invalid negative offset/size for entry '{entry.name}': {entry.offset}/{entry.size}"
            )
        if reader.length >= 0 and entry.offset + entry.size > reader.length:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' ({entry.offset}+{entry.size}) exceeds archive size ({reader.length})"
            )
        if entry.size == 0:
            return b""

        reader.seek(entry.offset)
        data = reader.read_exact(entry.size)
        lower_name = entry.name.lower()

        if len(data) > 12 and lower_name.endswith(".cmp") and data[:4] == _CMP_MAGIC:
            return _open_cmp_entry(data)
        if len(data) > 8 and lower_name.endswith(".acd") and data[:4] == _ACD_MAGIC:
            return _open_acd_entry(data)
        return data
