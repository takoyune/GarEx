"""BlackRainbow CCF (.pak) audio archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/BlackRainbow/ArcCCF.cs
- Specification: docs/formats/CCF.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

CCF_MAGIC = b'CCf"'
HEADER_SIZE = 8
ENTRY_RECORD_SIZE = 4
MAX_CCF_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)
MAX_UINT32 = 0xFFFFFFFF


def _read_index(reader: BinaryReader) -> list[tuple[int, int]]:
    """Read and strictly validate the CCF header and offset table.

    Returns a list of ``(abs_offset, size)`` tuples for all entries.
    Raises ``CorruptArchiveError`` on invalid magic, count, or offset bounds.
    """
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"CCF archive header truncated (size={file_size})")

    reader.seek(0)
    magic = reader.read_exact(4)
    if magic != CCF_MAGIC:
        raise CorruptArchiveError(f"Invalid CCF magic: {magic!r}")

    count = reader.read_i32_le()
    if count <= 0 or count >= MAX_CCF_ENTRIES:
        raise CorruptArchiveError(f"Invalid CCF entry count: {count}")

    index_size = count * ENTRY_RECORD_SIZE
    base_offset = HEADER_SIZE + index_size
    if base_offset > file_size:
        raise CorruptArchiveError(
            f"CCF index table extends beyond file (base_offset={base_offset}, file_size={file_size})"
        )

    raw_index = reader.read_exact(index_size)
    abs_offsets: list[int] = []
    prev_offset = -1
    for i, (rel_offset,) in enumerate(struct.iter_unpack("<I", raw_index)):
        abs_offset = base_offset + rel_offset
        if abs_offset >= file_size:
            raise CorruptArchiveError(
                f"CCF entry #{i:04d} offset {abs_offset} exceeds file size {file_size}"
            )
        if i > 0 and abs_offset < prev_offset:
            raise CorruptArchiveError(
                f"CCF entry #{i:04d} offset {abs_offset} precedes previous offset {prev_offset}"
            )
        abs_offsets.append(abs_offset)
        prev_offset = abs_offset

    records: list[tuple[int, int]] = []
    for i, start in enumerate(abs_offsets):
        end = abs_offsets[i + 1] if i + 1 < count else file_size
        size = end - start
        records.append((start, size))

    return records


@register_format
class BlackRainbowCcfFormat(NativeFormat):
    """BlackRainbow CCF audio archive decoder and creator."""

    tag: ClassVar[str] = "CCF"
    description: ClassVar[str] = "BlackRainbow audio archive"
    extensions: ClassVar[tuple[str, ...]] = ("pak",)
    aliases: ClassVar[tuple[str, ...]] = ("BLACKRAINBOW/CCF",)
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for CCf\" magic, sane count, and structurally valid offset table bounds."""
        file_size = reader.length
        if file_size < HEADER_SIZE + ENTRY_RECORD_SIZE:
            return False
        try:
            reader.seek(0)
            if reader.read_exact(4) != CCF_MAGIC:
                return False
            count = reader.read_i32_le()
            if count <= 0 or count >= MAX_CCF_ENTRIES:
                return False
            base_offset = HEADER_SIZE + count * ENTRY_RECORD_SIZE
            if base_offset >= file_size:
                return False
            first_rel = reader.read_u32_le()
            first_abs = base_offset + first_rel
            if first_abs >= file_size:
                return False
            if count > 1:
                reader.seek(base_offset - ENTRY_RECORD_SIZE)
                last_rel = reader.read_u32_le()
                last_abs = base_offset + last_rel
                if last_abs >= file_size or last_abs < first_abs:
                    return False
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the CCF offset table and return archive metadata and entries."""
        records = _read_index(reader)
        base_name = path.stem

        entries = [
            Entry(
                name=f"{base_name}#{i:04d}",
                size=size,
                packed_size=None,
                offset=offset,
                type="audio",
            )
            for i, (offset, size) in enumerate(records)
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
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")
        if entry.size == 0:
            return b""
        if entry.offset < 0 or entry.offset > reader.length or entry.size > reader.length - entry.offset:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond archive bounds "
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
        """Create a BlackRainbow CCF archive from the given file list."""
        count = len(files)
        if count <= 0 or count >= MAX_CCF_ENTRIES:
            raise ValueError(f"CCF archive entry count must be in 1..{MAX_CCF_ENTRIES - 1}, got {count}")

        base_offset = HEADER_SIZE + count * ENTRY_RECORD_SIZE
        if base_offset > MAX_UINT32:
            raise ValueError("CCF index table exceeds 32-bit offset limit")

        rel_offsets: list[int] = []
        payloads: list[bytes] = []
        rel_offset = 0

        for idx, rel_path in enumerate(files):
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            content = full_path.read_bytes()
            size = len(content)

            if idx == count - 1 and size == 0:
                raise ValueError("CCF last entry must be non-empty so its offset stays strictly before EOF")
            if rel_offset > MAX_UINT32 or size > MAX_UINT32 - rel_offset:
                raise ValueError(f"CCF archive exceeds 32-bit offset limit at entry #{idx:04d}")
            if base_offset + rel_offset > MAX_UINT32:
                raise ValueError(f"CCF entry #{idx:04d} exceeds 32-bit absolute offset limit")

            rel_offsets.append(rel_offset)
            payloads.append(content)
            rel_offset += size

        output.write(struct.pack("<4si", CCF_MAGIC, count))
        for offset in rel_offsets:
            output.write(struct.pack("<I", offset))
        for content in payloads:
            if content:
                output.write(content)
