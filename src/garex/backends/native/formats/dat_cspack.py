"""CatSystem engine DAT/CSPACK (CsPack2) archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/CatSystem/ArcDAT.cs
- Specification: docs/formats/DAT_CSPACK.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

CSPACK_MAGIC = b"CsPack2"
CSPACK_MAGIC_FULL = b"CsPack2\x00"
HEADER_SIZE = 12
ENTRY_SIZE = 24
NAME_LENGTH = 0x1E  # 30 base-40 digits packed into 5 x uint32 LE (20 bytes)
EXT_OFFSET = 0x10
MAX_STEM_WITH_EXT = EXT_OFFSET - 1  # 15 chars so terminator sits before index 0x10
MAX_STEM_NO_EXT = EXT_OFFSET  # 16 chars so index 0x10 remains 0
MAX_EXT_LEN = 3

UINT32_MAX = 0xFFFFFFFF
MAX_CSPACK_ENTRIES = 0x40000  # 262,144 entries sanity cap

_ALPHABET = "_0123456789abcdefghijklmnopqrstuvwxyz_"
_ALPHABET_LEN = len(_ALPHABET)
_CHAR_TO_IDX: dict[str, int] = {ch: i for i, ch in enumerate(_ALPHABET) if i > 0}

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp", "hg2", "hg3"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "flac", "opus", "m4a", "wma", "pcm"})
_SCRIPT_EXTS = frozenset({"txt", "scr", "cst", "xml", "json", "csv", "ini", "lua"})


def _detect_type(name: str) -> str:
    """Detect entry type from filename extension."""
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


def _append_chars(digits: list[int], start: int, length: int, out: list[str]) -> None:
    """Append decoded base-40 characters until terminator 0 or ``length`` chars."""
    for i in range(length):
        code = digits[start + i]
        if code == 0:
            break
        if code >= _ALPHABET_LEN:
            raise CorruptArchiveError(
                f"DAT/CSPACK filename contains out-of-range base-40 digit {code}"
            )
        out.append(_ALPHABET[code])


def _decode_name(entry_buf: bytes) -> str:
    """Decode the 20-byte base-40 packed CatSystem CsPack2 filename."""
    digits = [0] * NAME_LENGTH
    word_bytes_len = (NAME_LENGTH // 6) * 4
    dst = 0
    for pos in range(0, word_bytes_len, 4):
        num = struct.unpack_from("<I", entry_buf, pos)[0]
        for i in range(5, -1, -1):
            val = num % 40
            num //= 40
            digits[dst + i] = val
        dst += 6

    chars: list[str] = []
    _append_chars(digits, 0, NAME_LENGTH - 4, chars)
    if digits[EXT_OFFSET] != 0:
        chars.append(".")
        _append_chars(digits, EXT_OFFSET, MAX_EXT_LEN, chars)

    name = "".join(chars)
    if not name:
        raise CorruptArchiveError("DAT/CSPACK entry decoded to an empty filename")
    return name


def _encode_name(name: str) -> bytes:
    """Validate and encode a CatSystem CsPack2 filename into 20 bytes."""
    if not name or "\x00" in name:
        raise ValueError(f"Invalid DAT/CSPACK entry name: {name!r}")

    if "." in name:
        stem, ext = name.split(".", 1)
        if not stem or not ext or "." in ext:
            raise ValueError(f"Invalid DAT/CSPACK entry name: {name!r}")
        if len(stem) > MAX_STEM_WITH_EXT:
            raise ValueError(
                f"DAT/CSPACK stem '{stem}' exceeds {MAX_STEM_WITH_EXT} characters "
                f"when an extension is present"
            )
        if len(ext) > MAX_EXT_LEN:
            raise ValueError(
                f"DAT/CSPACK extension '{ext}' exceeds {MAX_EXT_LEN} characters"
            )
    else:
        stem = name
        ext = ""
        if len(stem) > MAX_STEM_NO_EXT:
            raise ValueError(
                f"DAT/CSPACK stem '{stem}' exceeds {MAX_STEM_NO_EXT} characters"
            )

    digits = [0] * NAME_LENGTH
    for i, ch in enumerate(stem):
        idx = _CHAR_TO_IDX.get(ch)
        if idx is None:
            raise ValueError(
                f"DAT/CSPACK entry name '{name}' contains unsupported character {ch!r}"
            )
        digits[i] = idx

    for i, ch in enumerate(ext):
        idx = _CHAR_TO_IDX.get(ch)
        if idx is None:
            raise ValueError(
                f"DAT/CSPACK entry name '{name}' contains unsupported character {ch!r}"
            )
        digits[EXT_OFFSET + i] = idx

    words: list[int] = []
    for dst in range(0, NAME_LENGTH, 6):
        val = 0
        for i in range(6):
            val = val * 40 + digits[dst + i]
        words.append(val)
    return struct.pack("<5I", *words)


def _read_entries(reader: BinaryReader) -> list[Entry]:
    """Parse and strictly validate the DAT/CSPACK header and entry index."""
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(
            f"DAT/CSPACK archive header truncated (size={file_size})"
        )

    reader.seek(0)
    header = reader.read_exact(HEADER_SIZE)
    if header[:7] != CSPACK_MAGIC:
        raise CorruptArchiveError(f"Invalid DAT/CSPACK magic: {header[:7]!r}")

    data_offset = struct.unpack_from("<I", header, 8)[0]
    if data_offset < HEADER_SIZE:
        raise CorruptArchiveError(
            f"DAT/CSPACK data_offset {data_offset} is smaller than header size ({HEADER_SIZE})"
        )
    if data_offset > file_size:
        raise CorruptArchiveError(
            f"DAT/CSPACK data_offset {data_offset} exceeds file size ({file_size})"
        )

    count = (data_offset - HEADER_SIZE) // ENTRY_SIZE
    if count <= 0 or count >= MAX_CSPACK_ENTRIES:
        raise CorruptArchiveError(
            f"Invalid DAT/CSPACK entry count: {count} (data_offset={data_offset})"
        )

    entries: list[Entry] = []
    next_offset = data_offset
    index_pos = HEADER_SIZE

    for idx in range(count):
        reader.seek(index_pos)
        entry_buf = reader.read_exact(ENTRY_SIZE)
        name = _decode_name(entry_buf)
        offset = next_offset
        w0, w1 = struct.unpack_from("<2I", entry_buf, 0)
        obf_next = struct.unpack_from("<I", entry_buf, ENTRY_SIZE - 4)[0]
        next_offset = (w0 ^ w1 ^ obf_next) & UINT32_MAX

        if next_offset < offset:
            raise CorruptArchiveError(
                f"DAT/CSPACK entry #{idx} '{name}' has inverted offset range "
                f"(offset={offset}, next_offset={next_offset})"
            )
        size = next_offset - offset
        if offset > file_size or size > file_size - offset:
            raise CorruptArchiveError(
                f"DAT/CSPACK entry #{idx} '{name}' extends beyond file "
                f"(offset={offset}, size={size}, file_size={file_size})"
            )

        entries.append(
            Entry(
                name=name,
                size=size,
                packed_size=None,
                offset=offset,
                type=_detect_type(name),
            )
        )
        index_pos += ENTRY_SIZE

    return entries


@register_format
class CatSystemCsPackDatFormat(NativeFormat):
    """CatSystem engine DAT/CSPACK (CsPack2) archive decoder and creator."""

    tag: ClassVar[str] = "DAT/CSPACK"
    description: ClassVar[str] = "Cat System resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("dat",)
    aliases: ClassVar[tuple[str, ...]] = ("CSPACK", "CATSYSTEM/CSPACK")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for ``CsPack2`` magic and a strictly valid index table."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            _read_entries(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the DAT/CSPACK archive directory and return metadata and entries."""
        entries = _read_entries(reader)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Extract raw entry bytes with strict bounds checking."""
        if entry.offset < 0 or entry.size < 0:
            raise CorruptArchiveError(
                f"Invalid negative bounds for DAT/CSPACK entry '{entry.name}' "
                f"(offset={entry.offset}, size={entry.size})"
            )
        if entry.size == 0:
            return b""
        if entry.offset > reader.length or entry.size > reader.length - entry.offset:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond DAT/CSPACK archive bounds "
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
        """Create a new uncompressed DAT/CSPACK (CsPack2) archive."""
        count = len(files)
        if count <= 0 or count >= MAX_CSPACK_ENTRIES:
            raise ValueError(
                f"DAT/CSPACK entry count must be between 1 and {MAX_CSPACK_ENTRIES - 1}"
            )

        data_offset = HEADER_SIZE + count * ENTRY_SIZE
        if data_offset > UINT32_MAX:
            raise ValueError("DAT/CSPACK index exceeds uint32 offset limit")

        encoded_names: list[bytes] = []
        payloads: list[bytes] = []
        cursor = data_offset
        for rel_path in files:
            packed_name = _encode_name(rel_path)
            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            payload = full_path.read_bytes()
            if cursor > UINT32_MAX or len(payload) > UINT32_MAX - cursor:
                raise ValueError("DAT/CSPACK archive exceeds uint32 offset limit")
            encoded_names.append(packed_name)
            payloads.append(payload)
            cursor += len(payload)

        output.seek(0)
        output.write(CSPACK_MAGIC_FULL)
        output.write(struct.pack("<I", data_offset))

        cursor = data_offset
        for packed_name, payload in zip(encoded_names, payloads, strict=True):
            w0, w1 = struct.unpack_from("<2I", packed_name, 0)
            next_offset = cursor + len(payload)
            obf_next = (w0 ^ w1 ^ next_offset) & UINT32_MAX
            output.write(packed_name)
            output.write(struct.pack("<I", obf_next))
            cursor = next_offset

        for payload in payloads:
            output.write(payload)
