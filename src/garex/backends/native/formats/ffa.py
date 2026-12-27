"""FFA System (Black Package DAT/LST, JDAT, ARC) archive format implementation (Pure Python).

Reference:
- Upstream C# implementation (Black Package): https://github.com/morkt/GARbro/blob/master/ArcFormats/Ffa/ArcBlackPackage.cs
- Upstream C# implementation (FFA System Archive): https://github.com/morkt/GARbro/blob/master/ArcFormats/Ffa/ArcFFA.cs
- Upstream C# LZSS implementation: https://github.com/morkt/GARbro/blob/master/ArcFormats/LzssStream.cs
- Specification: docs/formats/FFA_DAT.md
"""

from __future__ import annotations

import os
import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ("bmp", "png", "jpg", "pt1", "ps1"):
        return "image"
    if ext in ("wav", "ogg", "mp3", "wa1"):
        return "audio"
    if ext in ("txt", "scr", "so4", "so5", "so2"):
        return "script"
    return "unknown"


def decompress_ffa_lzss(
    data: bytes,
    uncompressed_size: int,
    frame_size: int = 4096,
    frame_init_pos: int = 0xFEE,
    frame_fill: int = 0,
) -> bytes:
    """Decompress Okumura 1989 LZSS compressed stream used by FFA System .so4/.so5 files."""
    frame = bytearray([frame_fill] * frame_size)
    frame_pos = frame_init_pos
    frame_mask = frame_size - 1

    out = bytearray()
    in_pos = 0
    in_len = len(data)

    while in_pos < in_len and len(out) < uncompressed_size:
        ctl = data[in_pos]
        in_pos += 1

        bit = 1
        while bit < 256 and in_pos < in_len and len(out) < uncompressed_size:
            if ctl & bit:
                b = data[in_pos]
                in_pos += 1
                frame[frame_pos] = b
                frame_pos = (frame_pos + 1) & frame_mask
                out.append(b)
            else:
                if in_pos + 1 >= in_len:
                    break
                lo = data[in_pos]
                hi = data[in_pos + 1]
                in_pos += 2
                offset = ((hi & 0xF0) << 4) | lo
                count = 3 + (hi & 0x0F)
                for _ in range(count):
                    if len(out) >= uncompressed_size:
                        break
                    v = frame[offset]
                    offset = (offset + 1) & frame_mask
                    frame[frame_pos] = v
                    frame_pos = (frame_pos + 1) & frame_mask
                    out.append(v)
            bit <<= 1

    return bytes(out)


def _find_companion_lst(path: Path | None, reader: BinaryReader) -> Path | None:
    """Find companion .lst file for FFA/DAT archive."""
    candidates = []
    if path:
        candidates.extend([path.with_suffix(".lst"), path.with_suffix(".LST")])
    stream_name = reader.stream_name
    if stream_name:
        p = Path(stream_name)
        candidates.extend([p.with_suffix(".lst"), p.with_suffix(".LST")])

    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


@register_format
class FfaDatFormat(NativeFormat):
    """FFA System Black Package DAT resource archive with companion .lst index."""

    tag: ClassVar[str] = "FFA/DAT"
    description: ClassVar[str] = "FFA System resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("dat",)
    aliases: ClassVar[tuple[str, ...]] = ("FFA/DAT", "FFA", "BLACKPACKAGE")
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe if a companion .lst file exists matching this .dat."""
        lst_path = _find_companion_lst(None, reader)
        if not lst_path:
            return False

        try:
            lst_size = lst_path.stat().st_size
            if lst_size == 0 or lst_size % 22 != 0:
                return False

            count = lst_size // 22
            if count <= 0 or count > 0xFFFF:
                return False

            with open(lst_path, "rb") as lf:
                rec = lf.read(22)
                _, offset, size = struct.unpack("<14sII", rec)
                if offset + size > reader.length:
                    return False

            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all entries from the companion .lst file."""
        lst_path = _find_companion_lst(path, reader)
        if not lst_path:
            raise CorruptArchiveError(f"Missing companion index file (.lst) for FFA archive '{path.name}'")

        lst_size = lst_path.stat().st_size
        if lst_size % 22 != 0:
            raise CorruptArchiveError(f"Corrupt FFA .lst index file size: {lst_size}")

        count = lst_size // 22
        if count <= 0 or count > 0xFFFF:
            raise CorruptArchiveError(f"Invalid entry count in FFA .lst index: {count}")

        entries: list[Entry] = []
        with open(lst_path, "rb") as lf:
            for _ in range(count):
                rec = lf.read(22)
                if len(rec) < 22:
                    raise CorruptArchiveError("Unexpected end of .lst index file")

                name_raw, offset, size = struct.unpack("<14sII", rec)
                null_pos = name_raw.find(b"\x00")
                if null_pos != -1:
                    name_raw = name_raw[:null_pos]

                name = name_raw.decode("cp932", errors="replace")
                if offset + size > reader.length:
                    raise CorruptArchiveError(f"Entry '{name}' extends beyond .dat archive boundaries")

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
        """Extract a single entry, decompressing LZSS if .so4/.so5 packed stream."""
        if entry.size == 0:
            return b""

        reader.seek(entry.offset)
        raw = reader.read_exact(entry.size)

        # Check for LZSS compression in .so4 / .so5 scripts
        if entry.size > 8 and entry.name.lower().endswith((".so4", ".so5")):
            packed, unpacked = struct.unpack("<ii", raw[:8])
            if packed + 8 == entry.size and packed > 0 and unpacked > 0:
                return decompress_ffa_lzss(raw[8 : 8 + packed], unpacked)

        return raw

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new FFA/DAT archive and write the companion .lst file."""
        entries_meta: list[tuple[bytes, int, int, bytes]] = []
        curr_offset = 0

        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            content = full_path.read_bytes()
            sz = len(content)

            clean_name = os.path.basename(rel_path)
            name_bytes = clean_name.encode("cp932", errors="replace")[:13].ljust(14, b"\x00")

            entries_meta.append((name_bytes, curr_offset, sz, content))
            curr_offset += sz

        # 1. Write concatenated .dat payload
        for _, _, _, content in entries_meta:
            output.write(content)

        # 2. Write companion .lst file
        out_name = getattr(output, "name", None)
        if out_name:
            lst_path = Path(out_name).with_suffix(".lst")
            with open(lst_path, "wb") as lst_f:
                for name_bytes, offset, sz, _ in entries_meta:
                    lst_f.write(name_bytes)
                    lst_f.write(struct.pack("<II", offset, sz))


@register_format
class FfaJDatFormat(NativeFormat):
    """FFA System Black Package v2 (JDAT) self-contained resource archive."""

    tag: ClassVar[str] = "FFA/JDAT"
    description: ClassVar[str] = "FFA System resource archive v2"
    extensions: ClassVar[tuple[str, ...]] = ("dat",)
    aliases: ClassVar[tuple[str, ...]] = ("FFA/JDAT", "JDAT")
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe if file has valid JDAT index table pointer and record structure."""
        if reader.length < 56:
            return False

        try:
            reader.seek(0)
            index_offset = reader.read_u32()
            if index_offset == 0 or index_offset >= reader.length:
                return False

            index_size = reader.length - index_offset
            if index_size % 52 != 0:
                return False

            count = index_size // 52
            if count <= 0 or count > 0xFFFFF:
                return False

            reader.seek(index_offset)
            rec = reader.read_exact(52)
            rel_offset, size = struct.unpack("<II", rec[32:40])
            if 4 + rel_offset + size > index_offset:
                return False

            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all entries from the tail index table in JDAT."""
        reader.seek(0)
        index_offset = reader.read_u32()
        if index_offset >= reader.length:
            raise CorruptArchiveError(f"Invalid JDAT index offset: {index_offset}")

        index_size = reader.length - index_offset
        if index_size % 52 != 0:
            raise CorruptArchiveError(f"Corrupt JDAT index size: {index_size}")

        count = index_size // 52
        if count <= 0 or count > 0xFFFFF:
            raise CorruptArchiveError(f"Invalid JDAT entry count: {count}")

        reader.seek(index_offset)
        entries: list[Entry] = []

        for _ in range(count):
            rec = reader.read_exact(52)
            name_raw = rec[:32]
            null_pos = name_raw.find(b"\x00")
            if null_pos != -1:
                name_raw = name_raw[:null_pos]

            name = name_raw.decode("cp932", errors="replace")
            rel_offset, size = struct.unpack("<II", rec[32:40])
            abs_offset = 4 + rel_offset

            if abs_offset + size > index_offset:
                raise CorruptArchiveError(f"Entry '{name}' extends beyond JDAT data section")

            entries.append(
                Entry(
                    name=name,
                    size=size,
                    packed_size=None,
                    offset=abs_offset,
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
        """Extract a single entry from JDAT, decompressing LZSS if .so4/.so5."""
        if entry.size == 0:
            return b""

        reader.seek(entry.offset)
        raw = reader.read_exact(entry.size)

        if entry.size > 8 and entry.name.lower().endswith((".so4", ".so5")):
            packed, unpacked = struct.unpack("<ii", raw[:8])
            if packed + 8 == entry.size and packed > 0 and unpacked > 0:
                return decompress_ffa_lzss(raw[8 : 8 + packed], unpacked)

        return raw

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new self-contained FFA/JDAT archive."""
        entries_meta: list[tuple[bytes, int, int, bytes]] = []
        curr_rel = 0

        for rel_path in files:
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            content = full_path.read_bytes()
            sz = len(content)

            clean_name = os.path.basename(rel_path)
            name_bytes = clean_name.encode("cp932", errors="replace")[:31].ljust(32, b"\x00")

            entries_meta.append((name_bytes, curr_rel, sz, content))
            curr_rel += sz

        # 1. Header (4 bytes): index_offset
        index_offset = 4 + curr_rel
        output.write(struct.pack("<I", index_offset))

        # 2. Payloads
        for _, _, _, content in entries_meta:
            output.write(content)

        # 3. Index table (52 bytes each)
        for name_bytes, rel_offset, sz, _ in entries_meta:
            output.write(name_bytes)
            output.write(struct.pack("<II", rel_offset, sz))
            output.write(b"\x00" * 12)


@register_format
class FfaArcFormat(NativeFormat):
    """FFA System resource archive (.arc) with M2T* magic and trailer index."""

    tag: ClassVar[str] = "FFA/ARC"
    description: ClassVar[str] = "FFA System resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("arc",)
    aliases: ClassVar[tuple[str, ...]] = ("FFA/ARC", "FFA_ARC")
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for M2TYPE_WAV, M2T_BMP, M2T_WORD magic and trailer index."""
        if reader.length < 24:
            return False

        try:
            reader.seek(0)
            magic = reader.read_bytes(10)
            if not (
                magic.startswith(b"M2TYPE_WAV")
                or magic.startswith(b"M2T_BMP")
                or magic.startswith(b"M2T_WORD")
            ):
                return False

            reader.seek(reader.length - 12)
            index_size = reader.read_u32()
            count = reader.read_i32()
            index_offset = reader.length - 20 - index_size

            if index_offset <= 0 or count <= 0 or count > 0xFFFFF:
                return False
            if index_size != count * 24:
                return False

            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List all entries from the trailer index in FFA/ARC."""
        reader.seek(reader.length - 12)
        index_size = reader.read_u32()
        count = reader.read_i32()
        index_offset = reader.length - 20 - index_size

        if index_offset <= 0 or count <= 0 or count > 0xFFFFF:
            raise CorruptArchiveError(f"Invalid trailer index in FFA/ARC: {index_offset}")
        if index_size != count * 24:
            raise CorruptArchiveError(f"Corrupt trailer index size in FFA/ARC: {index_size}")

        reader.seek(index_offset)
        entries: list[Entry] = []

        for _ in range(count):
            name_raw = reader.read_exact(16)
            null_pos = name_raw.find(b"\x00")
            if null_pos != -1:
                name_raw = name_raw[:null_pos]

            name = name_raw.decode("cp932", errors="replace")
            offset = reader.read_u32()
            size = reader.read_u32()

            if offset + size > reader.length:
                raise CorruptArchiveError(f"Entry '{name}' extends beyond FFA/ARC boundaries")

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
        """Extract a single uncompressed entry from FFA/ARC."""
        if entry.size == 0:
            return b""
        reader.seek(entry.offset)
        return reader.read_exact(entry.size)
