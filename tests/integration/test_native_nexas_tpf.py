"""Integration and differential tests for pure-Python Nexas/Giga TPF archive decoder."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader, DEFAULT_MAX_DECOMPRESS_SIZE
from garex.errors import CorruptArchiveError


def _lzss_encode_literals(data: bytes) -> bytes:
    """Encode raw bytes as a valid Okumura 1989 LZSS stream using literal tokens."""
    out = bytearray()
    for i in range(0, len(data), 8):
        chunk = data[i : i + 8]
        out.append((1 << len(chunk)) - 1)
        out.extend(chunk)
    return bytes(out)


class _MsbBitWriter:
    """MSB-first bit writer matching GARbro HuffmanStream bit order."""

    def __init__(self) -> None:
        self._buf = bytearray()
        self._cur = 0
        self._nbits = 0

    def write_bits(self, value: int, count: int) -> None:
        for shift in range(count - 1, -1, -1):
            bit = (value >> shift) & 1
            self._cur = (self._cur << 1) | bit
            self._nbits += 1
            if self._nbits == 8:
                self._buf.append(self._cur)
                self._cur = 0
                self._nbits = 0

    def finish(self) -> bytes:
        if self._nbits > 0:
            self._buf.append(self._cur << (8 - self._nbits))
            self._cur = 0
            self._nbits = 0
        return bytes(self._buf)


def _huffman_encode(data: bytes) -> bytes:
    """Encode bytes using the dynamic pre-order MSB Huffman format used by TPF."""
    if not data:
        return b""

    counts: dict[int, int] = {}
    for b in data:
        counts[b] = counts.get(b, 0) + 1

    # Build tree nodes: (freq, order, symbol_or_None, left, right)
    nodes: list[tuple[int, int, int | None, object, object]] = []
    order = 0
    for sym, freq in sorted(counts.items()):
        nodes.append((freq, order, sym, None, None))
        order += 1

    while len(nodes) > 1:
        nodes.sort(key=lambda n: (n[0], n[1]))
        left = nodes.pop(0)
        right = nodes.pop(0)
        nodes.append((left[0] + right[0], order, None, left, right))
        order += 1

    root = nodes[0]
    codes: dict[int, tuple[int, int]] = {}
    bw = _MsbBitWriter()

    def _emit_tree(node: tuple[int, int, int | None, object, object], code: int, depth: int) -> None:
        sym = node[2]
        if sym is not None:
            bw.write_bits(0, 1)
            bw.write_bits(sym, 8)
            codes[sym] = (code, depth)
        else:
            bw.write_bits(1, 1)
            _emit_tree(node[3], code << 1, depth + 1)  # type: ignore[arg-type]
            _emit_tree(node[4], (code << 1) | 1, depth + 1)  # type: ignore[arg-type]

    _emit_tree(root, 0, 0)
    for b in data:
        code, depth = codes[b]
        if depth > 0:
            bw.write_bits(code, depth)
    return bw.finish()


def _build_tpf(
    entries: list[tuple[str, int, bytes, int, int]],
    *,
    append_sentinel: bool = True,
) -> bytes:
    """Build a synthetic TPF archive matching GARbro ArcTPF.cs.

    Each entry tuple is (name, compression, stored_payload, interim_size, unpacked_size).
    """
    count = len(entries) + (1 if append_sentinel else 0)
    header = struct.pack("<8sIi", b"TPF FILE", 0, count)
    index_end = 0x10 + count * 0x30

    index_buf = bytearray()
    data_buf = bytearray()
    cur_offset = index_end

    for name, compression, payload, interim_size, unpacked_size in entries:
        encoded_name = name.encode("cp932")
        assert len(encoded_name) <= 0x20
        name_field = encoded_name.ljust(0x20, b"\x00")
        index_buf.extend(
            struct.pack(
                "<32s3sBIII",
                name_field,
                b"\x00\x00\x00",
                compression,
                cur_offset,
                interim_size,
                unpacked_size,
            )
        )
        data_buf.extend(payload)
        cur_offset += len(payload)

    if append_sentinel:
        index_buf.extend(
            struct.pack(
                "<32s3sBIII",
                b"END".ljust(0x20, b"\x00"),
                b"\x00\x00\x00",
                0,
                cur_offset,
                0,
                0,
            )
        )

    return header + bytes(index_buf) + bytes(data_buf)


class TestNativeNexasTpf:
    """Test suite for Nexas/Giga TPF native archive decoder."""

    def test_format_registration(self):
        fmt = get_native_format("TPF")
        assert fmt is not None
        assert fmt.tag == "TPF"
        assert fmt.aliases == ()
        assert fmt.kind == "archive"
        assert "tpf" in fmt.extensions
        assert fmt.can_write is False

        with pytest.raises(NotImplementedError):
            import io

            fmt.create(io.BytesIO(), [])

    def test_probe_invalid_signature_and_truncated(self, tmp_path: Path):
        fmt = get_native_format("TPF")
        assert fmt is not None

        bad_magic = tmp_path / "bad_magic.tpf"
        bad_magic.write_bytes(struct.pack("<8sIi", b"TPF XXXX", 0, 1) + b"\x00" * 0x60)
        with BinaryReader.open_file(bad_magic) as reader:
            assert fmt.probe(reader) is False

        bad_sig = tmp_path / "bad_sig.tpf"
        bad_sig.write_bytes(struct.pack("<8sIi", b"NOP FILE", 0, 1) + b"\x00" * 0x60)
        with BinaryReader.open_file(bad_sig) as reader:
            assert fmt.probe(reader) is False

        truncated = tmp_path / "truncated.tpf"
        truncated.write_bytes(b"TPF FILE\x00\x00")
        with BinaryReader.open_file(truncated) as reader:
            assert fmt.probe(reader) is False

        bad_count = tmp_path / "bad_count.tpf"
        bad_count.write_bytes(struct.pack("<8sIi", b"TPF FILE", 0, 0) + b"\x00" * 0x60)
        with BinaryReader.open_file(bad_count) as reader:
            assert fmt.probe(reader) is False

    def test_corrupt_header_and_bounds_raise(self, tmp_path: Path):
        fmt = get_native_format("TPF")
        assert fmt is not None

        # Invalid count = 0
        zero_count = tmp_path / "zero.tpf"
        zero_count.write_bytes(struct.pack("<8sIi", b"TPF FILE", 0, 0))
        with BinaryReader.open_file(zero_count) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, zero_count)

        # Invalid count >= 0x40000
        huge_count = tmp_path / "huge.tpf"
        huge_count.write_bytes(struct.pack("<8sIi", b"TPF FILE", 0, 0x40000))
        with BinaryReader.open_file(huge_count) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, huge_count)

        # Missing sentinel record for last non-empty entry
        no_sentinel = tmp_path / "no_sentinel.tpf"
        no_sentinel.write_bytes(_build_tpf([("A.TXT", 0, b"hello", 5, 5)], append_sentinel=False))
        with BinaryReader.open_file(no_sentinel) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, no_sentinel)

        # Next offset < current offset (size underflow)
        header = struct.pack("<8sIi", b"TPF FILE", 0, 2)
        rec0 = struct.pack("<32s3sBIII", b"A.BIN".ljust(0x20, b"\x00"), b"\x00\x00\x00", 0, 0x80, 4, 4)
        rec1 = struct.pack("<32s3sBIII", b"END".ljust(0x20, b"\x00"), b"\x00\x00\x00", 0, 0x70, 0, 0)
        underflow = tmp_path / "underflow.tpf"
        underflow.write_bytes(header + rec0 + rec1 + b"X" * 0x20)
        with BinaryReader.open_file(underflow) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, underflow)

        # Entry offset + size extends beyond EOF
        rec0_oob = struct.pack("<32s3sBIII", b"A.BIN".ljust(0x20, b"\x00"), b"\x00\x00\x00", 0, 0x70, 100, 100)
        rec1_oob = struct.pack("<32s3sBIII", b"END".ljust(0x20, b"\x00"), b"\x00\x00\x00", 0, 0x1000, 0, 0)
        oob = tmp_path / "oob.tpf"
        oob.write_bytes(header + rec0_oob + rec1_oob + b"short")
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # Entry overlaps directory index
        rec0_ov = struct.pack("<32s3sBIII", b"A.BIN".ljust(0x20, b"\x00"), b"\x00\x00\x00", 0, 0x20, 4, 4)
        rec1_ov = struct.pack("<32s3sBIII", b"END".ljust(0x20, b"\x00"), b"\x00\x00\x00", 0, 0x24, 0, 0)
        overlap = tmp_path / "overlap.tpf"
        overlap.write_bytes(header + rec0_ov + rec1_ov + b"1234")
        with BinaryReader.open_file(overlap) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, overlap)

        # Empty filename
        rec0_empty = struct.pack("<32s3sBIII", b"\x00" * 0x20, b"\x00\x00\x00", 0, 0x70, 4, 4)
        rec1_empty = struct.pack("<32s3sBIII", b"END".ljust(0x20, b"\x00"), b"\x00\x00\x00", 0, 0x74, 0, 0)
        empty_name = tmp_path / "empty_name.tpf"
        empty_name.write_bytes(header + rec0_empty + rec1_empty + b"1234")
        with BinaryReader.open_file(empty_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name)

        # Oversized unpacked_size exceeding safety limit
        rec0_big = struct.pack(
            "<32s3sBIII",
            b"BIG.BIN".ljust(0x20, b"\x00"),
            b"\x00\x00\x00",
            1,
            0x70,
            4,
            DEFAULT_MAX_DECOMPRESS_SIZE + 1,
        )
        rec1_big = struct.pack("<32s3sBIII", b"END".ljust(0x20, b"\x00"), b"\x00\x00\x00", 0, 0x74, 0, 0)
        big = tmp_path / "big.tpf"
        big.write_bytes(header + rec0_big + rec1_big + b"\x01\x02\x03\x04")
        with BinaryReader.open_file(big) as reader:
            info, entries = fmt.list_entries(reader, big)
            assert info.count == 1
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, entries[0])

    def test_synthetic_open_list_and_extract_all_modes(self, tmp_path: Path):
        raw_payload = b"TPF RAW PAYLOAD 0123456789"
        lzss_plain = b"LZSS_TEST_PAYLOAD_ABC_1234567890"
        lzss_packed = _lzss_encode_literals(lzss_plain)
        huff_plain = b"HUFFMAN_THEN_LZSS_PAYLOAD_REPEATED_DATA_" * 2
        huff_lzss = _lzss_encode_literals(huff_plain)
        huff_packed = _huffman_encode(huff_lzss)
        passthrough_payload = b"UNSUPPORTED_MODE_PASSTHROUGH"

        arc_bytes = _build_tpf(
            [
                ("RAW.TXT", 0, raw_payload, len(raw_payload), len(raw_payload)),
                ("COMP1.BIN", 1, lzss_packed, len(lzss_plain), len(lzss_plain)),
                ("COMP2.WAV", 2, huff_packed, len(huff_lzss), len(huff_plain)),
                ("COMP3.PNG", 3, passthrough_payload, len(passthrough_payload), len(passthrough_payload)),
            ]
        )
        arc_path = tmp_path / "sample.tpf"
        arc_path.write_bytes(arc_bytes)

        arc = garex.open_archive(arc_path, backend="native")
        assert arc.info.format == "TPF"
        assert arc.info.backend == "native"
        assert arc.info.count == 4

        entries = arc.entries()
        assert [e.name for e in entries] == ["RAW.TXT", "COMP1.BIN", "COMP2.WAV", "COMP3.PNG"]
        assert entries[0].type == "script"
        assert entries[2].type == "audio"
        assert entries[3].type == "image"

        out_dir = tmp_path / "extracted"
        arc.extract_all(out_dir)

        expected = {
            "RAW.TXT": raw_payload,
            "COMP1.BIN": lzss_plain,
            "COMP2.WAV": huff_plain,
            "COMP3.PNG": passthrough_payload,
        }
        for name, exp_bytes in expected.items():
            actual = (out_dir / name).read_bytes()
            assert hashlib.sha256(actual).digest() == hashlib.sha256(exp_bytes).digest()

    def test_extra_trailing_sentinel_supported(self, tmp_path: Path):
        """When count covers real entries and an extra sentinel record follows, it parses cleanly."""
        raw_payload = b"EXTRA_SENTINEL_PAYLOAD"
        header = struct.pack("<8sIi", b"TPF FILE", 0, 1)
        data_offset = 0x10 + 2 * 0x30
        rec0 = struct.pack(
            "<32s3sBIII",
            b"ONLY.BIN".ljust(0x20, b"\x00"),
            b"\x00\x00\x00",
            0,
            data_offset,
            len(raw_payload),
            len(raw_payload),
        )
        sentinel = struct.pack(
            "<32s3sBIII",
            b"\x00" * 0x20,
            b"\x00\x00\x00",
            0,
            data_offset + len(raw_payload),
            0,
            0,
        )
        arc_path = tmp_path / "extra_sentinel.tpf"
        arc_path.write_bytes(header + rec0 + sentinel + raw_payload)

        arc = garex.open_archive(arc_path, backend="native")
        assert arc.info.count == 1
        out_dir = tmp_path / "out"
        arc.extract_all(out_dir)
        assert (out_dir / "ONLY.BIN").read_bytes() == raw_payload

    def test_corrupt_huffman_stream_raises(self, tmp_path: Path):
        fmt = get_native_format("TPF")
        assert fmt is not None

        # All 1-bits forces tree token overflow (> 512 nodes)
        bad_huff = b"\xFF" * 128
        arc_path = tmp_path / "bad_huff.tpf"
        arc_path.write_bytes(_build_tpf([("BAD.BIN", 2, bad_huff, 32, 32)]))

        with BinaryReader.open_file(arc_path) as reader:
            _, entries = fmt.list_entries(reader, arc_path)
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, entries[0])

    def test_bridge_differential_parity(self, tmp_path: Path):
        raw_payload = b"BRIDGE_RAW_TPF_DATA"
        lzss_plain = b"BRIDGE_LZSS_TPF_DATA_012345"
        lzss_packed = _lzss_encode_literals(lzss_plain)
        huff_plain = b"BRIDGE_HUFF_TPF_DATA_ABCDEF" * 2
        huff_lzss = _lzss_encode_literals(huff_plain)
        huff_packed = _huffman_encode(huff_lzss)

        arc_path = tmp_path / "diff.tpf"
        arc_path.write_bytes(
            _build_tpf(
                [
                    ("RAW.TXT", 0, raw_payload, len(raw_payload), len(raw_payload)),
                    ("LZ.BIN", 1, lzss_packed, len(lzss_plain), len(lzss_plain)),
                    ("HF.BIN", 2, huff_packed, len(huff_lzss), len(huff_plain)),
                ]
            )
        )

        try:
            arc_bridge = garex.open_archive(arc_path, backend="bridge")
        except Exception:
            pytest.skip("GARbro bridge backend not available in this environment.")

        arc_native = garex.open_archive(arc_path, backend="native")
        native_entries = arc_native.entries()
        bridge_entries = arc_bridge.entries()
        assert len(native_entries) == len(bridge_entries)

        out_native = tmp_path / "out_native"
        out_bridge = tmp_path / "out_bridge"
        arc_native.extract_all(out_native)
        arc_bridge.extract_all(out_bridge)

        for name in ("RAW.TXT", "LZ.BIN", "HF.BIN"):
            assert (out_native / name).read_bytes() == (out_bridge / name).read_bytes()
