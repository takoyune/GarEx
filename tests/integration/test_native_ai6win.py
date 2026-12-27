"""Integration and unit tests for pure-Python Silky AI6WIN (ARC/AI6WIN, .arc) decoder.

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Silky/ArcAi6Win.cs
"""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

_NAME_BUFFER_SIZE = 0x104
_ENTRY_RECORD_SIZE = _NAME_BUFFER_SIZE + 12


def _encrypt_name(name: str) -> bytes:
    """Encrypt a CP932 filename into a 0x104-byte AI6WIN index name buffer."""
    raw = name.encode("cp932")
    assert 0 < len(raw) <= _NAME_BUFFER_SIZE
    key = (len(raw) + 1) & 0xFF
    enc = bytearray(len(raw))
    for i, b in enumerate(raw):
        enc[i] = (b + key) & 0xFF
        key = (key - 1) & 0xFF
    return bytes(enc).ljust(_NAME_BUFFER_SIZE, b"\x00")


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


def _build_ai6win_archive(entries: list[tuple[str, bytes, bool]]) -> bytes:
    """Build a synthetic AI6WIN .arc archive.

    Each entry tuple is (name, plaintext_payload, pack_with_lzss).
    """
    count = len(entries)
    index_size = count * _ENTRY_RECORD_SIZE
    data_offset = 4 + index_size

    index_buf = bytearray()
    payload_buf = bytearray()
    cur_offset = data_offset

    for name, raw_data, packed in entries:
        stored = _lzss_compress_simple(raw_data) if packed else raw_data
        index_buf.extend(_encrypt_name(name))
        index_buf.extend(struct.pack(">III", len(stored), len(raw_data), cur_offset))
        payload_buf.extend(stored)
        cur_offset += len(stored)

    return struct.pack("<i", count) + bytes(index_buf) + bytes(payload_buf)


def _make_raw_index_archive(count: int, raw_records: bytes, payload: bytes = b"") -> bytes:
    return struct.pack("<i", count) + raw_records + payload


class TestNativeAi6Win:
    """Test suite for pure-Python ARC/AI6WIN native format handler."""

    def test_format_registered_and_aliases(self):
        fmt = get_native_format("ARC/AI6WIN")
        assert fmt is not None
        assert fmt.tag == "ARC/AI6WIN"
        assert get_native_format("AI6WIN") is fmt
        assert get_native_format("SILKY/AI6WIN") is fmt

    def test_probe_rejects_invalid_and_non_arc(self, tmp_path: Path):
        fmt = get_native_format("ARC/AI6WIN")
        assert fmt is not None

        # Empty / truncated
        assert fmt.probe(BinaryReader(b"", name="empty.arc")) is False
        assert fmt.probe(BinaryReader(b"\x01\x00", name="short.arc")) is False

        # Random / invalid count bytes
        assert fmt.probe(BinaryReader(b"\x00\x00\x00\x00" + b"\x00" * 300, name="zero.arc")) is False
        assert fmt.probe(BinaryReader(b"\xff\xff\xff\xff" + b"\x00" * 300, name="neg.arc")) is False
        assert fmt.probe(BinaryReader(struct.pack("<i", 0x50000) + b"\x00" * 300, name="huge.arc")) is False
        assert fmt.probe(BinaryReader(bytes(range(256)) * 4, name="noise.arc")) is False

        # Valid AI6WIN bytes saved with non-.arc extension should be rejected by probe()
        valid = _build_ai6win_archive([("test.txt", b"hello", False)])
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
        raw_payload = b"AI6WIN raw payload 0123456789ABCDEF"
        compressible = b"SILKY_AI6WIN_LZSS_PATTERN_" * 40
        subdir_payload = b"nested script data\nline 2\n"
        jp_payload = b"\x89PNG\r\n\x1a\nfake_png_data" * 5
        empty_payload = b""

        arc_bytes = _build_ai6win_archive(
            [
                ("raw.bin", raw_payload, False),
                ("packed.txt", compressible, True),
                ("sub/script.mes", subdir_payload, False),
                ("画像/テスト.png", jp_payload, True),
                ("empty.dat", empty_payload, False),
            ]
        )
        # Sanity check that the packed entry is genuinely smaller than raw
        assert len(_lzss_compress_simple(compressible)) < len(compressible)

        arc_path = tmp_path / "data.arc"
        arc_path.write_bytes(arc_bytes)

        arc = garex.open_archive(arc_path, backend="native")
        entries = arc.entries()
        assert arc.info.format == "ARC/AI6WIN"
        assert len(entries) == 5

        by_name = {e.name: e for e in entries}
        assert by_name["raw.bin"].packed_size is None
        assert by_name["raw.bin"].size == len(raw_payload)
        assert by_name["packed.txt"].packed_size is not None
        assert by_name["packed.txt"].size == len(compressible)
        assert by_name["packed.txt"].packed_size < by_name["packed.txt"].size
        assert by_name["sub/script.mes"].type == "script" or by_name["sub/script.mes"].type == "unknown"
        assert by_name["画像/テスト.png"].type == "image"
        assert by_name["empty.dat"].size == 0

        out_dir = tmp_path / "extracted"
        arc.extract_all(out_dir)

        assert (out_dir / "raw.bin").read_bytes() == raw_payload
        assert (out_dir / "packed.txt").read_bytes() == compressible
        assert (out_dir / "sub" / "script.mes").read_bytes() == subdir_payload
        assert (out_dir / "画像" / "テスト.png").read_bytes() == jp_payload
        assert (out_dir / "empty.dat").read_bytes() == empty_payload

    def test_corrupt_archives_raise_error(self, tmp_path: Path):
        fmt = get_native_format("ARC/AI6WIN")
        assert fmt is not None

        # 1. Entry count zero
        bad_count = tmp_path / "bad_count.arc"
        bad_count.write_bytes(struct.pack("<i", 0))
        with BinaryReader.open_file(bad_count) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_count)

        # 2. Truncated index table
        trunc_idx = tmp_path / "trunc_idx.arc"
        trunc_idx.write_bytes(struct.pack("<i", 2) + b"\x00" * 100)
        with BinaryReader.open_file(trunc_idx) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_idx)

        # 3. Zero-length name
        zero_name = tmp_path / "zero_name.arc"
        zero_name.write_bytes(
            _make_raw_index_archive(1, b"\x00" * _NAME_BUFFER_SIZE + struct.pack(">III", 4, 4, 4 + _ENTRY_RECORD_SIZE), b"ABCD")
        )
        with BinaryReader.open_file(zero_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, zero_name)

        # 4. Offset pointing inside index table
        bad_off = tmp_path / "bad_off.arc"
        bad_off.write_bytes(
            _make_raw_index_archive(1, _encrypt_name("a.bin") + struct.pack(">III", 4, 4, 4), b"ABCD")
        )
        with BinaryReader.open_file(bad_off) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_off)

        # 5. Entry extends beyond EOF
        oob = tmp_path / "oob.arc"
        oob.write_bytes(
            _make_raw_index_archive(
                1, _encrypt_name("a.bin") + struct.pack(">III", 100, 100, 4 + _ENTRY_RECORD_SIZE), b"ABCD"
            )
        )
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # 6. Invalid filename character after decryption ('*')
        bad_char = tmp_path / "bad_char.arc"
        bad_char.write_bytes(
            _make_raw_index_archive(
                1, _encrypt_name("bad*name.bin") + struct.pack(">III", 4, 4, 4 + _ENTRY_RECORD_SIZE), b"ABCD"
            )
        )
        with BinaryReader.open_file(bad_char) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_char)

        # 7. Unpacked size exceeds decompression bomb cap
        bomb = tmp_path / "bomb.arc"
        bomb.write_bytes(
            _make_raw_index_archive(
                1,
                _encrypt_name("bomb.bin") + struct.pack(">III", 4, 0x3FFFFFFF, 4 + _ENTRY_RECORD_SIZE),
                b"\xffAAA",
            )
        )
        with BinaryReader.open_file(bomb) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bomb)

    @pytest.mark.bridge
    def test_synthetic_differential_against_bridge(self, tmp_path: Path):
        raw_payload = b"Bridge diff raw payload"
        packed_payload = b"AI6WIN_DIFF_CHECK_" * 25
        arc_path = tmp_path / "diff.arc"
        arc_path.write_bytes(
            _build_ai6win_archive(
                [
                    ("raw.bin", raw_payload, False),
                    ("packed.bin", packed_payload, True),
                    ("sub/info.txt", b"nested content", False),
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
