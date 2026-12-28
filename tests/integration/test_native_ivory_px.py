"""Integration and differential tests for pure-Python Ivory PX/IVORY audio archive decoder."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import Entry


def _build_ctrk(track_num: int, payload: bytes) -> bytes:
    """Build a single 'cTRK' chunk matching GARbro ArcPX.cs layout."""
    total_size = 12 + len(payload)
    return struct.pack("<4sIi", b"cTRK", total_size, track_num) + payload


def _build_px(chunks: list[bytes], *, trailing: bytes = b"", declared_size: int | None = None) -> bytes:
    """Build a synthetic Ivory 'fPX ' archive matching GARbro ArcPX.cs layout."""
    body = b"".join(chunks) + trailing
    total = 8 + len(body) if declared_size is None else declared_size
    return struct.pack("<4sI", b"fPX ", total) + body


class TestNativeIvoryPx:
    """Test suite for Ivory PX/IVORY native format decoder."""

    def test_format_registration(self):
        fmt = get_native_format("PX/IVORY")
        assert fmt is not None
        assert fmt.tag == "PX/IVORY"
        assert fmt.description == "Ivory audio archive"
        assert fmt.aliases == ()
        assert "px" in fmt.extensions
        assert fmt.kind == "archive"
        assert fmt.can_write is False

    def test_probe_invalid_signature_and_truncated(self, tmp_path: Path):
        fmt = get_native_format("PX/IVORY")
        assert fmt is not None

        bad_magic = tmp_path / "bad_magic.px"
        bad_magic.write_bytes(b"NOTX" + struct.pack("<I", 24) + _build_ctrk(1, b"abcd"))
        with BinaryReader.open_file(bad_magic) as reader:
            assert fmt.probe(reader) is False

        truncated = tmp_path / "truncated.px"
        truncated.write_bytes(b"fPX \x08\x00")
        with BinaryReader.open_file(truncated) as reader:
            assert fmt.probe(reader) is False

        bad_size = tmp_path / "bad_size.px"
        bad_size.write_bytes(_build_px([_build_ctrk(1, b"abcd")], declared_size=999))
        with BinaryReader.open_file(bad_size) as reader:
            assert fmt.probe(reader) is False

        no_ctrk = tmp_path / "no_ctrk.px"
        no_ctrk.write_bytes(_build_px([b"cBAD\x0c\x00\x00\x00\x01\x00\x00\x00"]))
        with BinaryReader.open_file(no_ctrk) as reader:
            assert fmt.probe(reader) is False

    def test_corrupt_header_and_bounds_raise(self, tmp_path: Path):
        fmt = get_native_format("PX/IVORY")
        assert fmt is not None

        # Truncated archive header
        short_hdr = tmp_path / "short.px"
        short_hdr.write_bytes(b"fPX ")
        with BinaryReader.open_file(short_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short_hdr)

        # Invalid magic
        bad_magic = tmp_path / "magic.px"
        bad_magic.write_bytes(struct.pack("<4sI", b"fSGX", 8))
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Mismatched declared total size
        mismatch = tmp_path / "mismatch.px"
        mismatch.write_bytes(_build_px([_build_ctrk(1, b"data")], declared_size=1234))
        with BinaryReader.open_file(mismatch) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, mismatch)

        # Truncated cTRK header (< 12 bytes remaining)
        trunc_chunk = tmp_path / "trunc_chunk.px"
        raw = b"cTRK\x0c\x00\x00\x00"
        trunc_chunk.write_bytes(struct.pack("<4sI", b"fPX ", 8 + len(raw)) + raw)
        with BinaryReader.open_file(trunc_chunk) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_chunk)

        # Zero-sized cTRK chunk
        zero_chunk = tmp_path / "zero_chunk.px"
        raw = struct.pack("<4sIi", b"cTRK", 0, 1)
        zero_chunk.write_bytes(struct.pack("<4sI", b"fPX ", 8 + len(raw)) + raw)
        with BinaryReader.open_file(zero_chunk) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, zero_chunk)

        # Undersized cTRK chunk (< 12 bytes)
        tiny_chunk = tmp_path / "tiny_chunk.px"
        raw = struct.pack("<4sIi", b"cTRK", 8, 1)
        tiny_chunk.write_bytes(struct.pack("<4sI", b"fPX ", 8 + len(raw)) + raw)
        with BinaryReader.open_file(tiny_chunk) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, tiny_chunk)

        # Out-of-bounds cTRK chunk extending past EOF
        oob_chunk = tmp_path / "oob_chunk.px"
        raw = struct.pack("<4sIi", b"cTRK", 2048, 1) + b"short"
        oob_chunk.write_bytes(struct.pack("<4sI", b"fPX ", 8 + len(raw)) + raw)
        with BinaryReader.open_file(oob_chunk) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_chunk)

        # Empty archive (no cTRK chunks)
        empty = tmp_path / "empty.px"
        empty.write_bytes(_build_px([]))
        with BinaryReader.open_file(empty) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty)

        # read_entry bounds checks
        valid = tmp_path / "valid.px"
        valid.write_bytes(_build_px([_build_ctrk(0, b"1234")]))
        with BinaryReader.open_file(valid) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, Entry(name="neg.trk", size=4, offset=-1, type="audio"))
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, Entry(name="oob.trk", size=100, offset=8, type="audio"))

    def test_synthetic_open_list_extract_and_cache(self, tmp_path: Path):
        chunk0 = _build_ctrk(0, b"PCM_TRACK_ZERO_" * 4)
        chunk1 = _build_ctrk(42, b"")
        chunk2 = _build_ctrk(-3, b"\x00\x01\x02\x03" * 8)
        chunk3 = _build_ctrk(12345, b"LONG_TRACK_NUM")
        trailing = b"cEND" + b"\xFF" * 6

        arc_path = tmp_path / "bgm.px"
        arc_path.write_bytes(_build_px([chunk0, chunk1, chunk2, chunk3], trailing=trailing))

        arc = garex.open_archive(arc_path, backend="native")
        assert arc.info.format == "PX/IVORY"
        assert arc.info.backend == "native"
        assert arc.info.count == 4

        entries = arc.entries()
        expected = [
            ("bgm#0000.trk", chunk0),
            ("bgm#0042.trk", chunk1),
            ("bgm#-0003.trk", chunk2),
            ("bgm#12345.trk", chunk3),
        ]
        assert [e.name for e in entries] == [name for name, _ in expected]
        assert all(e.type == "audio" for e in entries)
        assert [e.size for e in entries] == [len(data) for _, data in expected]

        out_dir = tmp_path / "extracted"
        arc.extract_all(out_dir)

        for name, expected_bytes in expected:
            assert (out_dir / name).read_bytes() == expected_bytes

        # Verify stateless reader.cache reuse
        fmt = get_native_format("PX/IVORY")
        assert fmt is not None
        with BinaryReader.open_file(arc_path) as reader:
            _, first = fmt.list_entries(reader, arc_path)
            _, second = fmt.list_entries(reader, arc_path)
            assert first is second

    def test_bridge_differential_parity(self, tmp_path: Path):
        chunk0 = _build_ctrk(1, b"RIFF_AUDIO_ONE_" * 4)
        chunk1 = _build_ctrk(12, bytes(range(64)))
        arc_path = tmp_path / "diff.px"
        arc_path.write_bytes(_build_px([chunk0, chunk1]))

        try:
            arc_bridge = garex.open_archive(arc_path, backend="bridge")
        except Exception:
            pytest.skip("GARbro bridge backend not available in this environment.")

        arc_native = garex.open_archive(arc_path, backend="native")
        native_entries = arc_native.entries()
        bridge_entries = arc_bridge.entries()
        assert len(native_entries) == len(bridge_entries)
        assert [e.name for e in native_entries] == [e.name for e in bridge_entries]

        out_native = tmp_path / "out_native"
        out_bridge = tmp_path / "out_bridge"
        arc_native.extract_all(out_native)
        arc_bridge.extract_all(out_bridge)

        for entry in native_entries:
            assert (out_native / entry.name).read_bytes() == (out_bridge / entry.name).read_bytes()
