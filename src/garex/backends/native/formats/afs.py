"""CRI Middleware / PS2 AFS (.afs) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Cri/ArcAFS.cs
- Specification: docs/formats/AFS.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

AFS_MAGIC = b"AFS\x00"
AFS_HEADER_SIZE = 8
AFS_INDEX_ENTRY_SIZE = 8
AFS_META_ENTRY_SIZE = 0x30
AFS_NAME_SIZE = 0x20
AFS_BLOCK_SIZE = 0x800
MAX_AFS_ENTRIES = 0xFFFFF
MAX_U32 = 0xFFFFFFFF


def _align_offset(offset: int, block_size: int = AFS_BLOCK_SIZE) -> int:
    """Round offset up to the next block_size boundary."""
    return (offset + block_size - 1) & ~(block_size - 1)


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("bmp", "png", "jpg", "jpeg", "tga", "tim", "tm2", "gim"):
        return "image"
    if ext in ("wav", "ogg", "mp3", "adx", "ahx", "at3", "sfd"):
        return "audio"
    if ext in ("txt", "scr", "xml", "json", "ini"):
        return "script"
    return "unknown"


def _decode_name(raw: bytes) -> str:
    null_pos = raw.find(b"\x00")
    if null_pos != -1:
        raw = raw[:null_pos]
    return raw.decode("cp932", errors="replace").replace("\\", "/")


@register_format
class AfsFormat(NativeFormat):
    """CRI Middleware / PS2 AFS resource archive decoder and creator."""

    tag: ClassVar[str] = "AFS"
    description: ClassVar[str] = "PS2 resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("afs",)
    aliases: ClassVar[tuple[str, ...]] = ("CRI/AFS",)
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for AFS\\0 magic, valid entry count, bounded index, and metadata table."""
        if reader.length < AFS_HEADER_SIZE:
            return False
        try:
            reader.seek(0)
            if reader.read_bytes(4) != AFS_MAGIC:
                return False
            count = reader.read_i32_le()
            if count <= 0 or count > MAX_AFS_ENTRIES:
                return False
            index_end = AFS_HEADER_SIZE + count * AFS_INDEX_ENTRY_SIZE
            if index_end > reader.length:
                return False

            # Check first entry placement
            first_offset, first_size = struct.unpack("<II", reader.read_exact(AFS_INDEX_ENTRY_SIZE))
            if first_offset + first_size > reader.length:
                return False

            # Check last entry placement
            if count > 1:
                reader.seek(AFS_HEADER_SIZE + (count - 1) * AFS_INDEX_ENTRY_SIZE)
                last_offset, last_size = struct.unpack("<II", reader.read_exact(AFS_INDEX_ENTRY_SIZE))
                if last_offset + last_size > reader.length:
                    return False
            else:
                last_offset, last_size = first_offset, first_size

            # Validate aligned filename metadata table bounds and non-empty first name
            meta_offset = _align_offset(last_offset + last_size)
            meta_end = meta_offset + count * AFS_META_ENTRY_SIZE
            if meta_end > reader.length:
                return False

            reader.seek(meta_offset)
            first_name_byte = reader.read_bytes(1)
            return first_name_byte != b"\x00"
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse AFS index and aligned filename metadata table."""
        if reader.length < AFS_HEADER_SIZE:
            raise CorruptArchiveError("AFS archive header truncated")

        reader.seek(0)
        if reader.read_bytes(4) != AFS_MAGIC:
            raise CorruptArchiveError("Invalid AFS archive signature")

        count = reader.read_i32_le()
        if count <= 0 or count > MAX_AFS_ENTRIES:
            raise CorruptArchiveError(f"Invalid AFS entry count: {count}")

        index_end = AFS_HEADER_SIZE + count * AFS_INDEX_ENTRY_SIZE
        if index_end > reader.length:
            raise CorruptArchiveError(
                f"AFS index table truncated (expected {index_end} bytes, got {reader.length})"
            )

        raw_index: list[tuple[int, int]] = []
        for i in range(count):
            offset, size = struct.unpack("<II", reader.read_exact(AFS_INDEX_ENTRY_SIZE))
            if offset + size > reader.length:
                raise CorruptArchiveError(
                    f"AFS entry {i} out of bounds (offset={offset}, size={size}, file_size={reader.length})"
                )
            raw_index.append((offset, size))

        last_offset, last_size = raw_index[-1]
        meta_offset = _align_offset(last_offset + last_size)
        meta_end = meta_offset + count * AFS_META_ENTRY_SIZE
        if meta_end > reader.length:
            raise CorruptArchiveError(
                f"AFS metadata table out of bounds (offset={meta_offset}, end={meta_end}, file_size={reader.length})"
            )

        entries: list[Entry] = []
        for i, (offset, size) in enumerate(raw_index):
            reader.seek(meta_offset + i * AFS_META_ENTRY_SIZE)
            raw_name = reader.read_exact(AFS_NAME_SIZE)
            name = _decode_name(raw_name)
            if not name:
                raise CorruptArchiveError(f"AFS entry {i} has an empty filename")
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
        """Extract raw bytes for a single AFS entry."""
        if entry.size == 0:
            return b""
        if entry.offset < 0 or entry.size < 0 or entry.offset + entry.size > reader.length:
            raise CorruptArchiveError(f"Entry '{entry.name}' extends beyond AFS archive bounds")
        reader.seek(entry.offset)
        return reader.read_exact(entry.size)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a 0x800-aligned AFS archive with filename metadata table."""
        count = len(files)
        if count <= 0:
            raise CorruptArchiveError("Cannot create an empty AFS archive")
        if count > MAX_AFS_ENTRIES:
            raise CorruptArchiveError(f"AFS entry count {count} exceeds maximum {MAX_AFS_ENTRIES}")

        prepared: list[tuple[bytes, bytes]] = []
        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name:
                raise CorruptArchiveError(f"Invalid empty AFS entry name for '{rel_path}'")
            encoded_name = clean_name.encode("cp932", errors="replace")
            if len(encoded_name) >= AFS_NAME_SIZE:
                raise CorruptArchiveError(
                    f"AFS entry name '{clean_name}' exceeds maximum {AFS_NAME_SIZE - 1} bytes"
                )
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            content = full_path.read_bytes()
            if len(content) > MAX_U32:
                raise CorruptArchiveError(f"AFS entry '{clean_name}' exceeds 4 GiB size limit")
            prepared.append((encoded_name, content))

        index_end = AFS_HEADER_SIZE + count * AFS_INDEX_ENTRY_SIZE
        # Reserve 8 extra bytes for the standard (meta_offset, meta_size) directory pointer.
        first_data_offset = _align_offset(index_end + 8)

        output.seek(0)
        output.write(b"\x00" * first_data_offset)

        index_records: list[tuple[int, int]] = []
        for _, content in prepared:
            offset = output.tell()
            if offset > MAX_U32 or offset + len(content) > MAX_U32:
                raise CorruptArchiveError("AFS archive exceeds 4 GiB offset limit")
            output.write(content)
            size = len(content)
            index_records.append((offset, size))
            padded_end = _align_offset(offset + size)
            if padded_end > offset + size:
                output.write(b"\x00" * (padded_end - (offset + size)))

        last_offset, last_size = index_records[-1]
        meta_offset = _align_offset(last_offset + last_size)
        meta_size = count * AFS_META_ENTRY_SIZE
        if meta_offset > MAX_U32 or meta_offset + meta_size > MAX_U32:
            raise CorruptArchiveError("AFS metadata table exceeds 4 GiB offset limit")

        current_pos = output.tell()
        if current_pos < meta_offset:
            output.write(b"\x00" * (meta_offset - current_pos))

        for (encoded_name, content), _ in zip(prepared, index_records):
            output.write(encoded_name.ljust(AFS_NAME_SIZE, b"\x00"))
            output.write(struct.pack("<6HI", 0, 0, 0, 0, 0, 0, len(content)))

        output.seek(0)
        output.write(struct.pack("<4si", AFS_MAGIC, count))
        for offset, size in index_records:
            output.write(struct.pack("<II", offset, size))
        output.write(struct.pack("<II", meta_offset, meta_size))
