"""Will Co. ARC (.arc) archive format implementation (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Will/ArcWILL.cs
- Specification: docs/formats/WILL_ARC.md
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry


@dataclass
class _ExtRecord:
    ext: str
    count: int
    dir_offset: int


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("wsc", "scr"):
        return "script"
    if ext in ("wip", "pna", "bmp", "png", "jpg"):
        return "image"
    if ext in ("ogg", "wav"):
        return "audio"
    return "unknown"


@register_format
class WillArcFormat(NativeFormat):
    """Will Co. game engine resource archive format handler."""

    tag: ClassVar[str] = "ARC/Will"
    description: ClassVar[str] = "Will Co. game engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("arc",)
    aliases: ClassVar[tuple[str, ...]] = ("ARC/Will", "WILL", "WILL_ARC")
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Check if file matches Will Co. ARC format structure."""
        file_size = reader.length
        if file_size < 16:
            return False

        try:
            reader.seek(0)
            ext_count = reader.read_u32()
            if ext_count <= 0 or ext_count > 0xFF:
                return False

            ext_records: list[_ExtRecord] = []
            dir_pos = 4
            for _ in range(ext_count):
                ext_bytes = reader.read_exact(4)
                count = reader.read_u32()
                dir_offset = reader.read_u32()

                if count <= 0 or count > 0xFFFF or dir_offset <= dir_pos or dir_offset >= file_size:
                    return False

                ext_str = ext_bytes.split(b"\x00")[0].decode("ascii", errors="ignore").lower()
                ext_records.append(_ExtRecord(ext=ext_str, count=count, dir_offset=dir_offset))
                dir_pos += 12

            entries = self._try_read_dir(reader, ext_records, 9, file_size)
            if entries is None:
                entries = self._try_read_dir(reader, ext_records, 13, file_size)

            return entries is not None and len(entries) > 0
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all entries in the Will Co. ARC archive."""
        file_size = reader.length
        reader.seek(0)
        ext_count = reader.read_u32()
        if ext_count <= 0 or ext_count > 0xFF:
            raise CorruptArchiveError("Invalid Will Co. ARC extension count")

        ext_records: list[_ExtRecord] = []
        dir_pos = 4
        for _ in range(ext_count):
            ext_bytes = reader.read_exact(4)
            count = reader.read_u32()
            dir_offset = reader.read_u32()

            ext_str = ext_bytes.split(b"\x00")[0].decode("ascii", errors="ignore").lower()
            ext_records.append(_ExtRecord(ext=ext_str, count=count, dir_offset=dir_offset))
            dir_pos += 12

        entries = self._try_read_dir(reader, ext_records, 9, file_size)
        if entries is None:
            entries = self._try_read_dir(reader, ext_records, 13, file_size)

        if entries is None:
            raise CorruptArchiveError("Failed to parse Will Co. ARC directory records")

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def _try_read_dir(
        self,
        reader: BinaryReader,
        ext_records: list[_ExtRecord],
        name_size: int,
        file_size: int,
    ) -> list[Entry] | None:
        """Attempt to read directory entries using the specified name field size (9 or 13 bytes)."""
        entries: list[Entry] = []
        entry_record_size = name_size + 8

        for ext_rec in ext_records:
            cur_offset = ext_rec.dir_offset
            for _ in range(ext_rec.count):
                if cur_offset + entry_record_size > file_size:
                    return None

                reader.seek(cur_offset)
                raw_name = reader.read_exact(name_size)
                null_idx = raw_name.find(b"\x00")
                if null_idx == 0:
                    return None
                if null_idx != -1:
                    raw_name = raw_name[:null_idx]

                try:
                    name_base = raw_name.decode("cp932").lower()
                except UnicodeDecodeError:
                    return None

                if ext_rec.ext:
                    name = f"{name_base}.{ext_rec.ext}"
                else:
                    name = name_base

                size = reader.read_u32()
                offset = reader.read_u32()

                if offset < 0 or offset + size > file_size:
                    return None

                entry_type = _detect_type(name)
                entries.append(
                    Entry(
                        name=name,
                        size=size,
                        packed_size=None,
                        offset=offset,
                        type=entry_type,
                    )
                )
                cur_offset += entry_record_size

        return entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract and decrypt file data from the Will Co. ARC archive."""
        if entry.size == 0:
            return b""
        reader.seek(entry.offset)
        data = reader.read_exact(entry.size)

        # Decode script files with ROR2
        lower_name = entry.name.lower()
        if lower_name.endswith((".wsc", ".scr")):
            # (b >> 2) | ((b << 6) & 0xFF)
            return bytes(((b >> 2) | ((b << 6) & 0xFF)) for b in data)

        return data

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new Will Co. ARC archive."""
        groups: dict[str, list[tuple[str, bytes]]] = {}
        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            content = full_path.read_bytes()
            clean_name = os.path.basename(rel_path)
            p = Path(clean_name)
            ext = p.suffix.lstrip(".").lower()
            if len(ext.encode("cp932")) > 3:
                raise ValueError(f"Extension too long for Will Co. ARC: {ext}")
            groups.setdefault(ext, []).append((p.stem, content))

        # Check maximum filename length across all entries
        max_stem_len = 0
        for ext, file_items in groups.items():
            for stem, _ in file_items:
                stem_len = len(stem.encode("cp932"))
                if stem_len > max_stem_len:
                    max_stem_len = stem_len

        if max_stem_len > 12:
            raise ValueError(f"Filename stem exceeds 12 bytes limit for Will Co. ARC: {max_stem_len}")
        name_size = 13 if max_stem_len > 8 else 9
        entry_record_size = name_size + 8

        total_files = sum(len(items) for items in groups.values())
        dir_offset = 4 + len(groups) * 12
        data_offset = dir_offset + total_files * entry_record_size

        current_data_offset = data_offset
        table_metadata = []
        cur_ext_dir_offset = dir_offset
        for ext, file_items in sorted(groups.items()):
            ext_record = _ExtRecord(ext=ext, count=len(file_items), dir_offset=cur_ext_dir_offset)
            file_entries = []
            for stem, raw_data in file_items:
                # Encode script files with ROL2
                if ext in ("wsc", "scr"):
                    payload = bytes(((b << 2) & 0xFF | (b >> 6)) for b in raw_data)
                else:
                    payload = raw_data

                file_size = len(payload)
                file_entries.append((stem, file_size, current_data_offset, payload))
                current_data_offset += file_size

            table_metadata.append((ext_record, file_entries))
            cur_ext_dir_offset += len(file_items) * entry_record_size

        # 1. Header: ext_count
        output.write(struct.pack("<I", len(groups)))

        # 2. Extension records
        for ext_rec, _ in table_metadata:
            ext_bytes = ext_rec.ext.encode("ascii")[:3].ljust(4, b"\x00")
            output.write(ext_bytes)
            output.write(struct.pack("<II", ext_rec.count, ext_rec.dir_offset))

        # 3. Directory records
        for _, file_entries in table_metadata:
            for stem, file_size, f_offset, _ in file_entries:
                raw_stem = stem.encode("cp932")
                padded_name = raw_stem[: name_size - 1].ljust(name_size, b"\x00")
                output.write(padded_name)
                output.write(struct.pack("<II", file_size, f_offset))

        # 4. Payloads
        for _, file_entries in table_metadata:
            for _, _, _, payload in file_entries:
                output.write(payload)
