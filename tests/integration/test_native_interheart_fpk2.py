"""Integration and differential tests for pure-Python Interheart FPK/2.00 archive decoder."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

_FPK2_MAGIC = b"FPK 2.00"
_HEADER_SIZE = 0x20
_ENTRY_SIZE = 0x20
_NAME_SIZE = 0x18


def _build_fpk2(
    entries: list[tuple[str, bytes]],
    *,
    reserved: bytes = b"\x00" * 20,
    encoding: str = "cp932",
) -> bytes:
    """Build a synthetic FPK/2.00 archive matching GARbro ArcFPK2.cs layout."""
    count = len(entries)
    header = struct.pack("<8s20si", _FPK2_MAGIC, reserved[:20].ljust(20, b"\x00"), count)
    data_offset = _HEADER_SIZE + count * _ENTRY_SIZE

    index_buf = bytearray()
    data_buf = bytearray()
    cursor = data_offset

    for name, payload in entries:
        raw_name = name.encode(encoding)
        if len(raw_name) > _NAME_SIZE:
            raise ValueError(f"Entry name too long: {name!r}")
        index_buf.extend(struct.pack("<II", cursor, len(payload)))
        index_buf.extend(raw_name.ljust(_NAME_SIZE, b"\x00"))
        data_buf.extend(payload)
        cursor += len(payload)

    return header + bytes(index_buf) + bytes(data_buf)


def _encode_zlc2_literals(payload: bytes) -> bytes:
    """Encode raw bytes into a valid ZLC2 stream using literal blocks only."""
    out = bytearray(b"ZLC2")
    out.extend(struct.pack("<I", len(payload)))
    for i in range(0, len(payload), 8):
        chunk = payload[i : i + 8]
        out.append(0x00)  # all 8 bits 0 -> literal bytes
        out.extend(chunk)
    return bytes(out)


def _encode_zlc2_with_backref(unpacked_len: int, body: bytes) -> bytes:
    """Wrap raw ZLC2 control/token bytes with the 8-byte ZLC2 header."""
    return b"ZLC2" + struct.pack("<I", unpacked_len) + body


class TestNativeInterheartFpk2:
    """Test suite for Interheart FPK/2.00 native format decoder."""

    def test_format_registration(self):
        fmt = get_native_format("FPK/2.00")
        assert fmt is not None
        assert fmt.tag == "FPK/2.00"
        assert fmt.description == "Interheart resource archive"
        assert fmt.aliases == ()
        assert fmt.can_write is False
        assert "fpk" in fmt.extensions

    def test_probe_invalid_signature_and_truncated(self, tmp_path: Path):
        fmt = get_native_format("FPK/2.00")
        assert fmt is not None

        # Too short
        too_short = tmp_path / "short.fpk"
        too_short.write_bytes(b"FPK 2.00")
        with BinaryReader.open_file(too_short) as reader:
            assert fmt.probe(reader) is False

        # Wrong first 4 bytes
        bad_magic = tmp_path / "bad_magic.fpk"
        bad_magic.write_bytes(b"NOT 2.00" + b"\x00" * 20 + struct.pack("<i", 1) + b"\x00" * 32)
        with BinaryReader.open_file(bad_magic) as reader:
            assert fmt.probe(reader) is False

        # Wrong version bytes (bytes 4..8)
        bad_ver = tmp_path / "bad_ver.fpk"
        bad_ver.write_bytes(b"FPK 1.00" + b"\x00" * 20 + struct.pack("<i", 1) + b"\x00" * 32)
        with BinaryReader.open_file(bad_ver) as reader:
            assert fmt.probe(reader) is False

        # Valid header, invalid count
        bad_count = tmp_path / "bad_count.fpk"
        bad_count.write_bytes(_FPK2_MAGIC + b"\x00" * 20 + struct.pack("<i", 0))
        with BinaryReader.open_file(bad_count) as reader:
            assert fmt.probe(reader) is False

        # Valid header, truncated index table
        trunc_index = tmp_path / "trunc_index.fpk"
        trunc_index.write_bytes(_FPK2_MAGIC + b"\x00" * 20 + struct.pack("<i", 5) + b"\x00" * 32)
        with BinaryReader.open_file(trunc_index) as reader:
            assert fmt.probe(reader) is False

    def test_corrupt_header_and_bounds_raise(self, tmp_path: Path):
        fmt = get_native_format("FPK/2.00")
        assert fmt is not None

        # Truncated header
        trunc_hdr = tmp_path / "trunc_hdr.fpk"
        trunc_hdr.write_bytes(b"FPK 2.00\x00\x00")
        with BinaryReader.open_file(trunc_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_hdr)

        # Invalid signature
        bad_sig = tmp_path / "bad_sig.fpk"
        bad_sig.write_bytes(b"BAD 2.00" + b"\x00" * 20 + struct.pack("<i", 1) + b"\x00" * 32)
        with BinaryReader.open_file(bad_sig) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_sig)

        # Invalid count = 0
        zero_count = tmp_path / "zero.fpk"
        zero_count.write_bytes(_FPK2_MAGIC + b"\x00" * 20 + struct.pack("<i", 0))
        with BinaryReader.open_file(zero_count) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, zero_count)

        # Invalid negative count
        neg_count = tmp_path / "neg.fpk"
        neg_count.write_bytes(_FPK2_MAGIC + b"\x00" * 20 + struct.pack("<i", -3))
        with BinaryReader.open_file(neg_count) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, neg_count)

        # Index extends past EOF
        bad_idx = tmp_path / "bad_idx.fpk"
        bad_idx.write_bytes(_FPK2_MAGIC + b"\x00" * 20 + struct.pack("<i", 4) + b"\x00" * 32)
        with BinaryReader.open_file(bad_idx) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_idx)

        # Entry offset + size extends beyond EOF
        oob_entry = tmp_path / "oob_entry.fpk"
        header = _FPK2_MAGIC + b"\x00" * 20 + struct.pack("<i", 1)
        record = struct.pack("<II", 0x40, 1024) + b"a.bin".ljust(_NAME_SIZE, b"\x00")
        oob_entry.write_bytes(header + record + b"short")
        with BinaryReader.open_file(oob_entry) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_entry)

        # Entry offset overflows uint32 range past EOF
        huge_off = tmp_path / "huge_off.fpk"
        record_huge = struct.pack("<II", 0xFFFFFFF0, 0x20) + b"b.bin".ljust(_NAME_SIZE, b"\x00")
        huge_off.write_bytes(header + record_huge)
        with BinaryReader.open_file(huge_off) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, huge_off)

    def test_synthetic_open_list_and_extract(self, tmp_path: Path):
        sample_entries = [
            ("bg01.bmp", b"BM" + bytes(range(30))),
            ("bgm01.ogg", b"OggS" + b"\x00\x02" + b"AUDIO" * 4),
            ("script.scr", b"SCR_PAYLOAD_123456"),
            ("empty.bin", b""),
            ("/ignored.dat", b"SHOULD_BE_SKIPPED"),
        ]
        arc_path = tmp_path / "sample.fpk"
        arc_path.write_bytes(_build_fpk2(sample_entries))

        arc = garex.open_archive(arc_path, backend="native")
        assert arc.info.format == "FPK/2.00"
        assert arc.info.backend == "native"
        assert arc.info.count == 4

        entries = arc.entries()
        assert [e.name for e in entries] == ["bg01.bmp", "bgm01.ogg", "script.scr", "empty.bin"]
        assert entries[0].type == "image"
        assert entries[1].type == "audio"
        assert entries[2].type == "script"
        assert entries[3].size == 0

        out_dir = tmp_path / "extracted"
        arc.extract_all(out_dir)

        for name, expected in sample_entries[:4]:
            assert (out_dir / name).read_bytes() == expected
        assert not (out_dir / "ignored.dat").exists()

    def test_zlc2_decompression_and_nested(self, tmp_path: Path):
        plain = b"ABCDEFGH" * 4
        # Single-layer ZLC2 using literal + overlapping backref:
        # ctl = 0b0000_0001 (7 literals? no, 1 literal + 1 backref with mask 0x40)
        # Let's emit 4 literals (A, B, C, D) then backref offset=4, count=28 (two backrefs)
        # Simpler: ctl = 0b0000_1000 -> bits 0..3 literals (A,B,C,D), bit 4 (0x08) backref
        # With offset=4, count=12 => nibble 9 + 3 = 12 => second byte = 0x09 (since offset high nibble 0)
        zlc2_backref = _encode_zlc2_with_backref(
            16,
            bytes([0x08, ord("A"), ord("B"), ord("C"), ord("D"), 4, 0x09]),
        )
        # Nested ZLC2 (outer wraps inner)
        inner_zlc2 = _encode_zlc2_literals(plain)
        outer_zlc2 = _encode_zlc2_literals(inner_zlc2)

        arc_path = tmp_path / "zlc2.fpk"
        arc_path.write_bytes(
            _build_fpk2(
                [
                    ("backref.txt", zlc2_backref),
                    ("nested.bin", outer_zlc2),
                ]
            )
        )

        arc = garex.open_archive(arc_path, backend="native")
        out_dir = tmp_path / "out_zlc2"
        arc.extract_all(out_dir)
        assert (out_dir / "backref.txt").read_bytes() == b"ABCD" * 4
        assert (out_dir / "nested.bin").read_bytes() == plain

    def test_zlc2_corrupt_backref_raises(self, tmp_path: Path):
        # Backref pointing before start of output buffer (offset=10 when dst=1)
        bad_zlc2 = _encode_zlc2_with_backref(
            8,
            bytes([0x40, ord("X"), 10, 0x00]),
        )
        arc_path = tmp_path / "bad_zlc2.fpk"
        arc_path.write_bytes(_build_fpk2([("bad.bin", bad_zlc2)]))

        arc = garex.open_archive(arc_path, backend="native")
        with pytest.raises(CorruptArchiveError):
            arc.extract_all(tmp_path / "out_bad")

    def test_bridge_differential_parity(self, tmp_path: Path):
        sample_entries = [
            ("bg01.bmp", b"BM" + bytes(range(64))),
            ("voice.ogg", b"OggS" + b"VOICE_DATA_" * 4),
            ("packed.txt", _encode_zlc2_literals(b"INTERHEART_FPK2_ZLC2_DATA")),
            ("/skip.bin", b"SKIPPED"),
        ]
        arc_path = tmp_path / "diff.fpk"
        arc_path.write_bytes(_build_fpk2(sample_entries))

        try:
            arc_bridge = garex.open_archive(arc_path, backend="bridge")
        except Exception:
            pytest.skip("GARbro bridge backend not available in this environment.")

        arc_native = garex.open_archive(arc_path, backend="native")
        native_entries = arc_native.entries()
        bridge_entries = arc_bridge.entries()
        assert [e.name for e in native_entries] == [e.name for e in bridge_entries]

        out_native = tmp_path / "out_native"
        out_bridge = tmp_path / "out_bridge"
        arc_native.extract_all(out_native)
        arc_bridge.extract_all(out_bridge)

        for entry in native_entries:
            assert (out_native / entry.name).read_bytes() == (out_bridge / entry.name).read_bytes()
