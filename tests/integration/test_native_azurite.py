"""Integration and unit tests for pure-Python Silky AZURITE (ARC/AZURITE, .arc) decoder.

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Silky/ArcAzurite.cs
"""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError


def _encrypt_name(name: str) -> bytes:
    """Encrypt a CP932 filename using decreasing-byte subtraction (inverse of AZURITE add)."""
    raw = name.encode("cp932")
    assert 0 < len(raw) <= 0xFF
    key = len(raw) & 0xFF
    enc = bytearray(len(raw))
    for i, b in enumerate(raw):
        enc[i] = (b - key) & 0xFF
        key = (key - 1) & 0xFF
    return bytes([len(raw)]) + bytes(enc)


def _lzss_compress_simple(data: bytes) -> bytes:
    """Simple Okumura 1989 LZSS encoder (0x1000 ring, init 0xFEE, fill 0) for tests."""
    frame_size = 0x1000
    frame_mask = frame_size - 1
    frame = bytearray(frame_size)
    frame_pos = 0xFEE

    out = bytearray()
    pos = 0
    n = len(data)
    while pos < n:
        ctl_idx = len(out)
        out.append(0)
        ctl = 0
        for bit_idx in range(8):
            if pos >= n:
                break
            best_len = 0
            best_off = 0
            max_match = min(18, n - pos)
            if max_match >= 3:
                for back in range(1, min(frame_size, 256) + 1):
                    start = (frame_pos - back) & frame_mask
                    match_len = 0
                    while match_len < max_match:
                        if frame[(start + match_len) & frame_mask] == data[pos + match_len]:
                            match_len += 1
                        else:
                            break
                    if match_len > best_len:
                        best_len = match_len
                        best_off = start
                        if best_len == max_match:
                            break
            if best_len >= 3:
                lo = best_off & 0xFF
                hi = ((best_off >> 4) & 0xF0) | ((best_len - 3) & 0x0F)
                out.append(lo)
                out.append(hi)
                for _ in range(best_len):
                    frame[frame_pos] = data[pos]
                    frame_pos = (frame_pos + 1) & frame_mask
                    pos += 1
            else:
                b = data[pos]
                ctl |= 1 << bit_idx
                out.append(b)
                frame[frame_pos] = b
                frame_pos = (frame_pos + 1) & frame_mask
                pos += 1
        out[ctl_idx] = ctl
    return bytes(out)


def _build_azurite_archive(entries: list[tuple[str, bytes, bool]]) -> bytes:
    """Build a synthetic AZURITE .arc archive.

    Each entry tuple is (name, plaintext_payload, pack_with_lzss).
    """
    encoded_names = [_encrypt_name(name) for name, _, _ in entries]
    index_size = sum(len(n) + 12 for n in encoded_names)
    data_start = 4 + index_size

    index_buf = bytearray()
    payload_buf = bytearray()
    cur_offset = data_start

    for enc_name, (_, raw_data, packed) in zip(encoded_names, entries, strict=True):
        stored = _lzss_compress_simple(raw_data) if packed else raw_data
        index_buf.extend(enc_name)
        index_buf.extend(struct.pack(">III", len(stored), len(raw_data), cur_offset))
        payload_buf.extend(stored)
        cur_offset += len(stored)

    return struct.pack("<I", index_size) + bytes(index_buf) + bytes(payload_buf)


def _build_ai6win_like_archive(name: str, payload: bytes) -> bytes:
    """Build a minimal AI6WIN archive to verify AZURITE probe does not collide."""
    raw = name.encode("cp932")
    key = (len(raw) + 1) & 0xFF
    enc = bytearray(len(raw))
    for i, b in enumerate(raw):
        enc[i] = (b + key) & 0xFF
        key = (key - 1) & 0xFF
    name_buf = bytes(enc).ljust(0x104, b"\x00")
    offset = 4 + 0x104 + 12
    tail = struct.pack(">III", len(payload), len(payload), offset)
    return struct.pack("<i", 1) + name_buf + tail + payload


class TestNativeAzurite:
    """Test suite for pure-Python ARC/AZURITE native format handler."""

    def test_format_registered_and_aliases(self):
        fmt = get_native_format("ARC/AZURITE")
        assert fmt is not None
        assert fmt.tag == "ARC/AZURITE"
        assert get_native_format("AZURITE") is fmt
        assert get_native_format("SILKY/AZURITE") is fmt

    def test_probe_rejects_invalid_non_arc_and_ai6win(self, tmp_path: Path):
        fmt = get_native_format("ARC/AZURITE")
        assert fmt is not None

        # Empty / truncated
        assert fmt.probe(BinaryReader(b"", name="empty.arc")) is False
        assert fmt.probe(BinaryReader(b"\x10\x00", name="short.arc")) is False

        # Invalid index_size / zero first byte / noise
        assert fmt.probe(BinaryReader(struct.pack("<I", 0) + b"\x00" * 32, name="zero.arc")) is False
        assert fmt.probe(BinaryReader(struct.pack("<I", 9) + b"\x01" * 32, name="tiny.arc")) is False
        assert fmt.probe(BinaryReader(struct.pack("<I", 20) + b"\x00" * 40, name="zname.arc")) is False
        assert fmt.probe(BinaryReader(struct.pack("<I", 0x50000) + b"\x04abcd", name="huge.arc")) is False
        assert fmt.probe(BinaryReader(bytes(range(256)) * 2, name="noise.arc")) is False

        # AI6WIN archive must not match AZURITE
        ai6win_bytes = _build_ai6win_like_archive("hello.txt", b"ai6win payload")
        assert fmt.probe(BinaryReader(ai6win_bytes, name="ai6win.arc")) is False

        # Valid AZURITE bytes saved with non-.arc extension should be rejected
        valid = _build_azurite_archive([("test.txt", b"hello", False)])
        wrong_ext = tmp_path / "valid_but_wrong.bin"
        wrong_ext.write_bytes(valid)
        with BinaryReader.open_file(wrong_ext) as reader:
            assert fmt.probe(reader) is False

        # Same bytes with .arc extension should probe True
        good_ext = tmp_path / "valid.arc"
        good_ext.write_bytes(valid)
        with BinaryReader.open_file(good_ext) as reader:
            assert fmt.probe(reader) is True

    def test_open_list_read_synthetic_archive(self, tmp_path: Path):
        raw_payload = b"AZURITE raw payload 0123456789ABCDEF"
        compressible = b"SILKY_AZURITE_LZSS_PATTERN_" * 40
        jp_payload = b"\x89PNG\r\n\x1a\nfake_png_data" * 5
        empty_payload = b""

        arc_bytes = _build_azurite_archive(
            [
                ("raw.bin", raw_payload, False),
                ("packed.txt", compressible, True),
                ("テスト画像.png", jp_payload, True),
                ("empty.dat", empty_payload, False),
            ]
        )
        assert len(_lzss_compress_simple(compressible)) < len(compressible)

        arc_path = tmp_path / "data.arc"
        arc_path.write_bytes(arc_bytes)

        arc = garex.open_archive(arc_path, backend="native")
        entries = arc.entries()
        assert arc.info.format == "ARC/AZURITE"
        assert len(entries) == 4

        by_name = {e.name: e for e in entries}
        assert by_name["raw.bin"].packed_size is None
        assert by_name["raw.bin"].size == len(raw_payload)
        assert by_name["packed.txt"].packed_size is not None
        assert by_name["packed.txt"].size == len(compressible)
        assert by_name["packed.txt"].packed_size < by_name["packed.txt"].size
        assert by_name["テスト画像.png"].type == "image"
        assert by_name["empty.dat"].size == 0

        out_dir = tmp_path / "extracted"
        arc.extract_all(out_dir)

        assert (out_dir / "raw.bin").read_bytes() == raw_payload
        assert (out_dir / "packed.txt").read_bytes() == compressible
        assert (out_dir / "テスト画像.png").read_bytes() == jp_payload
        assert (out_dir / "empty.dat").read_bytes() == empty_payload

    def test_corrupt_archives_raise_error(self, tmp_path: Path):
        fmt = get_native_format("ARC/AZURITE")
        assert fmt is not None

        # 1. index_size too small (< 10)
        small = tmp_path / "small.arc"
        small.write_bytes(struct.pack("<I", 8) + b"\x01" * 20)
        with BinaryReader.open_file(small) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, small)

        # 2. index_size >= file_size - 4
        big_idx = tmp_path / "big_idx.arc"
        big_idx.write_bytes(struct.pack("<I", 100) + b"\x01" * 20)
        with BinaryReader.open_file(big_idx) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, big_idx)

        # 3. Zero name_length in index
        zero_name = tmp_path / "zero_name.arc"
        idx = b"\x00" + struct.pack(">III", 4, 4, 4 + 13)
        zero_name.write_bytes(struct.pack("<I", len(idx)) + idx + b"ABCD")
        with BinaryReader.open_file(zero_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, zero_name)

        # 4. Offset pointing inside index table
        bad_off = tmp_path / "bad_off.arc"
        enc = _encrypt_name("a.bin")
        idx = enc + struct.pack(">III", 4, 4, 4)
        bad_off.write_bytes(struct.pack("<I", len(idx)) + idx + b"ABCD")
        with BinaryReader.open_file(bad_off) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_off)

        # 5. Entry extends beyond EOF
        oob = tmp_path / "oob.arc"
        idx = enc + struct.pack(">III", 100, 100, 4 + len(enc) + 12)
        oob.write_bytes(struct.pack("<I", len(idx)) + idx + b"ABCD")
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # 6. Truncated record inside index
        trunc_rec = tmp_path / "trunc_rec.arc"
        idx = enc + b"\x00\x00\x00\x04"  # missing unpacked_size and offset
        trunc_rec.write_bytes(struct.pack("<I", len(idx)) + idx + b"ABCD" * 4)
        with BinaryReader.open_file(trunc_rec) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_rec)

        # 7. Unpacked size exceeds decompression bomb cap
        bomb = tmp_path / "bomb.arc"
        enc_bomb = _encrypt_name("bomb.bin")
        idx = enc_bomb + struct.pack(">III", 4, 0x3FFFFFFF, 4 + len(enc_bomb) + 12)
        bomb.write_bytes(struct.pack("<I", len(idx)) + idx + b"\xffAAA")
        with BinaryReader.open_file(bomb) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bomb)

    @pytest.mark.bridge
    def test_synthetic_differential_against_bridge(self, tmp_path: Path):
        raw_payload = b"Bridge diff raw payload"
        packed_payload = b"AZURITE_DIFF_CHECK_" * 25
        arc_path = tmp_path / "diff.arc"
        arc_path.write_bytes(
            _build_azurite_archive(
                [
                    ("raw.bin", raw_payload, False),
                    ("packed.bin", packed_payload, True),
                    ("info.txt", b"simple content", False),
                ]
            )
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
            assert (out_native / entry.name).read_bytes() == (out_bridge / entry.name).read_bytes()
