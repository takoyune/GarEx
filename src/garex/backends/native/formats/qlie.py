"""QLIE engine PACK/QLIE archive format implementation (Pure Python).

Supports unencrypted QLIE v1.x and v2.x `.pack` archives, including `1PC\\xff`
byte-pair decompressed entries. Encrypted archives (v3.x requiring `key.fkey` or
game-specific keys, or entries with non-zero `encryption_method`) honestly raise
`EncryptedArchiveError`.

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Qlie/ArcQLIE.cs
- Specification: docs/formats/PACK_QLIE.md
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE, BinaryReader
from garex.errors import CorruptArchiveError, EncryptedArchiveError
from garex.models import ArchiveInfo, Entry

QLIE_TAIL_SIZE = 0x1C
QLIE_TAIL_SIGNATURE = b"FilePackVer"
QLIE_1PC_MAGIC = b"1PC\xff"
_MAX_ENTRY_COUNT = 500_000
_MAX_NAME_LENGTH = 0x100
_DEFAULT_NAME_KEY = 0xC4
_CACHE_KEY = "pack_qlie_meta"


@dataclass(frozen=True)
class _QlieEntryMeta:
    offset: int
    size: int
    unpacked_size: int
    is_packed: bool
    encryption_method: int


def _read_tail_header(reader: BinaryReader) -> tuple[int, int, int, int, int] | None:
    """Parse the 28-byte tail header if valid; return (major, minor, count, index_offset, tail_offset)."""
    if reader.length <= QLIE_TAIL_SIZE:
        return None
    tail_offset = reader.length - QLIE_TAIL_SIZE
    reader.seek(tail_offset)
    tail = reader.read_bytes(QLIE_TAIL_SIZE)
    if tail[:11] != QLIE_TAIL_SIGNATURE or tail[12] != ord("."):
        return None
    major_byte = tail[11]
    minor_byte = tail[13]
    if not (ord("0") <= major_byte <= ord("9") and ord("0") <= minor_byte <= ord("9")):
        return None
    major = major_byte - ord("0")
    minor = minor_byte - ord("0")
    count, index_offset = struct.unpack_from("<iQ", tail, 0x10)
    return major, minor, count, index_offset, tail_offset


def _decrypt_name(raw: bytes, *, version: int, name_key: int = _DEFAULT_NAME_KEY) -> str:
    """Decrypt a QLIE v1 or v2 CP932 entry filename."""
    length = len(raw)
    base_key = name_key ^ 0x3E
    key = base_key if version == 1 else (length + base_key) & 0xFF
    decoded = bytes(
        raw[k] ^ ((((k + 1) ^ key) + k + 1) & 0xFF)
        for k in range(length)
    )
    name = decoded.decode("cp932")
    if not name or any(ord(ch) < 0x20 for ch in name):
        raise ValueError("Invalid control character in decrypted QLIE entry name")
    return name


def _parse_index(
    reader: BinaryReader,
    index_offset: int,
    count: int,
    tail_offset: int,
    *,
    name_version: int,
    with_hash: bool,
) -> tuple[list[Entry], dict[tuple[str, int], _QlieEntryMeta]] | None:
    """Attempt to parse the index table under a specific v1/v2 layout scheme."""
    reader.seek(index_offset)
    entries: list[Entry] = []
    meta_map: dict[tuple[str, int], _QlieEntryMeta] = {}
    min_fixed = 24 + (4 if with_hash else 0)

    for _ in range(count):
        if reader.tell() + 2 > tail_offset:
            return None
        name_length = reader.read_u16_le()
        if name_length == 0 or name_length > _MAX_NAME_LENGTH:
            return None
        if reader.tell() + name_length + min_fixed > tail_offset:
            return None
        raw_name = reader.read_bytes(name_length)
        try:
            name = _decrypt_name(raw_name, version=name_version)
        except (UnicodeDecodeError, ValueError):
            return None

        offset = reader.read_i64_le()
        size = reader.read_u32_le()
        unpacked_size = reader.read_u32_le()
        is_packed = reader.read_i32_le() != 0
        encryption_method = reader.read_i32_le()
        if with_hash:
            _ = reader.read_u32_le()

        if offset < 0 or offset > tail_offset or size > tail_offset - offset:
            return None

        entry = Entry(
            name=name,
            size=unpacked_size if is_packed else size,
            packed_size=size if is_packed else None,
            offset=offset,
        )
        entries.append(entry)
        meta_map[(name, offset)] = _QlieEntryMeta(
            offset=offset,
            size=size,
            unpacked_size=unpacked_size,
            is_packed=is_packed,
            encryption_method=encryption_method,
        )

    return entries, meta_map


def decompress_qlie_1pc(data: bytes, max_size: int = DEFAULT_MAX_DECOMPRESS_SIZE) -> bytes:
    """Decompress a QLIE `1PC\\xff` byte-pair encoded payload with strict bounds checks.

    Raises `CorruptArchiveError` on invalid magic, truncated input, dictionary/stack
    overflow, or output exceeding `max_size` / declared `output_length`.
    """
    if max_size <= 0:
        raise CorruptArchiveError(f"Invalid max_size {max_size} for QLIE 1PC decompression")
    if len(data) < 12:
        raise CorruptArchiveError("QLIE 1PC stream is truncated (header < 12 bytes)")
    if data[:4] != QLIE_1PC_MAGIC:
        raise CorruptArchiveError("Invalid QLIE 1PC magic signature")

    is_16bit = (data[4] & 1) != 0
    output_length = struct.unpack_from("<i", data, 8)[0]
    if output_length < 0 or output_length > max_size:
        raise CorruptArchiveError(
            f"QLIE 1PC declared output length {output_length} is out of allowed bounds (max {max_size})"
        )

    output = bytearray(output_length)
    child_node = bytearray(256)
    src = 12
    src_len = len(data)
    dst = 0

    while src < src_len:
        node0 = bytearray(range(256))
        node1 = bytearray(256)

        i = 0
        while i < 256:
            if src >= src_len:
                raise CorruptArchiveError("QLIE 1PC stream truncated while reading dictionary")
            count = data[src]
            src += 1

            if count > 127:
                i += count - 127
                count = 0

            if i > 255:
                break

            count += 1
            for _ in range(count):
                if i >= 256:
                    break
                if src >= src_len:
                    raise CorruptArchiveError("QLIE 1PC stream truncated in dictionary entry")
                b0 = data[src]
                src += 1
                node0[i] = b0
                if b0 != i:
                    if src >= src_len:
                        raise CorruptArchiveError("QLIE 1PC stream truncated in dictionary pair")
                    node1[i] = data[src]
                    src += 1
                i += 1

        if is_16bit:
            if src + 2 > src_len:
                raise CorruptArchiveError("QLIE 1PC stream truncated reading 16-bit block count")
            count = struct.unpack_from("<H", data, src)[0]
            src += 2
        else:
            if src + 4 > src_len:
                raise CorruptArchiveError("QLIE 1PC stream truncated reading 32-bit block count")
            count = struct.unpack_from("<i", data, src)[0]
            src += 4
            if count < 0:
                raise CorruptArchiveError(f"QLIE 1PC negative block count: {count}")

        k = 0
        while True:
            if k > 0:
                k -= 1
                index = child_node[k]
            else:
                if count == 0:
                    break
                count -= 1
                if src >= src_len:
                    raise CorruptArchiveError("QLIE 1PC stream truncated in literal/symbol data")
                index = data[src]
                src += 1

            if node0[index] == index:
                if dst >= output_length:
                    raise CorruptArchiveError("QLIE 1PC decompressed data exceeds declared output length")
                output[dst] = index
                dst += 1
            else:
                if k + 2 > 256:
                    raise CorruptArchiveError("QLIE 1PC decode stack overflow")
                child_node[k] = node1[index]
                k += 1
                child_node[k] = node0[index]
                k += 1

    if dst != output_length:
        raise CorruptArchiveError(
            f"QLIE 1PC output length mismatch: got {dst} bytes, expected {output_length}"
        )

    return bytes(output)


@register_format
class QliePackFormat(NativeFormat):
    """QLIE engine `.pack` archive decoder (unencrypted v1/v2 + `1PC\\xff` decompression)."""

    tag: ClassVar[str] = "PACK/QLIE"
    description: ClassVar[str] = "QLIE engine resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("pack",)
    aliases: ClassVar[tuple[str, ...]] = ("QLIE", "QLIE/PACK")
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Check for the `FilePackVerX.Y` tail signature with valid version digits."""
        try:
            header = _read_tail_header(reader)
            return header is not None
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse QLIE index table; raise `EncryptedArchiveError` for v3+ encrypted archives."""
        header = _read_tail_header(reader)
        if header is None:
            raise CorruptArchiveError(f"Invalid QLIE tail header in '{path.name}'")

        major, minor, count, index_offset, tail_offset = header
        if count <= 0 or count > _MAX_ENTRY_COUNT:
            raise CorruptArchiveError(f"Invalid QLIE entry count {count} in '{path.name}'")
        if index_offset < 0 or index_offset >= tail_offset:
            raise CorruptArchiveError(
                f"QLIE index offset {index_offset} out of bounds in '{path.name}'"
            )

        if major >= 3:
            raise EncryptedArchiveError(
                f"QLIE FilePackVer{major}.{minor} archive '{path.name}' requires a game-specific "
                "key or 'key.fkey' file (use the Windows bridge or provide game key data)."
            )

        if major > 1:
            schemes = ((2, True),)
        else:
            # PackVer1.0 may use V1/V1, V2/WithoutHash, or V2/WithHash.
            schemes = ((1, False), (2, False), (2, True))

        parsed: tuple[list[Entry], dict[tuple[str, int], _QlieEntryMeta]] | None = None
        for name_version, with_hash in schemes:
            parsed = _parse_index(
                reader,
                index_offset,
                count,
                tail_offset,
                name_version=name_version,
                with_hash=with_hash,
            )
            if parsed is not None:
                break

        if parsed is None:
            raise CorruptArchiveError(f"Failed to parse QLIE index table in '{path.name}'")

        entries, meta_map = parsed
        reader.cache[_CACHE_KEY] = meta_map
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read and optionally `1PC\\xff`-decompress a single unencrypted QLIE entry."""
        meta_map: dict[tuple[str, int], _QlieEntryMeta] | None = reader.cache.get(_CACHE_KEY)
        meta = meta_map.get((entry.name, entry.offset)) if meta_map is not None else None

        if meta is not None and meta.encryption_method != 0:
            raise EncryptedArchiveError(
                f"QLIE entry '{entry.name}' is encrypted (method {meta.encryption_method}) and "
                "requires a game-specific key/'key.fkey' file (or the Windows bridge)."
            )

        if meta is not None:
            offset = meta.offset
            read_size = meta.size
            is_packed = meta.is_packed
        else:
            offset = entry.offset
            read_size = entry.packed_size if entry.packed_size is not None else entry.size
            is_packed = entry.is_packed

        if offset < 0 or read_size < 0 or offset + read_size > reader.length:
            raise CorruptArchiveError(
                f"QLIE entry '{entry.name}' bounds ({offset}+{read_size}) exceed archive size ({reader.length})"
            )

        reader.seek(offset)
        data = reader.read_bytes(read_size)

        if is_packed and data[:4] == QLIE_1PC_MAGIC:
            return decompress_qlie_1pc(data)
        return data
