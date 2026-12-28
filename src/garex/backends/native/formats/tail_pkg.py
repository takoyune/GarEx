"""Archive PKG/ARCHIVE resource container decoder (Pure Python).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Tail/ArcPKG.cs
- Specification: docs/formats/PKG_ARCHIVE.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

PKG_MAGIC = b"PKG "
HEADER_SIZE = 8
ENTRY_SIZE = 8
MAX_PKG_ENTRIES = 0x40000  # 262,144 entries (GARbro IsSaneCount upper bound)

PREN_SIGNATURE = b"PREN"
RP_SIGNATURE = b"RP\x00\x00"
CFP0_SIGNATURE = b"CFP0"
HP_SIGNATURE = b"HP\x00\x00"

_MAX_UNPACKED_SIZE = 256 * 1024 * 1024  # 256 MiB safety cap
_MAX_UNPACK_LAYERS = 16
_HP_TREE_SIZE = 0x400
_HP_MAX_NODE_INDEX = _HP_TREE_SIZE // 2  # 0x200

_IMAGE_MAGICS = (
    b"\x89PNG\r\n\x1a\n",
    b"BM",
    b"\xff\xd8\xff",
    b"GIF87a",
    b"GIF89a",
)


def _validate_placement(
    offset: int,
    size: int,
    file_size: int,
    data_start: int,
    label: str,
) -> None:
    """Strictly validate entry payload bounds against file size and index end."""
    if offset < 0 or size < 0 or offset > file_size or size > file_size - offset:
        raise CorruptArchiveError(
            f"PKG/ARCHIVE {label} extends beyond file "
            f"(offset={offset}, size={size}, file_size={file_size})"
        )
    if size > 0 and offset < data_start:
        raise CorruptArchiveError(
            f"PKG/ARCHIVE {label} overlaps header/index "
            f"(offset={offset}, size={size}, data_start={data_start})"
        )


def _validate_unpacked_size(unpacked_size: int, scheme: str) -> None:
    if unpacked_size < 0 or unpacked_size > _MAX_UNPACKED_SIZE:
        raise CorruptArchiveError(
            f"Invalid {scheme} unpacked size: {unpacked_size}"
        )


def _detect_payload_type(reader: BinaryReader, offset: int, size: int) -> str:
    """Best-effort magic-based type detection for uncompressed payloads."""
    if size < 2:
        return "unknown"
    probe_len = min(size, 12)
    reader.seek(offset)
    head = reader.read_exact(probe_len)
    if any(head.startswith(m) for m in _IMAGE_MAGICS):
        return "image"
    if head.startswith(b"OggS"):
        return "audio"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio"
    return "unknown"


def _unpack_pren(data: bytes) -> bytes:
    """Decompress Tail CAF/PKG PREN or RP RLE stream."""
    if len(data) < 16:
        raise CorruptArchiveError("PREN/RP stream header truncated")
    unpacked_size = struct.unpack_from("<i", data, 8)[0]
    _validate_unpacked_size(unpacked_size, "PREN/RP")
    rle_code = data[12]

    output = bytearray(unpacked_size)
    src = 16
    dst = 0
    length = len(data)

    while dst < unpacked_size:
        if src >= length:
            break
        v = data[src]
        src += 1
        if v == rle_code:
            if src >= length:
                raise CorruptArchiveError("PREN/RP stream truncated at RLE count")
            count = data[src]
            src += 1
            fill = rle_code
            if count > 2:
                if src >= length:
                    raise CorruptArchiveError("PREN/RP stream truncated at RLE value")
                fill = data[src]
                src += 1
            if count > unpacked_size - dst:
                raise CorruptArchiveError(
                    f"PREN/RP RLE run overflows output buffer (dst={dst}, count={count}, size={unpacked_size})"
                )
            if count:
                output[dst : dst + count] = bytes((fill,)) * count
                dst += count
        else:
            output[dst] = v
            dst += 1

    return bytes(output)


def _unpack_cfp0(data: bytes) -> bytes:
    """Decompress Tail CAF/PKG CFP0 LZ/RLE stream."""
    if len(data) < 12:
        raise CorruptArchiveError("CFP0 stream header truncated")
    unpacked_size = struct.unpack_from("<i", data, 8)[0]
    _validate_unpacked_size(unpacked_size, "CFP0")

    output = bytearray(unpacked_size)
    src = 12
    dst = 0
    length = len(data)

    while dst < unpacked_size:
        if src >= length:
            return bytes(output)
        cmd = data[src]
        src += 1
        count = 0

        if cmd == 0:
            if src >= length:
                raise CorruptArchiveError("CFP0 cmd 0 truncated at count")
            count = data[src]
            src += 1
            if src + count > length:
                raise CorruptArchiveError("CFP0 cmd 0 truncated at literal payload")
            if count > unpacked_size - dst:
                raise CorruptArchiveError("CFP0 cmd 0 overflows output buffer")
            output[dst : dst + count] = data[src : src + count]
            src += count
        elif cmd == 1:
            if src + 4 > length:
                raise CorruptArchiveError("CFP0 cmd 1 truncated at count")
            count = struct.unpack_from("<i", data, src)[0]
            src += 4
            if count < 0 or src + count > length:
                raise CorruptArchiveError(f"CFP0 cmd 1 invalid count: {count}")
            if count > unpacked_size - dst:
                raise CorruptArchiveError("CFP0 cmd 1 overflows output buffer")
            output[dst : dst + count] = data[src : src + count]
            src += count
        elif cmd == 2:
            if src + 2 > length:
                raise CorruptArchiveError("CFP0 cmd 2 truncated")
            count = data[src]
            fill = data[src + 1]
            src += 2
            if count > unpacked_size - dst:
                raise CorruptArchiveError("CFP0 cmd 2 overflows output buffer")
            if count:
                output[dst : dst + count] = bytes((fill,)) * count
        elif cmd == 3:
            if src + 5 > length:
                raise CorruptArchiveError("CFP0 cmd 3 truncated")
            count = struct.unpack_from("<i", data, src)[0]
            fill = data[src + 4]
            src += 5
            if count < 0 or count > unpacked_size - dst:
                raise CorruptArchiveError(f"CFP0 cmd 3 invalid count: {count}")
            if count:
                output[dst : dst + count] = bytes((fill,)) * count
        elif cmd == 6:
            if src + 4 > length:
                raise CorruptArchiveError("CFP0 cmd 6 truncated")
            offset, count = struct.unpack_from("<HH", data, src)
            src += 4
            if offset <= 0 or offset > dst:
                raise CorruptArchiveError(
                    f"CFP0 cmd 6 invalid back-reference offset: {offset} (dst={dst})"
                )
            if count > unpacked_size - dst:
                raise CorruptArchiveError("CFP0 cmd 6 overflows output buffer")
            copy_src = dst - offset
            for i in range(count):
                output[dst + i] = output[copy_src + i]
        elif cmd == 15:
            return bytes(output)
        else:
            raise CorruptArchiveError(f"Unknown CFP0 command: {cmd}")

        dst += count

    return bytes(output)


def _unpack_hp(data: bytes) -> bytes:
    """Decompress Tail CAF/PKG HP Huffman-coded stream."""
    if len(data) < 24:
        raise CorruptArchiveError("HP stream header truncated")
    unpacked_size, root_token, node_count, packed_count = struct.unpack_from("<iiii", data, 8)
    _validate_unpacked_size(unpacked_size, "HP")
    if packed_count < 0 or packed_count > unpacked_size:
        raise CorruptArchiveError(
            f"HP invalid packed_count={packed_count} for unpacked_size={unpacked_size}"
        )
    if root_token < 0 or root_token >= _HP_MAX_NODE_INDEX:
        raise CorruptArchiveError(f"HP invalid root_token: {root_token}")

    remaining_nodes = node_count + root_token - 0xFF
    if remaining_nodes < 0 or remaining_nodes > _HP_MAX_NODE_INDEX:
        raise CorruptArchiveError(
            f"HP invalid node table count: {remaining_nodes}"
        )

    src = 24
    length = len(data)
    if src + remaining_nodes * 12 > length:
        raise CorruptArchiveError("HP Huffman node table truncated")

    tree_nodes = [-1] * _HP_TREE_SIZE
    for _ in range(remaining_nodes):
        node_idx, left, right = struct.unpack_from("<iii", data, src)
        src += 12
        node = node_idx * 2
        if node < 0 or node + 1 >= _HP_TREE_SIZE:
            raise CorruptArchiveError(f"HP node index out of bounds: {node_idx}")
        tree_nodes[node] = left
        tree_nodes[node + 1] = right

    output = bytearray(unpacked_size)
    bits = 0
    bit_mask = 0
    for dst in range(packed_count):
        symbol = root_token
        for _step in range(_HP_TREE_SIZE):
            if bit_mask == 0:
                if src >= length:
                    raise CorruptArchiveError("HP bitstream truncated")
                bits = data[src]
                src += 1
                bit_mask = 128
            node = symbol * 2 + (1 if (bits & bit_mask) else 0)
            if node < 0 or node >= _HP_TREE_SIZE:
                raise CorruptArchiveError(f"HP traversal node out of bounds: {node}")
            symbol = tree_nodes[node]
            bit_mask >>= 1
            if symbol < 0 or symbol >= _HP_MAX_NODE_INDEX:
                raise CorruptArchiveError(f"HP decoded symbol out of bounds: {symbol}")
            if tree_nodes[symbol * 2] == -1:
                break
        else:
            raise CorruptArchiveError("HP Huffman tree cycle detected")
        if symbol > 0xFF:
            raise CorruptArchiveError(f"HP leaf symbol out of byte range: {symbol}")
        output[dst] = symbol

    return bytes(output)


def _unwrap_caf_layers(data: bytes, entry_name: str) -> bytes:
    """Iteratively unwrap PREN/RP, CFP0, and HP compression layers."""
    current = data
    for _layer in range(_MAX_UNPACK_LAYERS):
        if len(current) < 4:
            return current
        sig = current[:4]
        if sig in (PREN_SIGNATURE, RP_SIGNATURE):
            current = _unpack_pren(current)
        elif sig == CFP0_SIGNATURE:
            current = _unpack_cfp0(current)
        elif sig == HP_SIGNATURE:
            current = _unpack_hp(current)
        else:
            return current
    raise CorruptArchiveError(
        f"PKG/ARCHIVE entry '{entry_name}' exceeded max compression layers ({_MAX_UNPACK_LAYERS})"
    )


def _read_header(reader: BinaryReader) -> tuple[int, int]:
    """Read and validate the 8-byte PKG/ARCHIVE header.

    Returns ``(count, data_start)``.
    """
    file_size = reader.length
    if file_size < HEADER_SIZE:
        raise CorruptArchiveError(f"PKG/ARCHIVE header truncated (size={file_size})")

    reader.seek(0)
    magic, count = struct.unpack("<4si", reader.read_exact(HEADER_SIZE))
    if magic != PKG_MAGIC:
        raise CorruptArchiveError(f"Invalid PKG/ARCHIVE magic: {magic!r}")
    if count <= 0 or count >= MAX_PKG_ENTRIES:
        raise CorruptArchiveError(f"Invalid PKG/ARCHIVE entry count: {count}")

    index_size = count * ENTRY_SIZE
    if index_size > file_size - HEADER_SIZE:
        raise CorruptArchiveError(
            f"PKG/ARCHIVE index table truncated "
            f"(count={count}, needed={HEADER_SIZE + index_size}, file_size={file_size})"
        )
    return count, HEADER_SIZE + index_size


def _read_entries(reader: BinaryReader, path: Path) -> list[Entry]:
    """Parse and validate the PKG/ARCHIVE index table."""
    cached = reader.cache.get("tail_pkg_entries")
    if cached is not None:
        return cached

    file_size = reader.length
    count, data_start = _read_header(reader)
    base_name = path.stem
    default_type = "image" if base_name.lower() == "cg" else None

    reader.seek(HEADER_SIZE)
    index_data = reader.read_exact(count * ENTRY_SIZE)

    entries: list[Entry] = []
    for idx in range(count):
        offset, size = struct.unpack_from("<II", index_data, idx * ENTRY_SIZE)
        name = f"{base_name}#{idx:04d}"
        _validate_placement(offset, size, file_size, data_start, f"entry '{name}'")

        entry_type = (
            default_type
            if default_type is not None
            else _detect_payload_type(reader, offset, size)
        )
        entries.append(
            Entry(
                name=name,
                size=size,
                packed_size=None,
                offset=offset,
                type=entry_type,
            )
        )

    reader.cache["tail_pkg_entries"] = entries
    return entries


@register_format
class TailPkgFormat(NativeFormat):
    """Archive PKG/ARCHIVE resource container decoder."""

    tag: ClassVar[str] = "PKG/ARCHIVE"
    description: ClassVar[str] = "Archive's resource container"
    extensions: ClassVar[tuple[str, ...]] = ("pkg",)
    aliases: ClassVar[tuple[str, ...]] = ()
    kind: ClassVar[str] = "archive"
    can_write: ClassVar[bool] = False

    def probe(self, reader: BinaryReader) -> bool:
        """Probe for PKG/ARCHIVE magic, valid header, and sane first entry bounds."""
        if reader.length < HEADER_SIZE:
            return False
        try:
            _count, data_start = _read_header(reader)
            reader.seek(HEADER_SIZE)
            offset, size = struct.unpack("<II", reader.read_exact(ENTRY_SIZE))
            _validate_placement(offset, size, reader.length, data_start, "probe entry #0")
            return True
        except Exception:
            return False

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse the PKG/ARCHIVE index table and return archive info and entries."""
        entries = _read_entries(reader, path)
        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read and decompress (if PREN/RP/CFP0/HP wrapped) a PKG/ARCHIVE entry."""
        if entry.size < 0:
            raise CorruptArchiveError(f"Negative size {entry.size} for entry '{entry.name}'")
        if entry.size == 0:
            return b""
        if (
            entry.offset < HEADER_SIZE + ENTRY_SIZE
            or entry.offset > reader.length
            or entry.size > reader.length - entry.offset
        ):
            raise CorruptArchiveError(
                f"Entry '{entry.name}' extends beyond PKG/ARCHIVE bounds "
                f"(offset={entry.offset}, size={entry.size}, file_size={reader.length})"
            )
        reader.seek(entry.offset)
        raw = reader.read_exact(entry.size)
        return _unwrap_caf_layers(raw, entry.name)
