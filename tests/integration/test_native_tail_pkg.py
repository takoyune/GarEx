"""Integration and hardening tests for pure-Python PKG/ARCHIVE decoder."""

from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

PKG_MAGIC = b"PKG "
PREN_MAGIC = b"PREN"
RP_MAGIC = b"RP\x00\x00"
CFP0_MAGIC = b"CFP0"
HP_MAGIC = b"HP\x00\x00"


def _build_pkg(payloads: list[bytes]) -> bytes:
    """Build a valid synthetic PKG/ARCHIVE container."""
    count = len(payloads)
    data_start = 8 + count * 8
    header = struct.pack("<4si", PKG_MAGIC, count)
    index = bytearray()
    body = bytearray()
    cursor = data_start
    for data in payloads:
        index.extend(struct.pack("<II", cursor, len(data)))
        body.extend(data)
        cursor += len(data)
    return bytes(header + index + body)


def _encode_pren(data: bytes, *, rle_code: int = 0xFE, magic: bytes = PREN_MAGIC) -> bytes:
    """Encode bytes using Tail CAF/PKG PREN/RP RLE scheme."""
    stream = bytearray()
    i = 0
    n = len(data)
    while i < n:
        b = data[i]
        run = 1
        while i + run < n and data[i + run] == b and run < 255:
            run += 1
        if run > 2:
            stream.extend((rle_code, run, b))
            i += run
        elif b == rle_code:
            stream.extend((rle_code, run))
            i += run
        else:
            stream.append(b)
            i += 1
    return struct.pack("<4siiB3s", magic, 0, n, rle_code, b"\x00\x00\x00") + bytes(stream)


def _build_hp_sample(symbols: list[int]) -> tuple[bytes, bytes]:
    """Build a minimal 2-symbol Huffman HP stream encoding symbols from {0x41, 0x42}."""
    # Tree: root=0x100 -> left=0x41 ('A'), right=0x42 ('B')
    # Leaves marked with [-1, -1]
    nodes = [
        (0x100, 0x41, 0x42),
        (0x41, -1, -1),
        (0x42, -1, -1),
    ]
    # ArcCAF loop count: node_count + root_token - 0xFF == len(nodes)
    root_token = 0x100
    node_count = len(nodes) - (root_token - 0xFF)
    bits_out = bytearray()
    cur = 0
    bit_pos = 0
    for s in symbols:
        bit = 0 if s == 0x41 else 1
        cur = (cur << 1) | bit
        bit_pos += 1
        if bit_pos == 8:
            bits_out.append(cur)
            cur = 0
            bit_pos = 0
    if bit_pos:
        bits_out.append(cur << (8 - bit_pos))
    header = struct.pack("<4siiiii", HP_MAGIC, 0, len(symbols), root_token, node_count, len(symbols))
    tree_bytes = b"".join(struct.pack("<iii", n, l, r) for n, l, r in nodes)
    return header + tree_bytes + bytes(bits_out), bytes(symbols)


class TestNativeTailPkg:
    """Test suite for Archive PKG/ARCHIVE native format."""

    def test_registry_and_metadata(self) -> None:
        fmt = get_native_format("PKG/ARCHIVE")
        assert fmt is not None
        assert fmt.tag == "PKG/ARCHIVE"
        assert fmt.can_write is False
        assert fmt.aliases == ()

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("PKG/ARCHIVE")
        assert fmt is not None
        backend = NativeBackend()

        # Random bytes
        rand_file = tmp_path / "random.pkg"
        rand_file.write_bytes(os.urandom(128))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(rand_file) is None

        # Wrong magic
        wrong = tmp_path / "wrong.pkg"
        wrong.write_bytes(struct.pack("<4siII", b"PK\x03\x04", 1, 16, 4) + b"test")
        with BinaryReader.open_file(wrong) as reader:
            assert not fmt.probe(reader)

        # Truncated header
        tiny = tmp_path / "tiny.pkg"
        tiny.write_bytes(PKG_MAGIC + b"\x01\x00")
        with BinaryReader.open_file(tiny) as reader:
            assert not fmt.probe(reader)

        # Zero / negative / insane count
        for bad_count in (0, -1, 0x40000):
            bad = tmp_path / f"count_{bad_count}.pkg"
            bad.write_bytes(struct.pack("<4si", PKG_MAGIC, bad_count))
            with BinaryReader.open_file(bad) as reader:
                assert not fmt.probe(reader)

        # Truncated index
        trunc_idx = tmp_path / "trunc_idx.pkg"
        trunc_idx.write_bytes(struct.pack("<4si", PKG_MAGIC, 2) + struct.pack("<II", 24, 0))
        with BinaryReader.open_file(trunc_idx) as reader:
            assert not fmt.probe(reader)

        # Payload overlaps index
        ovl = tmp_path / "ovl.pkg"
        ovl.write_bytes(struct.pack("<4siII", PKG_MAGIC, 1, 4, 4) + b"data")
        with BinaryReader.open_file(ovl) as reader:
            assert not fmt.probe(reader)

    def test_open_list_read_raw_and_cg_type(self, tmp_path: Path) -> None:
        p0 = b"\x89PNG\r\n\x1a\n" + b"image-bytes"
        p1 = b"RIFF\x10\x00\x00\x00WAVEfmt "
        p2 = b""
        arc_path = tmp_path / "cg.pkg"
        arc_path.write_bytes(_build_pkg([p0, p1, p2]))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "PKG/ARCHIVE"
            entries = arc.entries()
            assert [e.name for e in entries] == ["cg#0000", "cg#0001", "cg#0002"]
            assert [e.size for e in entries] == [len(p0), len(p1), 0]
            assert all(e.type == "image" for e in entries)
            assert arc.read("cg#0000") == p0
            assert arc.read("cg#0001") == p1
            assert arc.read("cg#0002") == p2

    def test_caf_compression_pren_rp_cfp0_hp_and_layered(self, tmp_path: Path) -> None:
        raw_pren = b"AAAAABBBBBCCCC" + bytes([0xFE, 0xFE]) + b"XYZ"
        pren_packed = _encode_pren(raw_pren, rle_code=0xFE, magic=PREN_MAGIC)
        rp_packed = _encode_pren(raw_pren, rle_code=0xFE, magic=RP_MAGIC)

        # CFP0 combining cmd 0 (literal), 2 (rle byte), 1 (literal int32), 3 (rle int32), 6 (lz), 15 (eof)
        raw_cfp0 = b"Hello" + (b"Z" * 10) + b"World!" + (b"Q" * 5) + b"Hello" + (b"Z" * 4)
        cfp0_stream = bytearray()
        cfp0_stream.extend(b"\x00\x05Hello")
        cfp0_stream.extend(b"\x02\x0aZ")
        cfp0_stream.extend(struct.pack("<Bi", 1, 6) + b"World!")
        cfp0_stream.extend(struct.pack("<BiB", 3, 5, ord("Q")))
        # At dst=26, copy 9 bytes from offset 26 -> "HelloZZZZ"
        cfp0_stream.extend(struct.pack("<BHH", 6, 26, 9))
        cfp0_stream.append(15)
        cfp0_packed = struct.pack("<4sii", CFP0_MAGIC, 0, len(raw_cfp0)) + bytes(cfp0_stream)

        hp_packed, raw_hp = _build_hp_sample([0x41, 0x42, 0x41, 0x41, 0x42, 0x42, 0x42, 0x41, 0x42])

        # Layered: PREN wrapping CFP0
        layered_packed = _encode_pren(cfp0_packed, rle_code=0xFD, magic=PREN_MAGIC)

        arc_path = tmp_path / "data.pkg"
        arc_path.write_bytes(_build_pkg([pren_packed, rp_packed, cfp0_packed, hp_packed, layered_packed]))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.read("data#0000") == raw_pren
            assert arc.read("data#0001") == raw_pren
            assert arc.read("data#0002") == raw_cfp0
            assert arc.read("data#0003") == raw_hp
            assert arc.read("data#0004") == raw_cfp0

    def test_corrupt_bounds_and_streams_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("PKG/ARCHIVE")
        assert fmt is not None

        # Out of bounds payload
        oob = tmp_path / "oob.pkg"
        oob.write_bytes(struct.pack("<4siII", PKG_MAGIC, 1, 16, 100) + b"tiny")
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # Payload overlapping index table
        ovl = tmp_path / "ovl.pkg"
        ovl.write_bytes(struct.pack("<4siII", PKG_MAGIC, 1, 8, 4) + b"abcd")
        with BinaryReader.open_file(ovl) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, ovl)

        # Corrupt CFP0 unknown command
        bad_cfp0 = struct.pack("<4siiB", CFP0_MAGIC, 0, 10, 99)
        arc_bad_cfp0 = tmp_path / "bad_cfp0.pkg"
        arc_bad_cfp0.write_bytes(_build_pkg([bad_cfp0]))
        with garex.open_archive(arc_bad_cfp0, backend="native") as arc:
            with pytest.raises(CorruptArchiveError):
                arc.read("bad_cfp0#0000")

        # Corrupt PREN overflowing output buffer
        bad_pren = struct.pack("<4siiB3sBB", PREN_MAGIC, 0, 4, 0xFE, b"\x00\x00\x00", 0xFE, 10)
        arc_bad_pren = tmp_path / "bad_pren.pkg"
        arc_bad_pren.write_bytes(_build_pkg([bad_pren]))
        with garex.open_archive(arc_bad_pren, backend="native") as arc:
            with pytest.raises(CorruptArchiveError):
                arc.read("bad_pren#0000")

        # Corrupt HP negative node count
        bad_hp = struct.pack("<4siiiii", HP_MAGIC, 0, 4, 0x100, -5, 4)
        arc_bad_hp = tmp_path / "bad_hp.pkg"
        arc_bad_hp.write_bytes(_build_pkg([bad_hp]))
        with garex.open_archive(arc_bad_hp, backend="native") as arc:
            with pytest.raises(CorruptArchiveError):
                arc.read("bad_hp#0000")

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        raw = b"Tail PKG bridge parity payload!" * 4
        arc_path = tmp_path / "parity.pkg"
        arc_path.write_bytes(_build_pkg([raw, _encode_pren(raw)]))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "PKG/ARCHIVE"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert be.size == ne.size
                assert bridge_arc.read(be.name) == native_data[ne.name]
