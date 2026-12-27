"""Bishop BSC (.bsc / .bsg) composite image archive codec (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Bishop/ArcBSC.cs
- Specification: docs/formats/BSC.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_BSC_PREFIX = b"BSS-"
_BSC_MAGIC = b"BSS-Composition\x00"
_HEADER_SIZE = 0x20
_COUNT_OFFSET = 0x11
_ENTRY_HEADER_SIZE = 0x40
_ENTRY_DATA_SIZE_OFFSET = 0x36
_MAX_ENTRY_COUNT = 0xFF
_MAX_UINT32 = 0xFFFFFFFF


def _scan_entries(reader: BinaryReader, archive_name: str) -> list[tuple[int, int]]:
    """Validate the BSC header and scan all sequential ``(offset, size)`` entry spans."""
    file_size = reader.length
    if file_size < _HEADER_SIZE:
        raise CorruptArchiveError(
            f"Bishop BSC archive '{archive_name}' header truncated (size={file_size})"
        )

    reader.seek(0)
    magic = reader.read_exact(len(_BSC_MAGIC))
    if not magic.startswith(_BSC_PREFIX) or magic != _BSC_MAGIC:
        raise CorruptArchiveError(
            f"Invalid Bishop BSC signature in '{archive_name}': {magic!r}"
        )

    reader.seek(_COUNT_OFFSET)
    count = reader.read_u8()
    if count == 0:
        raise CorruptArchiveError(f"Bishop BSC archive '{archive_name}' has zero entries")

    spans: list[tuple[int, int]] = []
    current_offset = _HEADER_SIZE
    for i in range(count):
        if current_offset + _ENTRY_HEADER_SIZE > file_size:
            raise CorruptArchiveError(
                f"Bishop BSC entry #{i:03d} header extends beyond file "
                f"(offset={current_offset}, file_size={file_size}) in '{archive_name}'"
            )

        reader.seek(current_offset + _ENTRY_DATA_SIZE_OFFSET)
        data_size = reader.read_u32_le()
        entry_size = _ENTRY_HEADER_SIZE + data_size
        if current_offset + entry_size > file_size:
            raise CorruptArchiveError(
                f"Bishop BSC entry #{i:03d} extends beyond file "
                f"(offset={current_offset}, size={entry_size}, file_size={file_size}) "
                f"in '{archive_name}'"
            )

        spans.append((current_offset, entry_size))
        current_offset += entry_size

    return spans


@register_format
class BishopBscFormat(NativeFormat):
    """Bishop composite image archive (.bsc / .bsg) codec."""

    tag: ClassVar[str] = "BSC"
    description: ClassVar[str] = "Bishop composite image archive"
    extensions: ClassVar[tuple[str, ...]] = ("bsc", "bsg")
    aliases: ClassVar[tuple[str, ...]] = ("BISHOP/BSC",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for 'BSS-Composition\\0' signature, non-zero count, and valid entry layout."""
        if reader.length < _HEADER_SIZE:
            return False
        try:
            reader.seek(0)
            magic = reader.read_exact(len(_BSC_MAGIC))
            if not magic.startswith(_BSC_PREFIX) or magic != _BSC_MAGIC:
                return False

            reader.seek(_COUNT_OFFSET)
            count = reader.read_u8()
            if count == 0:
                return False

            file_size = reader.length
            current_offset = _HEADER_SIZE
            for _ in range(count):
                if current_offset + _ENTRY_HEADER_SIZE > file_size:
                    return False
                reader.seek(current_offset + _ENTRY_DATA_SIZE_OFFSET)
                data_size = reader.read_u32_le()
                entry_size = _ENTRY_HEADER_SIZE + data_size
                if current_offset + entry_size > file_size:
                    return False
                current_offset += entry_size

            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse sequential BSG entries and return archive metadata and entry list."""
        spans = _scan_entries(reader, path.name)
        base_name = path.stem

        entries = [
            Entry(
                name=f"{base_name}#{i:03d}.bsg",
                size=size,
                packed_size=None,
                offset=offset,
                type="image",
            )
            for i, (offset, size) in enumerate(spans)
        ]

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read raw BSG entry bytes with strict bounds checks."""
        if entry.offset < 0 or entry.size < 0:
            raise CorruptArchiveError(
                f"Invalid negative offset/size for entry '{entry.name}': "
                f"{entry.offset}/{entry.size}"
            )
        if reader.length >= 0 and entry.offset + entry.size > reader.length:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' ({entry.offset}+{entry.size}) exceeds archive size "
                f"({reader.length})"
            )
        if entry.size == 0:
            return b""

        reader.seek(entry.offset)
        return reader.read_exact(entry.size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a Bishop BSC archive from input BSG entries or raw payloads."""
        count = len(files)
        if count <= 0 or count > _MAX_ENTRY_COUNT:
            raise ValueError(
                f"Bishop BSC archive entry count must be between 1 and {_MAX_ENTRY_COUNT}, got {count}"
            )

        blocks: list[bytes] = []
        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            content = full_path.read_bytes()

            if len(content) >= _ENTRY_HEADER_SIZE:
                embedded_size = struct.unpack_from("<I", content, _ENTRY_DATA_SIZE_OFFSET)[0]
                if _ENTRY_HEADER_SIZE + embedded_size == len(content):
                    blocks.append(content)
                    continue

            if len(content) > _MAX_UINT32:
                raise ValueError(f"Bishop BSC entry exceeds uint32 size limit: {rel_path}")

            entry_header = bytearray(_ENTRY_HEADER_SIZE)
            struct.pack_into("<I", entry_header, _ENTRY_DATA_SIZE_OFFSET, len(content))
            blocks.append(bytes(entry_header) + content)

        header = bytearray(_HEADER_SIZE)
        header[: len(_BSC_MAGIC)] = _BSC_MAGIC
        header[_COUNT_OFFSET] = count

        output.seek(0)
        output.write(header)
        for block in blocks:
            output.write(block)
