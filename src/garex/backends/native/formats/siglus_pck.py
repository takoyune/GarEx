"""SiglusEngine Scene.pck archive format implementation (Pure Python).

Reads unencrypted SiglusEngine ``Scene.pck`` packages and enforces an honest
encryption boundary when ``extra_key_use != 0``.

Specification: docs/formats/SIGLUS_PCK.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import ClassVar, NamedTuple

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError, EncryptedArchiveError
from garex.models import ArchiveInfo, Entry

MIN_HEADER_SIZE = 0x5C  # 92 bytes
MAX_HEADER_SIZE = 0x1000
MAX_SCENE_COUNT = 0x40000  # 262,144
RECORD_SIZE = 8  # (int32 offset, int32 length)


class _SiglusHeader(NamedTuple):
    header_size: int
    scene_name_index_offset: int
    scene_name_index_cnt: int
    scene_name_offset: int
    scene_name_cnt: int
    scene_info_offset: int
    scene_info_cnt: int
    scene_data_offset: int
    scene_data_cnt: int
    extra_key_use: int
    source_header_length: int


def _parse_header(reader: BinaryReader) -> _SiglusHeader:
    """Read the 92-byte SiglusEngine Scene.pck header from offset 0."""
    reader.seek(0)
    raw = reader.read_exact(MIN_HEADER_SIZE)
    (header_size,) = struct.unpack_from("<i", raw, 0x00)
    scene_name_index_offset, scene_name_index_cnt = struct.unpack_from("<ii", raw, 0x34)
    scene_name_offset, scene_name_cnt = struct.unpack_from("<ii", raw, 0x3C)
    scene_info_offset, scene_info_cnt = struct.unpack_from("<ii", raw, 0x44)
    scene_data_offset, scene_data_cnt = struct.unpack_from("<ii", raw, 0x4C)
    extra_key_use, source_header_length = struct.unpack_from("<ii", raw, 0x54)
    return _SiglusHeader(
        header_size=header_size,
        scene_name_index_offset=scene_name_index_offset,
        scene_name_index_cnt=scene_name_index_cnt,
        scene_name_offset=scene_name_offset,
        scene_name_cnt=scene_name_cnt,
        scene_info_offset=scene_info_offset,
        scene_info_cnt=scene_info_cnt,
        scene_data_offset=scene_data_offset,
        scene_data_cnt=scene_data_cnt,
        extra_key_use=extra_key_use,
        source_header_length=source_header_length,
    )


def _validate_header_bounds(hdr: _SiglusHeader, file_length: int, path_name: str) -> int:
    """Validate header size, scene counts, and table ordering/bounds."""
    if not (MIN_HEADER_SIZE <= hdr.header_size <= MAX_HEADER_SIZE):
        raise CorruptArchiveError(
            f"Invalid SiglusEngine header_size 0x{hdr.header_size:X} in '{path_name}'"
        )
    if hdr.header_size > file_length:
        raise CorruptArchiveError(
            f"SiglusEngine header_size {hdr.header_size} exceeds file length {file_length} in '{path_name}'"
        )

    cnt = hdr.scene_name_index_cnt
    if cnt != hdr.scene_info_cnt or cnt != hdr.scene_data_cnt:
        raise CorruptArchiveError(
            f"Inconsistent scene counts in SiglusEngine '{path_name}': "
            f"name_index={hdr.scene_name_index_cnt}, info={hdr.scene_info_cnt}, data={hdr.scene_data_cnt}"
        )
    if not (0 < cnt <= MAX_SCENE_COUNT):
        raise CorruptArchiveError(
            f"Invalid SiglusEngine scene count {cnt} in '{path_name}'"
        )

    if hdr.scene_name_cnt < 0:
        raise CorruptArchiveError(
            f"Negative scene_name_cnt {hdr.scene_name_cnt} in SiglusEngine '{path_name}'"
        )

    name_index_bytes = cnt * RECORD_SIZE
    name_table_bytes = hdr.scene_name_cnt * 2
    info_table_bytes = cnt * RECORD_SIZE

    if hdr.scene_name_index_offset < hdr.header_size:
        raise CorruptArchiveError(
            f"scene_name_index_offset precedes header end in SiglusEngine '{path_name}'"
        )
    if hdr.scene_name_index_offset + name_index_bytes > file_length:
        raise CorruptArchiveError(
            f"scene_name_index table exceeds file length in SiglusEngine '{path_name}'"
        )
    if hdr.scene_name_offset < hdr.header_size or hdr.scene_name_offset + name_table_bytes > file_length:
        raise CorruptArchiveError(
            f"scene_name table exceeds file length in SiglusEngine '{path_name}'"
        )
    if hdr.scene_info_offset < hdr.header_size or hdr.scene_info_offset + info_table_bytes > file_length:
        raise CorruptArchiveError(
            f"scene_info table exceeds file length in SiglusEngine '{path_name}'"
        )
    if hdr.scene_data_offset < hdr.header_size or hdr.scene_data_offset > file_length:
        raise CorruptArchiveError(
            f"scene_data_offset out of bounds in SiglusEngine '{path_name}'"
        )

    # Strict ordering to prevent false matches with unrelated binary formats
    if not (
        hdr.scene_name_index_offset + name_index_bytes <= hdr.scene_name_offset
        and hdr.scene_name_offset + name_table_bytes <= hdr.scene_info_offset
        and hdr.scene_info_offset + info_table_bytes <= hdr.scene_data_offset
    ):
        raise CorruptArchiveError(
            f"Overlapping or misordered scene tables in SiglusEngine '{path_name}'"
        )

    return cnt


@register_format
class SiglusPckFormat(NativeFormat):
    """SiglusEngine Scene.pck archive decoder."""

    tag: ClassVar[str] = "SIGLUS/PCK"
    description: ClassVar[str] = "SiglusEngine scene script package"
    extensions: ClassVar[tuple[str, ...]] = ("pck",)
    aliases: ClassVar[tuple[str, ...]] = ("SIGLUS", "SCENE/PCK")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for standard SiglusEngine Scene.pck header and table layout."""
        stream_name = reader.stream_name
        if stream_name is not None and Path(stream_name).suffix.lower() != ".pck":
            return False
        if reader.length < MIN_HEADER_SIZE:
            return False
        try:
            hdr = _parse_header(reader)
            if hdr.header_size != MIN_HEADER_SIZE:
                return False
            _validate_header_bounds(hdr, reader.length, reader.name)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse scene directory from an unencrypted SiglusEngine Scene.pck archive."""
        if reader.length < MIN_HEADER_SIZE:
            raise CorruptArchiveError(
                f"SiglusEngine Scene.pck header truncated in '{path.name}'"
            )

        hdr = _parse_header(reader)
        cnt = _validate_header_bounds(hdr, reader.length, path.name)

        if hdr.extra_key_use != 0:
            raise EncryptedArchiveError(
                f"SiglusEngine Scene.pck '{path.name}' uses extra_key_use={hdr.extra_key_use}: "
                "a per-game SiglusEngine encryption key (extracted from the game .exe) is required."
            )

        reader.seek(hdr.scene_name_index_offset)
        name_index_raw = reader.read_exact(cnt * RECORD_SIZE)

        reader.seek(hdr.scene_name_offset)
        name_table_raw = reader.read_exact(hdr.scene_name_cnt * 2)

        reader.seek(hdr.scene_info_offset)
        scene_info_raw = reader.read_exact(cnt * RECORD_SIZE)

        entries: list[Entry] = []
        for idx in range(cnt):
            name_char_off, name_char_len = struct.unpack_from("<ii", name_index_raw, idx * RECORD_SIZE)
            if (
                name_char_off < 0
                or name_char_len < 0
                or name_char_off + name_char_len > hdr.scene_name_cnt
            ):
                raise CorruptArchiveError(
                    f"Scene name index #{idx} out of bounds in SiglusEngine '{path.name}'"
                )

            byte_start = name_char_off * 2
            byte_end = byte_start + name_char_len * 2
            try:
                scene_name = name_table_raw[byte_start:byte_end].decode("utf-16-le")
            except UnicodeDecodeError as exc:
                raise CorruptArchiveError(
                    f"Invalid UTF-16LE scene name #{idx} in SiglusEngine '{path.name}': {exc}"
                ) from exc

            if not scene_name.lower().endswith(".ss"):
                entry_name = f"{scene_name}.ss"
            else:
                entry_name = scene_name

            rel_off, data_len = struct.unpack_from("<ii", scene_info_raw, idx * RECORD_SIZE)
            if rel_off < 0 or data_len < 0:
                raise CorruptArchiveError(
                    f"Negative scene data offset/length for entry #{idx} in SiglusEngine '{path.name}'"
                )
            abs_off = hdr.scene_data_offset + rel_off
            if abs_off > reader.length or abs_off + data_len > reader.length:
                raise CorruptArchiveError(
                    f"Scene '{entry_name}' extends beyond file length in SiglusEngine '{path.name}'"
                )

            entries.append(
                Entry(
                    name=entry_name,
                    size=data_len,
                    packed_size=None,
                    offset=abs_off,
                    type="script",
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
        """Read raw payload bytes for a single scene entry."""
        if entry.size == 0:
            return b""
        if entry.offset < 0 or entry.size < 0 or entry.offset + entry.size > reader.length:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond SiglusEngine Scene.pck bounds"
            )
        reader.seek(entry.offset)
        return reader.read_exact(entry.size)
