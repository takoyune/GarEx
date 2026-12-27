"""Noesis IGA resource archive decoder and creator (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Noesis/ArcIGA.cs
- Specification: docs/formats/IGA.md
"""

from __future__ import annotations

from pathlib import Path
from typing import BinaryIO, ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

IGA_MAGIC = b"IGA0"
HEADER_SIZE = 0x10
HEADER_RESERVED_SIZE = 0x0C
MAX_IGA_ENTRIES = 0x40000  # 262,144 entries sanity cap
MAX_PACKED_UINT_BYTES = 5
MAX_NAME_LENGTH = 1024
UINT32_MAX = 0xFFFFFFFF

_CACHE_KEY_INDEX = "iga:index"

_IMAGE_EXTS = frozenset({"bmp", "png", "jpg", "jpeg", "tga", "dds", "gif", "webp", "igf"})
_AUDIO_EXTS = frozenset({"wav", "ogg", "mp3", "flac", "opus", "m4a", "wma", "mid"})
_SCRIPT_EXTS = frozenset({"txt", "s", "scr", "ks", "xml", "json", "csv", "ini", "lua"})


def _detect_type(name: str) -> str:
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _AUDIO_EXTS:
        return "audio"
    if ext in _SCRIPT_EXTS:
        return "script"
    return "unknown"


def _xor_transform(data: bytes, name: str) -> bytes:
    """Apply Noesis IGA's symmetric XOR obfuscation."""
    key = 0xFF if name.lower().endswith(".s") else 0x00
    return bytes(byte ^ (((idx + 2) ^ key) & 0xFF) for idx, byte in enumerate(data))


def _read_packed_uint(reader: BinaryReader) -> int:
    """Read a 7-bit big-endian-order varint terminated by LSB == 1."""
    val = 0
    for _ in range(MAX_PACKED_UINT_BYTES):
        if reader.remaining() < 1:
            raise CorruptArchiveError("IGA packed integer truncated at EOF")
        byte = reader.read_exact(1)[0]
        val = (val << 7) | byte
        if val & 1:
            result = val >> 1
            if result > UINT32_MAX:
                raise CorruptArchiveError(
                    f"IGA packed integer exceeds uint32 range ({result})"
                )
            return result
    raise CorruptArchiveError(
        f"IGA packed integer exceeds maximum length ({MAX_PACKED_UINT_BYTES} bytes)"
    )


def _encode_packed_uint(value: int) -> bytes:
    """Encode an unsigned 32-bit integer in IGA's packed varint format."""
    if value < 0 or value > UINT32_MAX:
        raise ValueError(f"IGA packed integer out of uint32 range: {value}")
    if value == 0:
        return b"\x01"
    chunks: list[int] = []
    remaining = value
    while remaining > 0:
        chunks.append(remaining & 0x7F)
        remaining >>= 7
    chunks.reverse()
    out = bytearray()
    for idx, chunk in enumerate(chunks):
        terminator = 1 if idx == len(chunks) - 1 else 0
        out.append((chunk << 1) | terminator)
    return bytes(out)


def _read_packed_string(reader: BinaryReader, length: int) -> str:
    """Read ``length`` packed byte values and decode as CP932."""
    if length <= 0 or length > MAX_NAME_LENGTH:
        raise CorruptArchiveError(f"Invalid IGA entry name length: {length}")
    raw = bytearray(length)
    for idx in range(length):
        code = _read_packed_uint(reader)
        if code > 0xFF:
            raise CorruptArchiveError(
                f"IGA packed string byte out of range: {code}"
            )
        raw[idx] = code
    try:
        return raw.decode("cp932")
    except UnicodeDecodeError as exc:
        raise CorruptArchiveError(
            f"IGA entry name is not valid CP932: {exc}"
        ) from exc


def _read_header(reader: BinaryReader) -> None:
    """Validate the 16-byte IGA0 header."""
    if reader.length < HEADER_SIZE:
        raise CorruptArchiveError(f"IGA archive header truncated (size={reader.length})")
    reader.seek(0)
    magic = reader.read_exact(4)
    if magic != IGA_MAGIC:
        raise CorruptArchiveError(f"Invalid IGA magic: {magic!r}")


def _read_index(reader: BinaryReader) -> list[tuple[str, int, int]]:
    """Parse and validate the IGA directory index, caching on ``reader.cache``."""
    cached = reader.cache.get(_CACHE_KEY_INDEX)
    if cached is not None:
        return cached

    file_size = reader.length
    _read_header(reader)

    reader.seek(HEADER_SIZE)
    index_length = _read_packed_uint(reader)
    if index_length == 0:
        raise CorruptArchiveError("IGA index section is empty")
    index_start = reader.tell()
    if index_length > file_size - index_start:
        raise CorruptArchiveError(
            f"IGA index_length {index_length} exceeds file bounds "
            f"(index_start={index_start}, file_size={file_size})"
        )
    index_end = index_start + index_length

    raw_entries: list[tuple[int, int, int]] = []
    while reader.tell() < index_end:
        if len(raw_entries) >= MAX_IGA_ENTRIES:
            raise CorruptArchiveError(
                f"IGA entry count exceeds maximum allowed ({MAX_IGA_ENTRIES})"
            )
        name_offset = _read_packed_uint(reader)
        rel_offset = _read_packed_uint(reader)
        size = _read_packed_uint(reader)
        raw_entries.append((name_offset, rel_offset, size))

    if reader.tell() != index_end:
        raise CorruptArchiveError(
            f"IGA index entry misaligned with index_end "
            f"(pos={reader.tell()}, index_end={index_end})"
        )
    if not raw_entries:
        raise CorruptArchiveError("IGA archive contains no entries")

    names_length = _read_packed_uint(reader)
    names_start = reader.tell()
    if names_length > file_size - names_start:
        raise CorruptArchiveError(
            f"IGA names_length {names_length} exceeds file bounds "
            f"(names_start={names_start}, file_size={file_size})"
        )
    data_offset = names_start + names_length

    records: list[tuple[str, int, int]] = []
    count = len(raw_entries)
    for idx, (name_offset, rel_offset, size) in enumerate(raw_entries):
        if name_offset > names_length:
            raise CorruptArchiveError(
                f"IGA entry #{idx} name_offset {name_offset} exceeds names_length {names_length}"
            )
        next_name_offset = raw_entries[idx + 1][0] if idx + 1 < count else names_length
        if next_name_offset < name_offset:
            raise CorruptArchiveError(
                f"IGA entry #{idx} has non-monotonic name_offset "
                f"({name_offset} -> {next_name_offset})"
            )
        name_length = next_name_offset - name_offset
        if reader.tell() >= data_offset and name_length > 0:
            raise CorruptArchiveError(
                f"IGA entry #{idx} name extends past names section"
            )
        name = _read_packed_string(reader, name_length)
        if not name:
            raise CorruptArchiveError(f"IGA entry #{idx} has an empty filename")
        if reader.tell() > data_offset:
            raise CorruptArchiveError(
                f"IGA entry #{idx} packed name exceeds names section bounds"
            )

        abs_offset = data_offset + rel_offset
        if abs_offset > file_size or size > file_size - abs_offset:
            raise CorruptArchiveError(
                f"IGA entry '{name}' (#{idx}) extends beyond file "
                f"(offset={abs_offset}, size={size}, file_size={file_size})"
            )
        records.append((name, abs_offset, size))

    reader.cache[_CACHE_KEY_INDEX] = records
    return records


@register_format
class NoesisIgaFormat(NativeFormat):
    """Noesis IGA (.iga) resource archive decoder and creator."""

    tag: ClassVar[str] = "IGA"
    description: ClassVar[str] = "Noesis resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("iga",)
    aliases: ClassVar[tuple[str, ...]] = ("NOESIS/IGA", "IGA0")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = True

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for IGA0 magic and structurally valid index/names/placement."""
        if reader.length < HEADER_SIZE + 4:
            return False
        try:
            _read_index(reader)
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the IGA0 directory and return archive metadata and entries."""
        records = _read_index(reader)
        entries = [
            Entry(
                name=name,
                size=size,
                offset=offset,
                type=_detect_type(name),
            )
            for name, offset, size in records
        ]
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read and XOR-decode an IGA entry with strict bounds checks."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")
        if entry.size == 0:
            return b""
        if (
            entry.offset < HEADER_SIZE
            or entry.offset > reader.length
            or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond IGA archive bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )

        reader.seek(entry.offset)
        raw = reader.read_exact(entry.size)
        return _xor_transform(raw, entry.name)

    def create(
        self,
        output: BinaryIO,
        files: list[str],
        base_dir: Path | None = None,
    ) -> None:
        """Create a new Noesis IGA0 archive with XOR-obfuscated payloads."""
        if not files or len(files) >= MAX_IGA_ENTRIES:
            raise ValueError(
                f"IGA entry count must be between 1 and {MAX_IGA_ENTRIES - 1}"
            )

        index = bytearray()
        names = bytearray()
        payloads = bytearray()

        for rel_path in files:
            clean_name = rel_path.replace("\\", "/").lstrip("/")
            if not clean_name or "\x00" in clean_name:
                raise ValueError(f"Invalid IGA entry name: {clean_name!r}")
            try:
                raw_name = clean_name.encode("ascii")
            except UnicodeEncodeError as exc:
                raise ValueError(
                    f"IGA entry name must be ASCII for exact varint names_length parity: {clean_name!r}"
                ) from exc
            if len(raw_name) > MAX_NAME_LENGTH:
                raise ValueError(
                    f"IGA entry name exceeds {MAX_NAME_LENGTH} bytes: {clean_name!r}"
                )

            full_path = (base_dir / rel_path) if base_dir else Path(rel_path)
            plain = full_path.read_bytes()
            if len(plain) > UINT32_MAX:
                raise ValueError(f"IGA entry '{clean_name}' exceeds uint32 size limit")

            name_offset = len(names)
            rel_offset = len(payloads)
            if name_offset > UINT32_MAX or rel_offset > UINT32_MAX:
                raise ValueError("IGA archive exceeds uint32 offset limit")

            encoded_name = bytearray()
            for byte in raw_name:
                encoded_name.extend(_encode_packed_uint(byte))

            transformed = _xor_transform(plain, clean_name)
            index.extend(_encode_packed_uint(name_offset))
            index.extend(_encode_packed_uint(rel_offset))
            index.extend(_encode_packed_uint(len(transformed)))
            names.extend(encoded_name)
            payloads.extend(transformed)

        if len(index) > UINT32_MAX or len(names) > UINT32_MAX:
            raise ValueError("IGA directory exceeds uint32 length limit")

        output.seek(0)
        output.write(IGA_MAGIC)
        output.write(b"\x00" * HEADER_RESERVED_SIZE)
        output.write(_encode_packed_uint(len(index)))
        output.write(index)
        output.write(_encode_packed_uint(len(names)))
        output.write(names)
        output.write(payloads)
