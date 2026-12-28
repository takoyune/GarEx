"""CatSystem2 HG3 multi-image archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/CatSystem/ArcHG3.cs
- Specification: docs/formats/HG3.md
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

HG3_SIGNATURE = b"HG-3"  # 0x332D4748
HG3_HEADER_OFFSET = 0x0C
HG3_STDINFO_MARKER = b"stdinfo"
HG3_IMG_MARKER = b"img"
HG3_MIN_SECTION_CHECK = 0x14


@register_format
class Hg3Format(NativeFormat):
    """CatSystem2 HG3 multi-image archive decoder."""

    tag: ClassVar[str] = "HG3"
    description: ClassVar[str] = "CatSystem2 engine multi-image"
    extensions: ClassVar[tuple[str, ...]] = ("hg3",)
    aliases: ClassVar[tuple[str, ...]] = ()
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for CatSystem2 HG3 archive signature and initial stdinfo section."""
        if reader.length <= HG3_HEADER_OFFSET + HG3_MIN_SECTION_CHECK:
            return False
        try:
            reader.seek(0)
            if reader.read_bytes(4) != HG3_SIGNATURE:
                return False
            reader.seek(HG3_HEADER_OFFSET + 8)
            return reader.read_bytes(len(HG3_STDINFO_MARKER)) == HG3_STDINFO_MARKER
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all image entries in the CatSystem2 HG3 container."""
        if reader.length < 4:
            raise CorruptArchiveError("File too small to be a CatSystem2 HG3 archive")

        reader.seek(0)
        if reader.read_bytes(4) != HG3_SIGNATURE:
            raise CorruptArchiveError("Invalid CatSystem2 HG3 signature")

        base_name = path.stem if path is not None else "image"
        max_offset = reader.length
        entries: list[Entry] = []

        offset = HG3_HEADER_OFFSET
        index = 0
        while offset + HG3_MIN_SECTION_CHECK < max_offset:
            reader.seek(offset + 8)
            if reader.read_bytes(len(HG3_STDINFO_MARKER)) != HG3_STDINFO_MARKER:
                break

            reader.seek(offset)
            section_size = reader.read_u32()
            if section_size == 0:
                section_size = max_offset - offset

            if section_size < 8:
                raise CorruptArchiveError(
                    f"Invalid HG3 section size {section_size} at offset {offset}"
                )
            if offset + section_size > max_offset:
                raise CorruptArchiveError(
                    f"HG3 section at offset {offset} with size {section_size} exceeds file length {max_offset}"
                )

            reader.seek(offset + 0x10)
            stdinfo_size = reader.read_u32()
            img_pos = offset + 8 + stdinfo_size
            if 8 + stdinfo_size > section_size or img_pos + len(HG3_IMG_MARKER) > max_offset:
                raise CorruptArchiveError(
                    f"HG3 stdinfo_size {stdinfo_size} at offset {offset} is out of bounds"
                )

            reader.seek(img_pos)
            if reader.read_bytes(len(HG3_IMG_MARKER)) == HG3_IMG_MARKER:
                entries.append(
                    Entry(
                        name=f"{base_name}#{index:04d}",
                        size=section_size - 8,
                        packed_size=None,
                        offset=offset + 8,
                        type="image",
                    )
                )

            offset += section_size
            index += 1

        if not entries:
            raise CorruptArchiveError("No valid HG3 image entries found")

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read and return raw section bytes for an HG3 image entry."""
        if entry.offset < 0 or entry.size < 0:
            raise CorruptArchiveError(
                f"Invalid negative offset/size for HG3 entry '{entry.name}'"
            )
        if entry.offset + entry.size > reader.length:
            raise CorruptArchiveError(
                f"HG3 entry '{entry.name}' extends past EOF "
                f"(offset={entry.offset}, size={entry.size}, length={reader.length})"
            )
        reader.seek(entry.offset)
        return reader.read_bytes(entry.size)
