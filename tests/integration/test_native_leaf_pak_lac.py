"""Integration tests for pure-Python Leaf PAK/LAC archive decoder.

Tests synthetic PAK/LAC archives with raw entries, 4-byte-header LZSS entries,
8-byte-header LZSS entries (with redundant stored-size prefix), frame_fill=0x00
verification, strict bounds validation, probe tightness (including non-collision
with LAC), and optional bridge parity.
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
_ENTRY_SIZE = 0x28  # 40 bytes per entry
_NAME_FIELD_SIZE = 0x20  # 31 name bytes + 1 packed flag byte


def _xor_name(name: str, *, is_packed: bool) -> bytes:
    raw = name.encode("cp932")
    assert 0 < len(raw) <= 0x1F
    buf = bytearray(_NAME_FIELD_SIZE)
    for i, b in enumerate(raw):
        buf[i] = b ^ 0xFF
    buf[0x1F] = 1 if is_packed else 0
    return bytes(buf)


def _lzss_encode_fill_then_literals(fill_length: int, literals: bytes) -> bytes:
    """Encode a back-reference into the pre-filled ring buffer followed by literals.

    In Okumura LZSS (frame_size=0x1000, frame_init_pos=0xFEE), offset 0x000
    is initialized with ``frame_fill`` (0x00 for PAK/LAC). Emitting a backref to
    offset 0x000 of length ``3..18`` directly proves ``frame_fill=0x00`` is used.
    """
    assert 3 <= fill_length <= 18
    out = bytearray()
    first_lits = literals[:7]
    ctl = ((1 << len(first_lits)) - 1) << 1
    out.append(ctl)
    out.append(0x00)
    out.append((fill_length - 3) & 0x0F)
    out.extend(first_lits)
    rest = literals[7:]
    for i in range(0, len(rest), 8):
        chunk = rest[i : i + 8]
        out.append((1 << len(chunk)) - 1)
        out.extend(chunk)
    return bytes(out)


def _build_pak_lac(entries: list[tuple[str, bytes, bool]]) -> bytes:
    """Build a synthetic PAK/LAC archive.

    Each tuple is (name, stored_payload, is_packed).
    """
    count = len(entries)
    index_end = 8 + count * _ENTRY_SIZE

    header = struct.pack("<Ii", _LAC_SIGNATURE, count)
    index = bytearray()
    payloads = bytearray()
    curr_offset = index_end

    for name, payload, is_packed in entries:
        index.extend(_xor_name(name, is_packed=is_packed))
        index.extend(struct.pack("<II", len(payload), curr_offset))
        payloads.extend(payload)
        curr_offset += len(payload)

    return header + bytes(index) + bytes(payloads)


@pytest.fixture
def pak_lac_format():
    from garex.backends.native.formats.leaf_pak_lac import PakLacFormat

    return PakLacFormat()


class TestNativeLeafPakLac:
    """Test suite for Leaf PAK/LAC native format."""

    def test_aliases_registered(self, pak_lac_format):
        assert pak_lac_format.tag == "PAK/LAC"
        assert "LEAF/PAK_LAC" in pak_lac_format.aliases
        assert get_native_format("PAK/LAC") is not None
        assert get_native_format("LEAF/PAK_LAC") is not None

    def test_probe_invalid_signature_and_headers(self, pak_lac_format):
        # Too short
        with BinaryReader(b"LAC\x00\x01\x00\x00\x00") as reader:
            assert pak_lac_format.probe(reader) is False

        # Random / wrong signature
        bad_sig = b"XYZ\x00" + struct.pack("<i", 1) + b"\x00" * _ENTRY_SIZE
        with BinaryReader(bad_sig) as reader:
            assert pak_lac_format.probe(reader) is False

        # Zero / negative / insane count
        for bad_count in (0, -1, 0x40000):
            buf = struct.pack("<Ii", _LAC_SIGNATURE, bad_count) + b"\x00" * _ENTRY_SIZE
            with BinaryReader(buf) as reader:
                assert pak_lac_format.probe(reader) is False

        # Count exceeds file size
        truncated = struct.pack("<Ii", _LAC_SIGNATURE, 2) + b"\x00" * _ENTRY_SIZE
        with BinaryReader(truncated) as reader:
            assert pak_lac_format.probe(reader) is False

    def test_probe_rejects_invalid_first_entry_bounds_and_lac_archive(self, pak_lac_format):
        # Valid magic & count, but first entry offset points past EOF
        record = bytearray(_ENTRY_SIZE)
        record[0:_NAME_FIELD_SIZE] = _xor_name("a.txt", is_packed=False)
        struct.pack_into("<II", record, 0x20, 16, 99999)
        buf = struct.pack("<Ii", _LAC_SIGNATURE, 1) + bytes(record)
        with BinaryReader(buf) as reader:
            assert pak_lac_format.probe(reader) is False

        # First entry offset overlaps directory table
        record_overlap = bytearray(_ENTRY_SIZE)
        record_overlap[0:_NAME_FIELD_SIZE] = _xor_name("a.txt", is_packed=False)
        struct.pack_into("<II", record_overlap, 0x20, 4, 8)
        buf_overlap = struct.pack("<Ii", _LAC_SIGNATURE, 1) + bytes(record_overlap) + b"1234"
        with BinaryReader(buf_overlap) as reader:
            assert pak_lac_format.probe(reader) is False

        # Empty first entry name (starts with 0x00)
        empty_name = bytearray(_ENTRY_SIZE)
        struct.pack_into("<II", empty_name, 0x20, 0, 8 + _ENTRY_SIZE)
        buf_empty = struct.pack("<Ii", _LAC_SIGNATURE, 1) + bytes(empty_name)
        with BinaryReader(buf_empty) as reader:
            assert pak_lac_format.probe(reader) is False

        # Must NOT match a standard LAC (0x78-byte entry) archive
        lac_rec = bytearray(0x78)
        lac_rec[0:9] = b"hello.txt"
        struct.pack_into("<II", lac_rec, 0x4C, 5, 5)
        struct.pack_into("<q", lac_rec, 0x58, 8 + 0x78)
        lac_buf = struct.pack("<Ii", _LAC_SIGNATURE, 1) + bytes(lac_rec) + b"hello"
        with BinaryReader(lac_buf) as reader:
            assert pak_lac_format.probe(reader) is False

    def test_corrupt_bounds_raise_corrupt_archive_error(self, pak_lac_format, tmp_path: Path):
        dummy_path = tmp_path / "bad.pak"

        # Bad signature
        bad_sig = struct.pack("<Ii", 0xDEADBEEF, 1) + b"\x00" * _ENTRY_SIZE
        with BinaryReader(bad_sig) as reader:
            with pytest.raises(CorruptArchiveError):
                pak_lac_format.list_entries(reader, dummy_path)

        # Zero / negative / insane count
        for bad_count in (0, -5, 0x40000):
            buf = struct.pack("<Ii", _LAC_SIGNATURE, bad_count) + b"\x00" * _ENTRY_SIZE
            with BinaryReader(buf) as reader:
                with pytest.raises(CorruptArchiveError):
                    pak_lac_format.list_entries(reader, dummy_path)

        # Truncated directory table
        buf_trunc = struct.pack("<Ii", _LAC_SIGNATURE, 2) + b"\x00" * (_ENTRY_SIZE + 5)
        with BinaryReader(buf_trunc) as reader:
            with pytest.raises(CorruptArchiveError):
                pak_lac_format.list_entries(reader, dummy_path)

        # Empty entry name
        rec_empty = bytearray(_ENTRY_SIZE)
        struct.pack_into("<II", rec_empty, 0x20, 0, 8 + _ENTRY_SIZE)
        buf_empty = struct.pack("<Ii", _LAC_SIGNATURE, 1) + bytes(rec_empty)
        with BinaryReader(buf_empty) as reader:
            with pytest.raises(CorruptArchiveError):
                pak_lac_format.list_entries(reader, dummy_path)

        # Entry extends beyond EOF
        buf_oob = (
            struct.pack("<Ii", _LAC_SIGNATURE, 1)
            + _xor_name("a.txt", is_packed=False)
            + struct.pack("<II", 64, 8 + _ENTRY_SIZE)
            + b"short"
        )
        with BinaryReader(buf_oob) as reader:
            with pytest.raises(CorruptArchiveError):
                pak_lac_format.list_entries(reader, dummy_path)

        # Packed entry with 8-byte header marker (first_u32 == stored_size) but stored_size < 8
        buf_bad_hdr = _build_pak_lac([("bad.dat", struct.pack("<IB", 5, 0), True)])
        with BinaryReader(buf_bad_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                pak_lac_format.list_entries(reader, dummy_path)

        # Packed entry declaring unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE
        bomb_payload = struct.pack("<I", DEFAULT_MAX_DECOMPRESS_SIZE + 1) + b"\x01\x41"
        buf_bomb = _build_pak_lac([("bomb.dat", bomb_payload, True)])
        with BinaryReader(buf_bomb) as reader:
            with pytest.raises(CorruptArchiveError):
                pak_lac_format.list_entries(reader, dummy_path)

        # Direct read_entry out-of-bounds checks
        valid_buf = _build_pak_lac([("ok.txt", b"hello", False)])
        with BinaryReader(valid_buf) as reader:
            with pytest.raises(CorruptArchiveError):
                pak_lac_format.read_entry(reader, Entry(name="bad.txt", size=100, offset=len(valid_buf)))
            with pytest.raises(CorruptArchiveError):
                pak_lac_format.read_entry(reader, Entry(name="neg.txt", size=5, offset=-1))
            with pytest.raises(CorruptArchiveError):
                pak_lac_format.read_entry(
                    reader,
                    Entry(
                        name="bomb.bin",
                        size=DEFAULT_MAX_DECOMPRESS_SIZE + 1,
                        packed_size=5,
                        offset=8 + _ENTRY_SIZE,
                    ),
                )

    def test_open_list_read_synthetic_raw_and_lzss_variants(self, tmp_path: Path):
        raw_payload = b"Leaf PAK/LAC raw entry\r\n"

        # 4-byte header LZSS: [uint32 unpacked_size][lzss_stream]
        lzss4_expected = b"\x00" * 8 + b"PAK4!"
        lzss4_stream = _lzss_encode_fill_then_literals(8, b"PAK4!")
        lzss4_payload = struct.pack("<I", len(lzss4_expected)) + lzss4_stream

        # 8-byte header LZSS: [uint32 stored_size][uint32 unpacked_size][lzss_stream]
        lzss8_expected = b"\x00" * 6 + b"PAK8_DATA"
        lzss8_stream = _lzss_encode_fill_then_literals(6, b"PAK8_DATA")
        lzss8_stored_size = 8 + len(lzss8_stream)
        lzss8_payload = struct.pack("<II", lzss8_stored_size, len(lzss8_expected)) + lzss8_stream

        arc_bytes = _build_pak_lac(
            [
                ("hello.txt", raw_payload, False),
                ("pack4.dat", lzss4_payload, True),
                ("pack8.dat", lzss8_payload, True),
                ("tiny.bin", b"ABCD", True),  # size <= 4 => returned raw even if packed flag set
                ("empty.bin", b"", False),
            ]
        )
        arc_path = tmp_path / "sample.pak"
        arc_path.write_bytes(arc_bytes)

        arc = garex.open_archive(arc_path, backend="native")
        assert arc.info.format == "PAK/LAC"
        assert arc.info.count == 5
        assert arc.info.backend == "native"

        entries = arc.entries()
        assert [e.name for e in entries] == [
            "hello.txt",
            "pack4.dat",
            "pack8.dat",
            "tiny.bin",
            "empty.bin",
        ]

        e_raw, e_p4, e_p8, e_tiny, e_empty = entries
        assert not e_raw.is_packed
        assert e_raw.size == len(raw_payload)
        assert e_raw.type == "script"

        assert e_p4.is_packed
        assert e_p4.size == len(lzss4_expected)
        assert e_p4.packed_size == len(lzss4_payload)

        assert e_p8.is_packed
        assert e_p8.size == len(lzss8_expected)
        assert e_p8.packed_size == lzss8_stored_size

        assert e_tiny.packed_size == 4
        assert e_tiny.size == 4
        assert e_empty.size == 0

        assert arc.read("hello.txt") == raw_payload
        assert arc.read("pack4.dat") == lzss4_expected
        assert arc.read("pack8.dat") == lzss8_expected
        assert arc.read("tiny.bin") == b"ABCD"
        assert arc.read("empty.bin") == b""

    @pytest.mark.bridge
    def test_bridge_differential_synthetic(self, tmp_path: Path):
        raw_payload = b"Leaf PAK/LAC differential raw"
        lzss4_expected = b"\x00" * 10 + b"GAREX_P4"
        lzss4_payload = struct.pack("<I", len(lzss4_expected)) + _lzss_encode_fill_then_literals(
            10, b"GAREX_P4"
        )
        lzss8_expected = b"\x00" * 7 + b"GAREX_P8"
        lzss8_stream = _lzss_encode_fill_then_literals(7, b"GAREX_P8")
        lzss8_payload = struct.pack("<II", 8 + len(lzss8_stream), len(lzss8_expected)) + lzss8_stream

        arc_path = tmp_path / "diff.pak"
        arc_path.write_bytes(
            _build_pak_lac(
                [
                    ("raw.txt", raw_payload, False),
                    ("p4.dat", lzss4_payload, True),
                    ("p8.dat", lzss8_payload, True),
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
