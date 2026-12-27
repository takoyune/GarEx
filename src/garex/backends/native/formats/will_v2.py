"""Will Co. game engine resource archive v2 (ARC/WillV2, .arc/.ar2) implementation.

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Will/ArcPulltop.cs
- Specification: docs/formats/ARC_WILLV2.md
"""

from __future__ import annotations

import os
import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE, BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_MAX_COUNT = 0x40000
_UINT32_MAX = 0xFFFFFFFF
_MIN_ENTRY_RECORD_SIZE = 12  # 4 size + 4 offset + >=2 char + 2 NUL
_PSP_FRAME_SIZE = 0x1000
_PSP_FRAME_MASK = _PSP_FRAME_SIZE - 1
_INVALID_FILENAME_CHARS = frozenset('<>:"/\\|?*')


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("ws2", "json", "scr"):
        return "script"
    if ext in ("png", "pna", "psb", "psp", "bmp", "jpg"):
        return "image"
    if ext in ("ogg", "wav"):
        return "audio"
    return "unknown"


def _is_script_file(name: str) -> bool:
    return name.lower().endswith((".ws2", ".json"))


def _rot_right_2(data: bytes) -> bytes:
    return bytes(((b >> 2) | ((b << 6) & 0xFF)) for b in data)


def _rot_left_2(data: bytes) -> bytes:
    return bytes((((b << 2) & 0xFF) | (b >> 6)) for b in data)


def _decompress_psp(data: bytes) -> bytes:
    """Decompress a Will Co. v2 .PSP LZSS stream with strict output bounds."""
    if len(data) < 4:
        raise CorruptArchiveError("WillV2 PSP entry too small for unpacked size header")

    (unpacked_size,) = struct.unpack_from("<i", data, 0)
    if unpacked_size < 0 or unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
        raise CorruptArchiveError(
            f"WillV2 PSP unpacked_size {unpacked_size} exceeds allowed limit "
            f"({DEFAULT_MAX_DECOMPRESS_SIZE} bytes)"
        )
    if unpacked_size == 0:
        return b""

    output = bytearray(unpacked_size)
    frame = bytearray(_PSP_FRAME_SIZE)
    frame_pos = 1
    dst = 0
    src = 4
    src_len = len(data)

    while dst < unpacked_size:
        if src >= src_len:
            raise CorruptArchiveError("WillV2 PSP stream truncated while reading control byte")
        ctl = data[src]
        src += 1

        bit = 1
        while dst < unpacked_size and bit != 0x100:
            if ctl & bit:
                if src >= src_len:
                    raise CorruptArchiveError("WillV2 PSP stream truncated while reading literal")
                b = data[src]
                src += 1
                output[dst] = b
                frame[frame_pos & _PSP_FRAME_MASK] = b
                dst += 1
                frame_pos += 1
            else:
                if src + 1 >= src_len:
                    raise CorruptArchiveError(
                        "WillV2 PSP stream truncated while reading backreference"
                    )
                hi = data[src]
                lo = data[src + 1]
                src += 2
                offset = (hi << 4) | (lo >> 4)
                count = 2 + (lo & 0x0F)
                for _ in range(count):
                    if dst >= unpacked_size:
                        break
                    v = frame[offset & _PSP_FRAME_MASK]
                    output[dst] = v
                    frame[frame_pos & _PSP_FRAME_MASK] = v
                    dst += 1
                    offset += 1
                    frame_pos += 1
            bit <<= 1

    return bytes(output)


def _parse_index(reader: BinaryReader) -> list[Entry]:
    """Validate header and parse all UTF-16LE directory records from an ARC/WillV2 file."""
    file_size = reader.length
    if file_size < 8 + _MIN_ENTRY_RECORD_SIZE + 1:
        raise CorruptArchiveError(f"WillV2 archive too small: {file_size} bytes")

    reader.seek(0)
    count = reader.read_i32_le()
    if count <= 0 or count > _MAX_COUNT:
        raise CorruptArchiveError(f"Invalid WillV2 entry count: {count}")

    index_size = reader.read_u32_le()
    base_offset = 8 + index_size
    if (
        index_size < count * _MIN_ENTRY_RECORD_SIZE
        or base_offset > _UINT32_MAX
        or index_size > base_offset
        or base_offset >= file_size
    ):
        raise CorruptArchiveError(
            f"Invalid WillV2 index bounds: count={count}, index_size={index_size}, "
            f"base_offset={base_offset}, file_size={file_size}"
        )

    index_data = reader.read_exact(index_size)
    pos = 0
    entries: list[Entry] = []

    for idx in range(count):
        if pos + 8 > index_size:
            raise CorruptArchiveError(
                f"WillV2 index truncated at entry {idx} header (pos={pos}, index_size={index_size})"
            )
        size, rel_offset = struct.unpack_from("<II", index_data, pos)
        pos += 8

        name_start = pos
        found_null = False
        while pos + 2 <= index_size:
            code_unit = struct.unpack_from("<H", index_data, pos)[0]
            pos += 2
            if code_unit == 0:
                found_null = True
                break
            if code_unit < 0x20:
                raise CorruptArchiveError(
                    f"WillV2 entry {idx} filename contains control character U+{code_unit:04X}"
                )

        if not found_null:
            raise CorruptArchiveError(f"WillV2 entry {idx} filename missing UTF-16LE terminator")

        raw_name = index_data[name_start : pos - 2]
        if not raw_name:
            raise CorruptArchiveError(f"WillV2 entry {idx} has empty filename")

        try:
            name = raw_name.decode("utf-16-le")
        except UnicodeDecodeError as exc:
            raise CorruptArchiveError(
                f"WillV2 entry {idx} filename is not valid UTF-16LE: {exc}"
            ) from exc

        if any(ch in _INVALID_FILENAME_CHARS for ch in name):
            raise CorruptArchiveError(
                f"WillV2 entry {idx} filename contains invalid path character: {name!r}"
            )

        offset = base_offset + rel_offset
        if offset < base_offset or offset + size > file_size:
            raise CorruptArchiveError(
                f"WillV2 entry '{name}' out of bounds (offset={offset}, size={size}, "
                f"base_offset={base_offset}, file_size={file_size})"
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

    if pos != index_size:
        raise CorruptArchiveError(
            f"WillV2 index length mismatch: consumed {pos} bytes, expected {index_size}"
        )

    return entries


@register_format
class WillV2ArcFormat(NativeFormat):
    """Will Co. game engine resource archive v2 (AdvHD / Pulltop)."""

    tag: ClassVar[str] = "ARC/WillV2"
    description: ClassVar[str] = "Will Co. game engine resource archive v2"
    extensions: ClassVar[tuple[str, ...]] = ("arc", "ar2")
    aliases: ClassVar[tuple[str, ...]] = ("WILLV2", "ADVHD", "RIO")
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Check if stream strictly matches ARC/WillV2 structure and index bounds."""
        if reader.length < 8 + _MIN_ENTRY_RECORD_SIZE + 1:
            return False

        try:
            entries = _parse_index(reader)
            return len(entries) > 0
        except CorruptArchiveError:
            return False
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all entries in the ARC/WillV2 archive."""
        entries = _parse_index(reader)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract an entry, applying ROR(2) for scripts or LZSS decompression for .PSP."""
        if entry.offset < 0 or entry.size < 0 or entry.offset + entry.size > reader.length:
            raise CorruptArchiveError(
                f"WillV2 entry '{entry.name}' read out of bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )
        if entry.size == 0:
            return b""

        reader.seek(entry.offset)
        data = reader.read_exact(entry.size)

        stream_name = Path(reader.stream_name).name if reader.stream_name else ""
        if _is_script_file(entry.name) and "Model" not in stream_name:
            return _rot_right_2(data)

        if entry.name.lower().endswith(".psp"):
            return _decompress_psp(data)

        return data

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new ARC/WillV2 archive matching upstream Arc2Opener.Create."""
        records: list[tuple[bytes, bytes]] = []
        index_size = 0

        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            name = os.path.basename(rel_path)
            if not name:
                raise ValueError(f"Empty filename in archive creation list: {rel_path!r}")
            utf16_name = name.encode("utf-16-le")
            raw_data = full_path.read_bytes()
            payload = _rot_left_2(raw_data) if _is_script_file(name) else raw_data
            records.append((utf16_name, payload))
            index_size += 8 + len(utf16_name) + 2

        if 8 + index_size > _UINT32_MAX:
            raise ValueError(f"WillV2 index size exceeds uint32 limit: {index_size}")

        # Write header and directory index, tracking relative payload offsets from base_offset.
        output.seek(8 + index_size)
        current_offset = 0
        index_entries: list[tuple[int, int, bytes]] = []

        for utf16_name, payload in records:
            size = len(payload)
            if size > _UINT32_MAX or current_offset + size > _UINT32_MAX:
                raise ValueError(f"WillV2 archive exceeds 4 GiB uint32 limit (offset={current_offset}, size={size})")
            output.write(payload)
            index_entries.append((size, current_offset, utf16_name))
            current_offset += size

        output.seek(0)
        output.write(struct.pack("<II", len(index_entries), index_size))
        for size, rel_offset, utf16_name in index_entries:
            output.write(struct.pack("<II", size, rel_offset))
            output.write(utf16_name)
            output.write(b"\x00\x00")
