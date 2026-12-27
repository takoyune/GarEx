"""Artemis engine MJA (.mja) animation archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Artemis/ArcMJA.cs
- Specification: docs/formats/MJA.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

MJA_MAGIC = b"MJA0"
HEADER_SIZE = 8
CHUNK_SIZE_LEN = 4
MAX_MJA_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)

_HEADER_STRUCT = struct.Struct("<4si")
_CHUNK_SIZE_STRUCT = struct.Struct("<I")


def _detect_signature(header: bytes) -> tuple[str, str]:
    """Detect common image/audio container signatures from the first bytes of a chunk."""
    if header.startswith(b"\x89PNG"):
        return ".png", "image"
    if header.startswith(b"\xff\xd8\xff"):
        return ".jpg", "image"
    if header.startswith(b"GIF8"):
        return ".gif", "image"
    if header.startswith(b"BM"):
        return ".bmp", "image"
    if header.startswith(b"OggS"):
        return ".ogg", "audio"
    if len(header) >= 12 and header[:4] == b"RIFF":
        if header[8:12] == b"WEBP":
            return ".webp", "image"
        if header[8:12] == b"WAVE":
            return ".wav", "audio"
    return "", "unknown"


def _parse_chunks(reader: BinaryReader) -> list[tuple[int, int, str, str]]:
    """Read and strictly validate the MJA0 header and sequential frame chunks.

    Returns a list of ``(offset, size, ext, entry_type)`` tuples.
    Raises ``CorruptArchiveError`` on invalid magic, count, or chunk framing.
    """
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"MJA header truncated (size={file_size})")

    reader.seek(0)
    magic, count = _HEADER_STRUCT.unpack(reader.read_exact(HEADER_SIZE))
    if magic != MJA_MAGIC:
        raise CorruptArchiveError(f"Invalid MJA signature: {magic!r}")
    if count <= 0 or count >= MAX_MJA_ENTRIES:
        raise CorruptArchiveError(f"Invalid MJA entry count: {count}")

    offset = HEADER_SIZE
    chunks: list[tuple[int, int, str, str]] = []
    while offset < file_size:
        if offset + CHUNK_SIZE_LEN > file_size:
            raise CorruptArchiveError(
                f"MJA chunk size header truncated at offset {offset} (file_size={file_size})"
            )
        reader.seek(offset)
        (size,) = _CHUNK_SIZE_STRUCT.unpack(reader.read_exact(CHUNK_SIZE_LEN))
        data_offset = offset + CHUNK_SIZE_LEN

        if data_offset + size > file_size:
            raise CorruptArchiveError(
                f"MJA chunk #{len(chunks):04d} extends beyond archive bounds "
                f"(offset={data_offset}, size={size}, file_size={file_size})"
            )

        if size >= 4:
            sig_bytes = reader.read_exact(min(size, 12))
            ext, entry_type = _detect_signature(sig_bytes)
        else:
            ext, entry_type = "", "unknown"

        chunks.append((data_offset, size, ext, entry_type))
        offset = data_offset + size

    if not chunks:
        raise CorruptArchiveError("MJA archive contains no frame chunks")

    return chunks


@register_format
class MjaFormat(NativeFormat):
    """Artemis engine animation archive (MJA/MJA0) decoder and creator."""

    tag: ClassVar[str] = "MJA"
    description: ClassVar[str] = "Artemis engine animation"
    extensions: ClassVar[tuple[str, ...]] = ("mja",)
    aliases: ClassVar[tuple[str, ...]] = ("ARTEMIS/MJA", "MJA0")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for 'MJA0' magic, sane header count, and valid sequential chunk framing."""
        if reader.length < HEADER_SIZE + CHUNK_SIZE_LEN:
            return False
        try:
            _parse_chunks(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse MJA0 chunks and return archive metadata and entries."""
        chunks = _parse_chunks(reader)
        base_name = path.stem

        entries = [
            Entry(
                name=f"{base_name}#{index:04d}{ext}",
                size=size,
                packed_size=None,
                offset=offset,
                type=entry_type,
            )
            for index, (offset, size, ext, entry_type) in enumerate(chunks)
        ]

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract a raw uncompressed chunk payload with strict bounds checks."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")
        if entry.size == 0:
            return b""
        if entry.offset < 0 or entry.offset + entry.size > reader.length:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond MJA archive bounds "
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
        """Create a new MJA0 animation archive from a sequence of input files."""
        count = len(files)
        if count <= 0 or count >= MAX_MJA_ENTRIES:
            raise ValueError(f"MJA entry count must be in 1..{MAX_MJA_ENTRIES - 1}, got {count}")

        payloads: list[bytes] = []
        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir is not None else Path(rel_path)
            data = full_path.read_bytes()
            if len(data) > 0xFFFFFFFF:
                raise ValueError(f"Entry '{rel_path}' exceeds uint32 size limit")
            payloads.append(data)

        output.seek(0)
        output.write(_HEADER_STRUCT.pack(MJA_MAGIC, count))
        for data in payloads:
            output.write(_CHUNK_SIZE_STRUCT.pack(len(data)))
            output.write(data)
