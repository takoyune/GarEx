"""Winters IFX resource archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Winters/ArcIFX.cs
- Specification: docs/formats/IFX.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

IFX_SIGNATURE = 0x00000065
IFX_INDEX_OFFSET = 0x20
IFX_INDEX_END = 0x10000
IFX_ENTRY_SIZE = 0x10
IFX_MAX_ENTRIES = (IFX_INDEX_END - IFX_INDEX_OFFSET) // IFX_ENTRY_SIZE
_MAX_U32 = 0xFFFFFFFF


def _has_ifx_extension(name: str) -> bool:
    return name.lower().endswith(".ifx")


def _parse_index(reader: BinaryReader, path: Path | None = None) -> list[tuple[int, int, int]]:
    """Validate header and index table, returning ``(slot_index, offset, size)`` tuples."""
    file_size = reader.length
    label = f" '{path.name}'" if path is not None else ""

    if file_size <= IFX_INDEX_END:
        raise CorruptArchiveError(
            f"IFX archive{label} is too small (size={file_size}, minimum>{IFX_INDEX_END})"
        )

    reader.seek(0)
    (signature,) = struct.unpack("<I", reader.read_exact(4))
    if signature != IFX_SIGNATURE:
        raise CorruptArchiveError(
            f"Invalid IFX signature 0x{signature:08X} in archive{label}"
        )

    reader.seek(IFX_INDEX_OFFSET)
    index_blob = reader.read_exact(IFX_INDEX_END - IFX_INDEX_OFFSET)

    records: list[tuple[int, int, int]] = []
    for slot_index in range(IFX_MAX_ENTRIES):
        pos = slot_index * IFX_ENTRY_SIZE
        entry_id, _reserved0, offset, size, _reserved1 = struct.unpack_from(
            "<HHIII", index_blob, pos
        )
        if entry_id == 0:
            continue
        if offset > file_size or size > file_size - offset:
            raise CorruptArchiveError(
                f"IFX entry #{slot_index:05d} extends beyond archive bounds "
                f"(offset=0x{offset:X}, size={size}, file_size={file_size}) in archive{label}"
            )
        if size > 0 and offset < IFX_INDEX_END:
            raise CorruptArchiveError(
                f"IFX entry #{slot_index:05d} offset 0x{offset:X} overlaps index region "
                f"(index_end=0x{IFX_INDEX_END:X}) in archive{label}"
            )
        records.append((slot_index, offset, size))

    if not records:
        raise CorruptArchiveError(f"IFX archive{label} contains no active entries")

    return records


@register_format
class IfxFormat(NativeFormat):
    """Winters resource archive (`IFX`, `.ifx`) decoder and creator."""

    tag: ClassVar[str] = "IFX"
    description: ClassVar[str] = "Winters resource archive"
    extensions: ClassVar[tuple[str, ...]] = (".ifx",)
    aliases: ClassVar[tuple[str, ...]] = ("WINTERS/IFX",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for `.ifx` extension, magic `0x00000065`, and valid index structure."""
        name = reader.name or reader.stream_name or ""
        if not _has_ifx_extension(name):
            return False
        if reader.length <= IFX_INDEX_END:
            return False
        try:
            _parse_index(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the fixed-size IFX index region (`0x20`..`0x10000`)."""
        records = _parse_index(reader, path=path)
        base_name = path.stem

        entries = [
            Entry(
                name=f"{base_name}#{slot_index:05d}",
                size=size,
                packed_size=None,
                offset=offset,
                type="unknown",
            )
            for slot_index, offset, size in records
        ]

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
                f"Negative size {entry.size} for IFX entry '{entry.name}'"
            )
        if entry.size == 0:
            return b""
        if (
            entry.offset < IFX_INDEX_END
            or entry.offset > reader.length
            or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"IFX entry '{entry.name}' extends beyond archive bounds "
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
        """Create a new Winters IFX archive from raw input files."""
        count = len(files)
        if count <= 0 or count > IFX_MAX_ENTRIES:
            raise ValueError(
                f"IFX entry count must be between 1 and {IFX_MAX_ENTRIES}, got {count}"
            )

        payloads: list[bytes] = []
        cur_offset = IFX_INDEX_END
        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir is not None else Path(rel_path)
            payload = full_path.read_bytes()
            size = len(payload)
            if cur_offset > _MAX_U32 or size > _MAX_U32 - cur_offset:
                raise ValueError(
                    f"IFX archive exceeds uint32 offset/size limit at '{rel_path}'"
                )
            payloads.append(payload)
            cur_offset += size

        header = bytearray(IFX_INDEX_END)
        struct.pack_into("<I", header, 0, IFX_SIGNATURE)

        write_offset = IFX_INDEX_END
        for slot_index, payload in enumerate(payloads):
            size = len(payload)
            entry_pos = IFX_INDEX_OFFSET + slot_index * IFX_ENTRY_SIZE
            entry_id = slot_index + 1
            struct.pack_into(
                "<HHIII", header, entry_pos, entry_id, 0, write_offset, size, 0
            )
            write_offset += size

        output.seek(0)
        output.write(header)
        for payload in payloads:
            output.write(payload)
