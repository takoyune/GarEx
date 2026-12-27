"""Winters IFP resource archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Winters/ArcIFP.cs
- Specification: docs/formats/IFP.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

IFP_MAGIC = b"IAGS_IFP_01     "
IFP_VERSION = 1
IFP_HEADER_SIZE = 0x20
IFP_ENTRY_SIZE = 0x10
IFP_MAX_SANE_COUNT = 0x40000
IFP_TYPE_BMP = 0x0B
IFP_TYPE_PNG = 0x0C
IFP_TYPE_JPEG = 0x0D
IFP_TYPE_SCRIPT = 0x15
IFP_TYPE_OTHER = 0x01
_MAX_U32 = 0xFFFFFFFF


def _entry_suffix_and_type(type_id: int) -> tuple[str, str]:
    """Map an IFP entry type ID to ``(filename_suffix, entry_type)``."""
    if type_id == IFP_TYPE_BMP:
        return (".bmp", "image")
    if type_id == IFP_TYPE_PNG:
        return (".png", "image")
    if type_id == IFP_TYPE_JPEG:
        return (".jpg", "image")
    if type_id == IFP_TYPE_SCRIPT:
        return ("", "script")
    return ("", "unknown")


def _entry_type_for_path(rel_path: str) -> int:
    """Infer an IFP entry type ID from a source filename extension."""
    suffix = Path(rel_path).suffix.lower()
    if suffix == ".bmp":
        return IFP_TYPE_BMP
    if suffix == ".png":
        return IFP_TYPE_PNG
    if suffix in (".jpg", ".jpeg"):
        return IFP_TYPE_JPEG
    return IFP_TYPE_OTHER


def _parse_index(
    reader: BinaryReader, path: Path | None = None
) -> tuple[int, list[tuple[int, int, int, int, int, int]]]:
    """Validate header and index table.

    Returns ``(index_end, records)`` where each record is
    ``(slot_index, entry_type, offset, size, mask_type, mask_size)``.
    """
    file_size = reader.length
    label = f" '{path.name}'" if path is not None else ""

    if file_size < IFP_HEADER_SIZE:
        raise CorruptArchiveError(
            f"IFP archive{label} is too small (size={file_size}, minimum={IFP_HEADER_SIZE})"
        )

    reader.seek(0)
    header = reader.read_exact(IFP_HEADER_SIZE)
    if header[:16] != IFP_MAGIC:
        raise CorruptArchiveError(f"Invalid IFP magic in archive{label}")

    version, _reserved0, table_field, _reserved1 = struct.unpack_from("<iIII", header, 0x10)
    if version != IFP_VERSION:
        raise CorruptArchiveError(
            f"Unsupported IFP version {version} in archive{label} (expected {IFP_VERSION})"
        )

    count = table_field // IFP_ENTRY_SIZE - 1
    if count <= 0 or count >= IFP_MAX_SANE_COUNT:
        raise CorruptArchiveError(
            f"Invalid IFP entry count {count} (table_field={table_field}) in archive{label}"
        )

    index_size = count * IFP_ENTRY_SIZE
    index_end = IFP_HEADER_SIZE + index_size
    if index_end > file_size:
        raise CorruptArchiveError(
            f"IFP index table truncated (index_end=0x{index_end:X}, file_size={file_size}) "
            f"in archive{label}"
        )

    index_blob = reader.read_exact(index_size)
    records: list[tuple[int, int, int, int, int, int]] = []
    for slot_index in range(count):
        pos = slot_index * IFP_ENTRY_SIZE
        entry_type, mask_type, offset, size, mask_size = struct.unpack_from(
            "<HHIII", index_blob, pos
        )
        if entry_type == 0:
            continue
        if offset > file_size or size > file_size - offset:
            raise CorruptArchiveError(
                f"IFP entry #{slot_index:05d} extends beyond archive bounds "
                f"(offset=0x{offset:X}, size={size}, file_size={file_size}) in archive{label}"
            )
        if size > 0 and offset < index_end:
            raise CorruptArchiveError(
                f"IFP entry #{slot_index:05d} offset 0x{offset:X} overlaps index region "
                f"(index_end=0x{index_end:X}) in archive{label}"
            )
        if mask_type == IFP_TYPE_BMP and mask_size != 0:
            mask_offset = offset + size
            if mask_offset > file_size or mask_size > file_size - mask_offset:
                raise CorruptArchiveError(
                    f"IFP mask entry #{slot_index:05d}M extends beyond archive bounds "
                    f"(offset=0x{mask_offset:X}, size={mask_size}, file_size={file_size}) "
                    f"in archive{label}"
                )
            if mask_offset < index_end:
                raise CorruptArchiveError(
                    f"IFP mask entry #{slot_index:05d}M offset 0x{mask_offset:X} overlaps "
                    f"index region (index_end=0x{index_end:X}) in archive{label}"
                )
        records.append((slot_index, entry_type, offset, size, mask_type, mask_size))

    if not records:
        raise CorruptArchiveError(f"IFP archive{label} contains no active entries")

    return index_end, records


@register_format
class IfpFormat(NativeFormat):
    """Winters resource archive (`IFP`, `.ifp`) decoder and creator."""

    tag: ClassVar[str] = "IFP"
    description: ClassVar[str] = "Winters resource archive"
    extensions: ClassVar[tuple[str, ...]] = (".ifp",)
    aliases: ClassVar[tuple[str, ...]] = ("WINTERS/IFP",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for `IAGS_IFP_01     ` magic, version 1, sane count, and valid index."""
        if reader.length < IFP_HEADER_SIZE:
            return False
        try:
            _parse_index(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the IFP header and index table, including paired BMP masks."""
        _index_end, records = _parse_index(reader, path=path)
        base_name = path.stem

        entries: list[Entry] = []
        for slot_index, entry_type, offset, size, mask_type, mask_size in records:
            suffix, resolved_type = _entry_suffix_and_type(entry_type)
            entries.append(
                Entry(
                    name=f"{base_name}#{slot_index:05d}{suffix}",
                    size=size,
                    packed_size=None,
                    offset=offset,
                    type=resolved_type,
                )
            )
            if mask_type == IFP_TYPE_BMP and mask_size != 0:
                entries.append(
                    Entry(
                        name=f"{base_name}#{slot_index:05d}M.bmp",
                        size=mask_size,
                        packed_size=None,
                        offset=offset + size,
                        type="image",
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
        """Read raw entry bytes with strict bounds checks."""
        if entry.size < 0:
            raise CorruptArchiveError(
                f"Negative size {entry.size} for IFP entry '{entry.name}'"
            )
        if entry.offset < 0:
            raise CorruptArchiveError(
                f"Negative offset {entry.offset} for IFP entry '{entry.name}'"
            )
        if entry.size == 0:
            return b""
        if (
            entry.offset < IFP_HEADER_SIZE
            or entry.offset > reader.length
            or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"IFP entry '{entry.name}' extends beyond archive bounds "
                f"(offset=0x{entry.offset:X}, size={entry.size}, file_size={reader.length})"
            )
        reader.seek(entry.offset)
        return reader.read_exact(entry.size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new Winters IFP archive from raw input files."""
        count = len(files)
        if count <= 0 or count >= IFP_MAX_SANE_COUNT:
            raise ValueError(
                f"IFP entry count must be between 1 and {IFP_MAX_SANE_COUNT - 1}, got {count}"
            )

        index_size = count * IFP_ENTRY_SIZE
        index_end = IFP_HEADER_SIZE + index_size
        table_field = (count + 1) * IFP_ENTRY_SIZE

        payloads: list[tuple[int, bytes]] = []
        cur_offset = index_end
        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir is not None else Path(rel_path)
            payload = full_path.read_bytes()
            size = len(payload)
            if cur_offset > _MAX_U32 or size > _MAX_U32 - cur_offset:
                raise ValueError(
                    f"IFP archive exceeds uint32 offset/size limit at '{rel_path}'"
                )
            payloads.append((_entry_type_for_path(rel_path), payload))
            cur_offset += size

        header = bytearray(IFP_HEADER_SIZE)
        header[:16] = IFP_MAGIC
        struct.pack_into("<IIII", header, 0x10, IFP_VERSION, 0, table_field, 0)

        index = bytearray(index_size)
        write_offset = index_end
        for slot_index, (entry_type, payload) in enumerate(payloads):
            size = len(payload)
            struct.pack_into(
                "<HHIII",
                index,
                slot_index * IFP_ENTRY_SIZE,
                entry_type,
                0,
                write_offset,
                size,
                0,
            )
            write_offset += size

        output.seek(0)
        output.write(header)
        output.write(index)
        for _entry_type, payload in payloads:
            output.write(payload)
