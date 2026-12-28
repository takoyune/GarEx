"""Integration and differential tests for pure-Python Will Co. WIP/MULTI (.wip).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Will/ArcWIP.cs
"""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError


def _build_wip_archive(
    frames: list[tuple[bytes, bytes]],
    *,
    bpp: int = 24,
) -> bytes:
    """Build a synthetic WIP/MULTI archive.

    Each frame is ``(meta_20_bytes, raw_data_bytes)``.
    When ``bpp == 8``, ``raw_data_bytes`` is expected to contain the 0x400-byte palette
    followed by the frame data; the descriptor stores ``len(raw_data_bytes) - 0x400``.
    """
    header = b"WIPF" + struct.pack("<hh", len(frames), bpp)
    index_buf = bytearray()
    payload_buf = bytearray()
    palette_size = 0x400 if bpp == 8 else 0

    for meta, full_payload in frames:
        assert len(meta) == 0x14
        assert len(full_payload) >= palette_size
        raw_size = len(full_payload) - palette_size
        index_buf.extend(meta)
        index_buf.extend(struct.pack("<I", raw_size))
        payload_buf.extend(full_payload)

    return header + bytes(index_buf) + bytes(payload_buf)


def _make_meta(width: int, height: int, x: int = 0, y: int = 0, layer: int = 0) -> bytes:
    return struct.pack("<IIIII", width, height, x, y, layer)


class TestNativeWillWip:
    """Test suite for pure-Python WIP/MULTI native format handler."""

    def test_format_registered_without_aliases(self):
        fmt = get_native_format("WIP/MULTI")
        assert fmt is not None
        assert fmt.tag == "WIP/MULTI"
        assert fmt.extensions == ("wip",)
        assert fmt.aliases == ()
        assert fmt.can_write is False

    def test_probe_rejects_invalid_signature_and_counts(self):
        fmt = get_native_format("WIP/MULTI")
        assert fmt is not None

        # Empty / too small
        assert fmt.probe(BinaryReader(b"", name="empty.wip")) is False
        assert fmt.probe(BinaryReader(b"WIPF" + b"\x00" * 16, name="short.wip")) is False

        # Wrong magic signature
        bad_sig = b"XXXX" + struct.pack("<hh", 1, 24) + b"\x00" * 0x18 + b"DATA"
        assert fmt.probe(BinaryReader(bad_sig, name="bad_sig.wip")) is False

        # Zero / negative count
        zero_cnt = b"WIPF" + struct.pack("<hh", 0, 24) + b"\x00" * 0x20
        neg_cnt = b"WIPF" + struct.pack("<hh", -2, 24) + b"\x00" * 0x20
        assert fmt.probe(BinaryReader(zero_cnt, name="zero.wip")) is False
        assert fmt.probe(BinaryReader(neg_cnt, name="neg.wip")) is False

        # Random bytes
        assert fmt.probe(BinaryReader(bytes(range(256)), name="noise.wip")) is False

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path):
        fmt = get_native_format("WIP/MULTI")
        assert fmt is not None

        # 1. File shorter than 0x20
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(BinaryReader(b"WIPF\x01\x00\x18\x00", name="a.wip"), tmp_path / "a.wip")

        # 2. Invalid signature
        bad_sig = b"BAD!" + struct.pack("<hh", 1, 24) + b"\x00" * 0x18
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(BinaryReader(bad_sig, name="b.wip"), tmp_path / "b.wip")

        # 3. Frame table extends beyond EOF
        big_table = b"WIPF" + struct.pack("<hh", 10, 24) + b"\x00" * 0x18
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(BinaryReader(big_table, name="c.wip"), tmp_path / "c.wip")

        # 4. Frame payload extends beyond EOF (24-bpp)
        oob_24 = b"WIPF" + struct.pack("<hh", 1, 24) + _make_meta(8, 8) + struct.pack("<I", 100) + b"DATA"
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(BinaryReader(oob_24, name="d.wip"), tmp_path / "d.wip")

        # 5. Frame palette missing / truncated (8-bpp)
        oob_8 = b"WIPF" + struct.pack("<hh", 1, 8) + _make_meta(8, 8) + struct.pack("<I", 4) + b"\x01\x02\x03\x04"
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(BinaryReader(oob_8, name="e.wip"), tmp_path / "e.wip")

    def test_extract_multiframe_24bpp_and_prefix_headers(self, tmp_path: Path):
        meta0 = _make_meta(64, 48, 0, 0, 1)
        data0 = b"FRAME0_COMPRESSED_DATA_" * 3
        meta1 = _make_meta(32, 32, 10, 20, 2)
        data1 = b"\x00\x55\xaa\xffFRAME1"
        meta2 = _make_meta(16, 16, 4, 8, 3)
        data2 = b""

        arc_path = tmp_path / "sprite.wip"
        arc_path.write_bytes(_build_wip_archive([(meta0, data0), (meta1, data1), (meta2, data2)], bpp=24))

        fmt = get_native_format("WIP/MULTI")
        assert fmt is not None
        with BinaryReader.open_file(arc_path) as reader:
            assert fmt.probe(reader) is True

        arc = garex.open_archive(arc_path, backend="native")
        assert arc.info.format == "WIP/MULTI"
        assert arc.info.count == 3

        entries = arc.entries()
        assert [e.name for e in entries] == [
            "sprite#0000.wip",
            "sprite#0001.wip",
            "sprite#0002.wip",
        ]
        assert all(e.type == "image" for e in entries)
        assert all(e.is_packed for e in entries)
        assert entries[0].packed_size == len(data0)
        assert entries[0].size == len(data0) + 0x20

        out_dir = tmp_path / "out_24"
        arc.extract_all(out_dir)

        expected0 = b"WIPF" + struct.pack("<hh", 1, 24) + meta0 + struct.pack("<I", len(data0)) + data0
        expected1 = b"WIPF" + struct.pack("<hh", 1, 24) + meta1 + struct.pack("<I", len(data1)) + data1
        expected2 = b"WIPF" + struct.pack("<hh", 1, 24) + meta2 + struct.pack("<I", 0)
        assert (out_dir / "sprite#0000.wip").read_bytes() == expected0
        assert (out_dir / "sprite#0001.wip").read_bytes() == expected1
        assert (out_dir / "sprite#0002.wip").read_bytes() == expected2

    def test_extract_multiframe_8bpp_includes_palette(self, tmp_path: Path):
        meta0 = _make_meta(16, 16, 0, 0, 0)
        pal0 = bytes((i & 0xFF) for i in range(0x400))
        body0 = b"INDEXED_FRAME_0"

        meta1 = _make_meta(8, 8, 2, 2, 1)
        pal1 = bytes(((0xFF - i) & 0xFF) for i in range(0x400))
        body1 = b"INDEXED_FRAME_1_LONGER"

        arc_path = tmp_path / "palimg.wip"
        arc_path.write_bytes(
            _build_wip_archive([(meta0, pal0 + body0), (meta1, pal1 + body1)], bpp=8)
        )

        arc = garex.open_archive(arc_path, backend="native")
        entries = arc.entries()
        assert len(entries) == 2
        assert entries[0].packed_size == len(body0) + 0x400
        assert entries[0].size == len(body0) + 0x400 + 0x20
        assert entries[1].packed_size == len(body1) + 0x400
        assert entries[1].size == len(body1) + 0x400 + 0x20

        out_dir = tmp_path / "out_8"
        arc.extract_all(out_dir)

        exp0 = b"WIPF" + struct.pack("<hh", 1, 8) + meta0 + struct.pack("<I", len(body0)) + pal0 + body0
        exp1 = b"WIPF" + struct.pack("<hh", 1, 8) + meta1 + struct.pack("<I", len(body1)) + pal1 + body1
        assert (out_dir / "palimg#0000.wip").read_bytes() == exp0
        assert (out_dir / "palimg#0001.wip").read_bytes() == exp1

    def test_stateless_read_entry_without_prior_list(self, tmp_path: Path):
        meta0 = _make_meta(4, 4)
        data0 = b"STATELESS_PAYLOAD"
        arc_path = tmp_path / "single.wip"
        arc_bytes = _build_wip_archive([(meta0, data0)], bpp=24)
        arc_path.write_bytes(arc_bytes)

        fmt = get_native_format("WIP/MULTI")
        assert fmt is not None

        with BinaryReader(arc_bytes, name=str(arc_path)) as reader1:
            _, entries = fmt.list_entries(reader1, arc_path)

        # Fresh reader with empty cache must still decode correctly.
        with BinaryReader(arc_bytes, name=str(arc_path)) as reader2:
            assert reader2.cache == {}
            got = fmt.read_entry(reader2, entries[0])

        expected = b"WIPF" + struct.pack("<hh", 1, 24) + meta0 + struct.pack("<I", len(data0)) + data0
        assert got == expected

    @pytest.mark.bridge
    def test_differential_sha256_against_bridge(self, tmp_path: Path):
        meta0 = _make_meta(16, 16, 1, 2, 0)
        pal0 = bytes(((i * 3) & 0xFF) for i in range(0x400))
        body0 = b"BRIDGE_FRAME_0_DATA"
        meta1 = _make_meta(32, 24, 3, 4, 1)
        pal1 = bytes(((i * 7) & 0xFF) for i in range(0x400))
        body1 = b"BRIDGE_FRAME_1_PAYLOAD_\x00\xff"

        arc_path = tmp_path / "diff_wip.wip"
        arc_path.write_bytes(
            _build_wip_archive([(meta0, pal0 + body0), (meta1, pal1 + body1)], bpp=8)
        )

        arc_native = garex.open_archive(arc_path, backend="native")
        arc_bridge = garex.open_archive(arc_path, backend="bridge")

        native_entries = arc_native.entries()
        bridge_entries = arc_bridge.entries()
        assert len(native_entries) == len(bridge_entries)

        out_native = tmp_path / "out_native"
        out_bridge = tmp_path / "out_bridge"
        arc_native.extract_all(out_native)
        arc_bridge.extract_all(out_bridge)

        for entry in native_entries:
            h_native = hashlib.sha256((out_native / entry.name).read_bytes()).hexdigest()
            h_bridge = hashlib.sha256((out_bridge / entry.name).read_bytes()).hexdigest()
            assert h_native == h_bridge, f"SHA-256 mismatch for {entry.name}"
