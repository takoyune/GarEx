"""Tests for Native PAK/MAGI (MAGI resource archive) format decoder."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.errors import CorruptArchiveError, UnsupportedFormatError

HEADER_SIZE = 0x118


def _build_magi_pak(
    version: int,
    records: list[tuple[str, bytes, bool] | tuple[str, None, bool]],
    *,
    raw_index_override: bytes | None = None,
    count_override: int | None = None,
    index_size_override: int | None = None,
    corrupt_payload: dict[str, bytes] | None = None,
    force_equal_packed_size: bool = False,
) -> bytes:
    """Build a synthetic PAK/MAGI v3 or v4 archive in memory.

    Each item in records is:
      - (dir_name, None, True) for a v4 directory record
      - (file_name, payload_bytes, compress) for a file record
    """
    index_buf = bytearray()
    payload_buf = bytearray()

    for name, data, flag in records:
        name_bytes = name.encode("cp932") + b"\x00"
        if version > 3 and data is None and flag:
            # Directory entry in v4
            index_buf += struct.pack("<i", len(name_bytes))
            index_buf += name_bytes
            index_buf += struct.pack("<i", 1)  # is_dir = 1
            index_buf += struct.pack("<qiq", 0, 0, 0)
            continue

        assert data is not None
        is_dir_val = 0
        compress = flag
        rel_offset = len(payload_buf)
        unpacked_size = len(data)

        if compress:
            stored = zlib.compress(data)
            if corrupt_payload and name in corrupt_payload:
                stored = corrupt_payload[name]
            is_packed_flag = 1
            packed_size = len(stored)
        else:
            stored = data
            if corrupt_payload and name in corrupt_payload:
                stored = corrupt_payload[name]
            is_packed_flag = 0
            packed_size = 0

        if force_equal_packed_size and compress:
            unpacked_size = len(stored)

        payload_buf += stored

        index_buf += struct.pack("<i", len(name_bytes))
        index_buf += name_bytes
        if version > 3:
            index_buf += struct.pack("<i", is_dir_val)
        index_buf += struct.pack(
            "<IIIII",
            rel_offset,
            unpacked_size,
            0,  # reserved
            is_packed_flag,
            packed_size,
        )

    compressed_index = (
        raw_index_override if raw_index_override is not None else zlib.compress(bytes(index_buf))
    )
    count = count_override if count_override is not None else len(records)
    index_size = index_size_override if index_size_override is not None else len(compressed_index)

    header = bytearray(HEADER_SIZE)
    struct.pack_into("<iiII", header, 0, version, count, 0, index_size)

    return bytes(header) + compressed_index + bytes(payload_buf)


def test_magi_pak_registered_and_alias() -> None:
    """Verify PAK/MAGI is registered with canonical tag and MAGI/PAK alias."""
    fmt = get_native_format("PAK/MAGI")
    alias_fmt = get_native_format("MAGI/PAK")
    assert fmt is not None
    assert alias_fmt is fmt
    assert fmt.tag == "PAK/MAGI"
    assert "pak" in fmt.extensions


def test_magi_pak_v3_open_list_read(tmp_path: Path) -> None:
    """Verify synthetic PAK/MAGI v3 archive with stored and zlib-packed entries."""
    plain_data = b"Hello MAGI v3 uncompressed!" * 4
    packed_data = b"MAGI v3 compressed payload! " * 30
    arc_bytes = _build_magi_pak(
        3,
        [
            ("script.txt", plain_data, False),
            ("data/scene01.bin", packed_data, True),
        ],
    )
    arc_path = tmp_path / "sample_v3.pak"
    arc_path.write_bytes(arc_bytes)

    with garex.open_archive(arc_path, backend="native") as arc:
        assert arc.format == "PAK/MAGI"
        assert len(arc) == 2
        entries = arc.entries()
        assert entries[0].name == "script.txt"
        assert entries[0].size == len(plain_data)
        assert not entries[0].is_packed
        assert entries[1].name == "data/scene01.bin"
        assert entries[1].size == len(packed_data)
        assert entries[1].is_packed
        assert arc.read("script.txt") == plain_data
        assert arc.read("data/scene01.bin") == packed_data


def test_magi_pak_v4_with_directories(tmp_path: Path) -> None:
    """Verify synthetic PAK/MAGI v4 archive handles directory records and path combining."""
    bg_data = b"\x89PNG\r\n\x1a\n" + b"BG_DATA" * 40
    voice_data = b"OggS" + b"\x00\x02" + b"VOICE" * 10
    arc_bytes = _build_magi_pak(
        4,
        [
            ("bg", None, True),
            ("title.png", bg_data, True),
            ("voice", None, True),
            ("ch01.ogg", voice_data, False),
        ],
    )
    arc_path = tmp_path / "sample_v4.pak"
    arc_path.write_bytes(arc_bytes)

    with garex.open_archive(arc_path, backend="native") as arc:
        assert arc.format == "PAK/MAGI"
        assert len(arc) == 2
        names = [e.name for e in arc.entries()]
        assert names == ["bg/title.png", "voice/ch01.ogg"]
        assert arc.read("bg/title.png") == bg_data
        assert arc.read("voice/ch01.ogg") == voice_data


def test_magi_pak_invalid_signature_rejected(tmp_path: Path) -> None:
    """Verify invalid version / header / non-zlib bytes are rejected by probe."""
    native = NativeBackend()

    bad_ver = bytearray(HEADER_SIZE + 32)
    struct.pack_into("<iiII", bad_ver, 0, 5, 1, 0, 16)
    bad_ver[HEADER_SIZE : HEADER_SIZE + 2] = b"\x78\x9c"
    p1 = tmp_path / "bad_ver.pak"
    p1.write_bytes(bytes(bad_ver))
    assert native.probe(p1) is None
    with pytest.raises(UnsupportedFormatError):
        garex.open_archive(p1, backend="native")

    bad_zlib_hdr = bytearray(HEADER_SIZE + 32)
    struct.pack_into("<iiII", bad_zlib_hdr, 0, 3, 1, 0, 16)
    bad_zlib_hdr[HEADER_SIZE : HEADER_SIZE + 2] = b"\xDE\xAD"
    p2 = tmp_path / "bad_zlib_hdr.pak"
    p2.write_bytes(bytes(bad_zlib_hdr))
    assert native.probe(p2) is None

    too_short = tmp_path / "short.pak"
    too_short.write_bytes(struct.pack("<ii", 3, 1))
    assert native.probe(too_short) is None


def test_magi_pak_corrupt_index_zlib_raises(tmp_path: Path) -> None:
    """Verify corrupt zlib index stream raises CorruptArchiveError."""
    bad_index = b"\x78\x9c" + b"\xff\xfe\xfd\xfc" * 8
    arc_bytes = _build_magi_pak(3, [], raw_index_override=bad_index, count_override=1)
    arc_path = tmp_path / "corrupt_index.pak"
    arc_path.write_bytes(arc_bytes)

    with pytest.raises(CorruptArchiveError):
        garex.open_archive(arc_path, backend="native")


def test_magi_pak_corrupt_entry_bounds_raises(tmp_path: Path) -> None:
    """Verify out-of-bounds entry offset/size raises CorruptArchiveError."""
    name_bytes = b"escape.bin\x00"
    idx = bytearray()
    idx += struct.pack("<i", len(name_bytes))
    idx += name_bytes
    idx += struct.pack("<IIIII", 0, 99999, 0, 0, 0)
    compressed_idx = zlib.compress(bytes(idx))

    header = bytearray(HEADER_SIZE)
    struct.pack_into("<iiII", header, 0, 3, 1, 0, len(compressed_idx))
    arc_path = tmp_path / "bad_bounds.pak"
    arc_path.write_bytes(bytes(header) + compressed_idx + b"tiny")

    with pytest.raises(CorruptArchiveError):
        garex.open_archive(arc_path, backend="native")


def test_magi_pak_corrupt_entry_zlib_raises(tmp_path: Path) -> None:
    """Verify corrupt zlib payload raises CorruptArchiveError on read."""
    arc_bytes = _build_magi_pak(
        3,
        [("broken.bin", b"A" * 64, True)],
        corrupt_payload={"broken.bin": b"\x78\x9c\xff\x00\xaa\xbb"},
    )
    arc_path = tmp_path / "corrupt_entry.pak"
    arc_path.write_bytes(arc_bytes)

    with garex.open_archive(arc_path, backend="native") as arc:
        with pytest.raises(CorruptArchiveError):
            arc.read("broken.bin")


def test_magi_pak_corrupt_count_raises(tmp_path: Path) -> None:
    """Verify excessive/invalid entry count in index raises CorruptArchiveError."""
    arc_bytes = _build_magi_pak(3, [("a.txt", b"hi", False)], count_override=0x7FFFFFFF)
    arc_path = tmp_path / "bad_count.pak"
    arc_path.write_bytes(arc_bytes)

    native = NativeBackend()
    assert native.probe(arc_path) is None
    fmt = get_native_format("PAK/MAGI")
    assert fmt is not None
    from garex.backends.native.binary import BinaryReader

    with BinaryReader.open_file(arc_path) as reader:
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(reader, arc_path)


def test_magi_pak_packed_same_size_edge_case(tmp_path: Path) -> None:
    """Verify packed entry whose compressed size equals unpacked size is still decompressed."""
    payload = b"XYZ"
    compressed = zlib.compress(payload)
    # Build manually so is_packed_flag=1, packed_size=len(compressed), unpacked_size=len(compressed)
    name_bytes = b"edge.bin\x00"
    idx = bytearray()
    idx += struct.pack("<i", len(name_bytes))
    idx += name_bytes
    idx += struct.pack("<IIIII", 0, len(compressed), 0, 1, len(compressed))
    comp_idx = zlib.compress(bytes(idx))

    header = bytearray(HEADER_SIZE)
    struct.pack_into("<iiII", header, 0, 3, 1, 0, len(comp_idx))
    arc_path = tmp_path / "edge.pak"
    arc_path.write_bytes(bytes(header) + comp_idx + compressed)

    with garex.open_archive(arc_path, backend="native") as arc:
        assert arc.read("edge.bin") == payload


@pytest.mark.bridge
def test_magi_pak_bridge_differential(tmp_path: Path) -> None:
    """Optional differential parity check against GARbro BridgeBackend."""
    from garex.backends.bridge import BridgeBackend
    from tools.difftest import difftest_archive

    arc_bytes = _build_magi_pak(
        3,
        [
            ("a.txt", b"Plain text entry\n" * 3, False),
            ("b.bin", b"Compressed MAGI payload!" * 20, True),
        ],
    )
    arc_path = tmp_path / "diff_v3.pak"
    arc_path.write_bytes(arc_bytes)

    bridge = BridgeBackend()
    b_info, _ = bridge.list_entries(arc_path)
    assert b_info.format == "PAK/MAGI"
    assert difftest_archive(arc_path, format_tag="PAK/MAGI") is True
