"""MAI (.arc) resource archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/MAI/ArcMAI.cs
- Specification: docs/formats/MAI.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

MAI_MAGIC = b"MAI\n"
HEADER_SIZE = 0x10
ENTRY_SIZE = 0x18
ENTRY_NAME_SIZE = 0x10
DIR_ENTRY_SIZE = 0x08
DIR_NAME_SIZE = 0x04
MAX_MAI_ENTRIES = 0xFFFFF  # 1,048,575 entries (matches upstream upper bound)
UINT32_MAX = 0xFFFFFFFF

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp", "am", "cm", "msk"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "flac", "opus", "m4a", "wma", "mid"})
_SCRIPT_EXTS = frozenset({"txt", "scr", "ks", "xml", "json", "csv", "ini", "lua"})
_IMAGE_MAGICS = frozenset({b"CM", b"AM", b"BM"})


def _detect_type(name: str, reader: BinaryReader, offset: int, size: int, is_mask_arc: bool) -> str:
    if is_mask_arc:
        return "image"
    if size >= 2 and offset >= 0 and offset <= reader.length - 2:
        pos = reader.tell()
        try:
            reader.seek(offset)
            sig = reader.read_exact(2)
            if sig in _IMAGE_MAGICS:
                return "image"
        except CorruptArchiveError:
            pass
        finally:
            reader.seek(pos)

    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


def _decode_fixed_name(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("cp932", errors="replace")


def _read_header(reader: BinaryReader) -> tuple[int, int, int, int]:
    """Read and validate the 16-byte MAI header.

    Returns ``(count, dir_level, dir_entries, index_end)``.
    """
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"MAI archive header truncated (size={file_size})")

    reader.seek(0)
    magic, declared_size, count, _reserved, dir_level, dir_entries = struct.unpack(
        "<4sIiBBH",
        reader.read_exact(HEADER_SIZE),
    )
    if magic != MAI_MAGIC:
        raise CorruptArchiveError(f"Invalid MAI magic: {magic!r}")
    if declared_size != file_size:
        raise CorruptArchiveError(
            f"MAI file size mismatch (header={declared_size}, actual={file_size})"
        )
    if count <= 0 or count > MAX_MAI_ENTRIES:
        raise CorruptArchiveError(f"Invalid MAI entry count: {count}")

    index_size = count * ENTRY_SIZE + dir_entries * DIR_ENTRY_SIZE
    index_end = HEADER_SIZE + index_size
    if index_end > file_size:
        raise CorruptArchiveError(
            f"MAI index table exceeds file length (index_end={index_end}, file_size={file_size})"
        )
    return count, dir_level, dir_entries, index_end


def _validate_entry_placement(
    offset: int,
    size: int,
    index_end: int,
    file_size: int,
    label: str,
) -> None:
    if offset < 0 or size < 0 or offset > file_size or size > file_size - offset:
        raise CorruptArchiveError(
            f"MAI {label} extends beyond file "
            f"(offset={offset}, size={size}, file_size={file_size})"
        )
    if size > 0 and offset < index_end:
        raise CorruptArchiveError(
            f"MAI {label} overlaps header/index table "
            f"(offset={offset}, size={size}, index_end={index_end})"
        )


def _encode_cp932_fixed(text: str, max_bytes: int, label: str) -> bytes:
    if not text or "\x00" in text:
        raise ValueError(f"Invalid MAI {label}: {text!r}")
    try:
        raw = text.encode("cp932")
    except UnicodeEncodeError as exc:
        raise ValueError(f"MAI {label} is not encodable as cp932: {text!r}") from exc
    if len(raw) > max_bytes:
        raise ValueError(
            f"MAI {label} exceeds {max_bytes} bytes when encoded as cp932: {text!r}"
        )
    return raw.ljust(max_bytes, b"\x00")


@register_format
class MaiFormat(NativeFormat):
    """MAI (.arc) resource archive decoder and creator."""

    tag: ClassVar[str] = "MAI"
    description: ClassVar[str] = "MAI resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("arc",)
    aliases: ClassVar[tuple[str, ...]] = ("MAI/ARC",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for MAI\\n magic, exact file size match, and valid index table."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            _count, _dir_level, _dir_entries, index_end = _read_header(reader)
            reader.seek(HEADER_SIZE)
            raw_entry = reader.read_exact(ENTRY_SIZE)
            name = _decode_fixed_name(raw_entry[:ENTRY_NAME_SIZE])
            if not name:
                return False
            offset, size = struct.unpack("<II", raw_entry[ENTRY_NAME_SIZE:])
            if offset > reader.length or size > reader.length - offset:
                return False
            if size > 0 and offset < index_end:
                return False
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the MAI directory and optional folder table and return entries."""
        file_size = reader.length
        count, dir_level, dir_entries, index_end = _read_header(reader)

        folders: list[tuple[str, int]] = []
        if dir_entries != 0 and dir_level == 2:
            dir_offset = HEADER_SIZE + count * ENTRY_SIZE
            reader.seek(dir_offset)
            for idx in range(dir_entries):
                raw_dir = reader.read_exact(DIR_ENTRY_SIZE)
                folder_name = _decode_fixed_name(raw_dir[:DIR_NAME_SIZE])
                (start_index,) = struct.unpack("<i", raw_dir[DIR_NAME_SIZE:])
                if start_index < 0 or start_index > count:
                    raise CorruptArchiveError(
                        f"MAI folder #{idx} start index out of bounds "
                        f"(start_index={start_index}, count={count})"
                    )
                folders.append((folder_name, start_index))

        is_mask_arc = path.name.lower() == "mask.arc"
        next_folder = folders[0][1] if folders else count
        folder_pos = 0
        current_folder = ""

        reader.seek(HEADER_SIZE)
        entries: list[Entry] = []
        for idx in range(count):
            while folder_pos < len(folders) and idx >= next_folder:
                current_folder = folders[folder_pos][0]
                folder_pos += 1
                next_folder = count if folder_pos == len(folders) else folders[folder_pos][1]

            raw_entry = reader.read_exact(ENTRY_SIZE)
            name = _decode_fixed_name(raw_entry[:ENTRY_NAME_SIZE])
            if not name:
                raise CorruptArchiveError(f"MAI entry #{idx} has an empty filename")
            offset, size = struct.unpack("<II", raw_entry[ENTRY_NAME_SIZE:])
            full_name = f"{current_folder}/{name}" if current_folder else name
            _validate_entry_placement(
                offset,
                size,
                index_end,
                file_size,
                f"entry '{full_name}' (#{idx})",
            )
            entry_type = _detect_type(full_name, reader, offset, size, is_mask_arc)
            entries.append(
                Entry(
                    name=full_name,
                    size=size,
                    offset=offset,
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
        """Read an uncompressed MAI entry payload with strict bounds checks."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")
        if entry.size == 0:
            return b""
        if (
            entry.offset < HEADER_SIZE
            or entry.offset > reader.length
            or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond MAI archive bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )
        reader.seek(entry.offset)
        return reader.read_exact(entry.size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new MAI (.arc) archive supporting flat and 1-level folder layouts."""
        count = len(files)
        if count <= 0 or count > MAX_MAI_ENTRIES:
            raise ValueError(f"MAI entry count must be between 1 and {MAX_MAI_ENTRIES}")

        grouped: dict[str, list[tuple[bytes, bytes]]] = {}
        for rel_path in files:
            clean = rel_path.replace("\\", "/").lstrip("/")
            if not clean or "\x00" in clean:
                raise ValueError(f"Invalid MAI entry name: {clean!r}")
            parts = clean.split("/")
            if len(parts) == 1:
                folder_name, file_name = "", parts[0]
            elif len(parts) == 2:
                folder_name, file_name = parts[0], parts[1]
            else:
                raise ValueError(f"MAI supports at most one folder level: {clean!r}")

            name_field = _encode_cp932_fixed(file_name, ENTRY_NAME_SIZE, "entry filename")
            if folder_name:
                _encode_cp932_fixed(folder_name, DIR_NAME_SIZE, "folder name")

            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if len(payload) > UINT32_MAX:
                raise ValueError(f"MAI entry '{clean}' exceeds uint32 size limit")
            grouped.setdefault(folder_name, []).append((name_field, payload))

        folder_names = [name for name in grouped if name]
        dir_level = 2 if folder_names else 0
        dir_entries = len(folder_names)
        if dir_entries > 0xFFFF:
            raise ValueError(f"MAI folder count exceeds uint16 limit: {dir_entries}")

        ordered_items: list[tuple[bytes, bytes]] = []
        folder_table: list[tuple[bytes, int]] = []
        if "" in grouped:
            ordered_items.extend(grouped[""])
        for folder_name in folder_names:
            folder_table.append(
                (_encode_cp932_fixed(folder_name, DIR_NAME_SIZE, "folder name"), len(ordered_items))
            )
            ordered_items.extend(grouped[folder_name])

        index_end = HEADER_SIZE + len(ordered_items) * ENTRY_SIZE + dir_entries * DIR_ENTRY_SIZE
        if index_end > UINT32_MAX:
            raise ValueError("MAI archive header/index exceeds uint32 offset limit")

        index_buf = bytearray()
        cursor = index_end
        for name_field, payload in ordered_items:
            size = len(payload)
            if cursor > UINT32_MAX or size > UINT32_MAX - cursor:
                raise ValueError("MAI archive exceeds uint32 offset limit")
            index_buf.extend(name_field)
            index_buf.extend(struct.pack("<II", cursor, size))
            cursor += size

        folder_buf = bytearray()
        for folder_field, start_index in folder_table:
            folder_buf.extend(folder_field)
            folder_buf.extend(struct.pack("<i", start_index))

        header = struct.pack("<4sIiBBH", MAI_MAGIC, cursor, len(ordered_items), 0, dir_level, dir_entries)
        output.seek(0)
        output.write(header)
        output.write(index_buf)
        output.write(folder_buf)
        for _name_field, payload in ordered_items:
            output.write(payload)
