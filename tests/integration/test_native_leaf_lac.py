"""Integration tests for pure-Python Leaf LAC archive decoder.

Tests synthetic LAC archives with raw and LZSS-compressed (frame_fill=0x20)
entries, strict bounds validation, probe tightness, and optional bridge parity.
"""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE, BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import Entry

_LAC_SIGNATURE = 0x0043414C  # b"LAC\x00"
_ENTRY_SIZE = 0x78  # 120 bytes per entry


def _lzss_encode_fill_then_literals(fill_length: int, literals: bytes) -> bytes:
    """Encode a back-reference into the pre-filled ring buffer followed by literals.

    In Okumura LZSS (frame_size=0x1000, frame_init_pos=0xFEE), offset 0x000
    is initialized with ``frame_fill`` (0x20 for LAC). Emitting a backref to
    offset 0x000 of length ``3..18`` directly proves ``frame_fill=0x20`` is used.
    """
    assert 3 <= fill_length <= 18
    out = bytearray()
    # First control block: bit 0 = 0 (backref), bits 1..7 = 1 (literals)
    first_lits = literals[:7]
    ctl = ((1 << len(first_lits)) - 1) << 1
    out.append(ctl)
    # Back-reference: offset 0x000, length fill_length
    out.append(0x00)
    out.append((fill_length - 3) & 0x0F)
    out.extend(first_lits)
    # Remaining literals in 8-byte blocks
    rest = literals[7:]
    for i in range(0, len(rest), 8):
        chunk = rest[i : i + 8]
        out.append((1 << len(chunk)) - 1)
        out.extend(chunk)
    return bytes(out)


def _build_lac(entries: list[tuple[str, bytes, bool, int | None]]) -> bytes:
    """Build a synthetic LAC archive.

    Each tuple is (name, stored_payload, is_packed, unpacked_size_override).
    If unpacked_size_override is None, len(stored_payload) is written.
    """
    count = len(entries)
    index_end = 8 + count * _ENTRY_SIZE

    header = struct.pack("<Ii", _LAC_SIGNATURE, count)
    index = bytearray()
    payloads = bytearray()
    curr_offset = index_end

    for name, payload, is_packed, unpacked_override in entries:
        raw_name = name.encode("cp932")
        assert len(raw_name) < 0x3E
        record = bytearray(_ENTRY_SIZE)
        record[0 : len(raw_name)] = raw_name
        record[0x3E] = 1 if is_packed else 0
        stored_size = len(payload)
        unpacked_size = stored_size if unpacked_override is None else unpacked_override
        struct.pack_into("<II", record, 0x4C, stored_size, unpacked_size)
        struct.pack_into("<q", record, 0x58, curr_offset)
        index.extend(record)
        payloads.extend(payload)
        curr_offset += stored_size

    return header + bytes(index) + bytes(payloads)


@pytest.fixture
def lac_format():
    from garex.backends.native.formats.leaf_lac import LacFormat

    return LacFormat()


class TestNativeLeafLac:
    """Test suite for Leaf LAC native format."""

    def test_aliases_registered(self, lac_format):
        assert lac_format.tag == "LAC"
        assert "LEAF/LAC" in lac_format.aliases
        assert get_native_format("LAC") is not None
        assert get_native_format("LEAF/LAC") is not None

    def test_probe_invalid_signature_and_headers(self, lac_format):
        # Too short
        with BinaryReader(b"LAC\x00\x01\x00\x00\x00") as reader:
            assert lac_format.probe(reader) is False

        # Wrong signature
        bad_sig = b"XYZ\x00" + struct.pack("<i", 1) + b"\x00" * _ENTRY_SIZE
        with BinaryReader(bad_sig) as reader:
            assert lac_format.probe(reader) is False

        # Zero / negative count
        for bad_count in (0, -1, 0x40000):
            buf = struct.pack("<Ii", _LAC_SIGNATURE, bad_count) + b"\x00" * _ENTRY_SIZE
            with BinaryReader(buf) as reader:
                assert lac_format.probe(reader) is False

        # Count exceeds file size
        truncated = struct.pack("<Ii", _LAC_SIGNATURE, 2) + b"\x00" * _ENTRY_SIZE
        with BinaryReader(truncated) as reader:
            assert lac_format.probe(reader) is False

    def test_probe_rejects_invalid_first_entry_bounds(self, lac_format):
        # Valid magic & count, but first entry offset points past EOF
        record = bytearray(_ENTRY_SIZE)
        record[0:5] = b"a.txt"
        struct.pack_into("<II", record, 0x4C, 16, 16)
        struct.pack_into("<q", record, 0x58, 99999)
        buf = struct.pack("<Ii", _LAC_SIGNATURE, 1) + bytes(record)
        with BinaryReader(buf) as reader:
            assert lac_format.probe(reader) is False

        # Empty first entry name
        empty_name = bytearray(_ENTRY_SIZE)
        struct.pack_into("<II", empty_name, 0x4C, 0, 0)
        struct.pack_into("<q", empty_name, 0x58, 8 + _ENTRY_SIZE)
        buf_empty = struct.pack("<Ii", _LAC_SIGNATURE, 1) + bytes(empty_name)
        with BinaryReader(buf_empty) as reader:
            assert lac_format.probe(reader) is False

    def test_corrupt_bounds_raise_corrupt_archive_error(self, lac_format, tmp_path: Path):
        dummy_path = tmp_path / "bad.lac"

        # Bad signature on list_entries
        bad_sig = struct.pack("<Ii", 0xDEADBEEF, 1) + b"\x00" * _ENTRY_SIZE
        with BinaryReader(bad_sig) as reader:
            with pytest.raises(CorruptArchiveError):
                lac_format.list_entries(reader, dummy_path)

        # Insane / zero count
        for bad_count in (0, -5, 0x40000):
            buf = struct.pack("<Ii", _LAC_SIGNATURE, bad_count) + b"\x00" * _ENTRY_SIZE
            with BinaryReader(buf) as reader:
                with pytest.raises(CorruptArchiveError):
                    lac_format.list_entries(reader, dummy_path)

        # Truncated directory table
        buf_trunc = struct.pack("<Ii", _LAC_SIGNATURE, 2) + b"\x00" * (_ENTRY_SIZE + 10)
        with BinaryReader(buf_trunc) as reader:
            with pytest.raises(CorruptArchiveError):
                lac_format.list_entries(reader, dummy_path)

        # Empty entry name
        rec_empty = bytearray(_ENTRY_SIZE)
        struct.pack_into("<II", rec_empty, 0x4C, 0, 0)
        struct.pack_into("<q", rec_empty, 0x58, 8 + _ENTRY_SIZE)
        buf_empty = struct.pack("<Ii", _LAC_SIGNATURE, 1) + bytes(rec_empty)
        with BinaryReader(buf_empty) as reader:
            with pytest.raises(CorruptArchiveError):
                lac_format.list_entries(reader, dummy_path)

        # Negative entry offset
        rec_neg = bytearray(_ENTRY_SIZE)
        rec_neg[0:5] = b"a.txt"
        struct.pack_into("<II", rec_neg, 0x4C, 4, 4)
        struct.pack_into("<q", rec_neg, 0x58, -16)
        buf_neg = struct.pack("<Ii", _LAC_SIGNATURE, 1) + bytes(rec_neg)
        with BinaryReader(buf_neg) as reader:
            with pytest.raises(CorruptArchiveError):
                lac_format.list_entries(reader, dummy_path)

        # Entry extends beyond EOF
        rec_oob = bytearray(_ENTRY_SIZE)
        rec_oob[0:5] = b"a.txt"
        struct.pack_into("<II", rec_oob, 0x4C, 64, 64)
        struct.pack_into("<q", rec_oob, 0x58, 8 + _ENTRY_SIZE)
        buf_oob = struct.pack("<Ii", _LAC_SIGNATURE, 1) + bytes(rec_oob) + b"short"
        with BinaryReader(buf_oob) as reader:
            with pytest.raises(CorruptArchiveError):
                lac_format.list_entries(reader, dummy_path)

        # read_entry out-of-bounds
        valid_buf = _build_lac([("ok.txt", b"hello", False, None)])
        with BinaryReader(valid_buf) as reader:
            with pytest.raises(CorruptArchiveError):
                lac_format.read_entry(reader, Entry(name="bad.txt", size=100, offset=len(valid_buf)))
            with pytest.raises(CorruptArchiveError):
                lac_format.read_entry(reader, Entry(name="neg.txt", size=5, offset=-1))
            with pytest.raises(CorruptArchiveError):
                lac_format.read_entry(
                    reader,
                    Entry(
                        name="bomb.bin",
                        size=DEFAULT_MAX_DECOMPRESS_SIZE + 1,
                        packed_size=5,
                        offset=8 + _ENTRY_SIZE,
                    ),
                )

    def test_open_list_read_synthetic_raw_and_lzss_frame_fill_0x20(self, tmp_path: Path):
        raw_payload = b"Leaf raw entry content\r\n"
        # First 8 bytes come from ring-buffer fill (0x20 = ASCII space), then literal "LEAF!"
        lzss_expected = b" " * 8 + b"LEAF!"
        lzss_payload = _lzss_encode_fill_then_literals(8, b"LEAF!")

        arc_bytes = _build_lac(
            [
                ("data/hello.txt", raw_payload, False, None),
                ("script/scene.dat", lzss_payload, True, len(lzss_expected)),
                ("empty.bin", b"", False, 0),
            ]
        )
        arc_path = tmp_path / "sample.lac"
        arc_path.write_bytes(arc_bytes)

        arc = garex.open_archive(arc_path, backend="native")
        assert arc.info.format == "LAC"
        assert arc.info.count == 3
        assert arc.info.backend == "native"

        entries = arc.entries()
        assert [e.name for e in entries] == ["data/hello.txt", "script/scene.dat", "empty.bin"]

        e_raw, e_lzss, e_empty = entries
        assert not e_raw.is_packed
        assert e_raw.size == len(raw_payload)
        assert e_raw.type == "script"

        assert e_lzss.is_packed
        assert e_lzss.size == len(lzss_expected)
        assert e_lzss.packed_size == len(lzss_payload)

        assert e_empty.size == 0

        assert arc.read("data/hello.txt") == raw_payload
        assert arc.read("script/scene.dat") == lzss_expected
        assert arc.read("empty.bin") == b""

    @pytest.mark.bridge
    def test_bridge_differential_synthetic(self, tmp_path: Path):
        raw_payload = b"Leaf differential test payload"
        lzss_expected = b" " * 10 + b"GAREX_LAC"
        lzss_payload = _lzss_encode_fill_then_literals(10, b"GAREX_LAC")

        arc_path = tmp_path / "diff.lac"
        arc_path.write_bytes(
            _build_lac(
                [
                    ("data/raw.txt", raw_payload, False, None),
                    ("script/packed.dat", lzss_payload, True, len(lzss_expected)),
                ]
            )
        )

        try:
            arc_bridge = garex.open_archive(arc_path, backend="bridge")
        except Exception as exc:
            pytest.skip(f"Bridge backend unavailable: {exc}")

        arc_native = garex.open_archive(arc_path, backend="native")

        native_entries = arc_native.entries()
        bridge_entries = arc_bridge.entries()
        assert len(native_entries) == len(bridge_entries)

        for e_nat, e_br in zip(native_entries, bridge_entries):
            assert e_nat.name == e_br.name
            nat_data = arc_native.read(e_nat.name)
            br_data = arc_bridge.read(e_br.name)
            assert hashlib.sha256(nat_data).hexdigest() == hashlib.sha256(br_data).hexdigest()
