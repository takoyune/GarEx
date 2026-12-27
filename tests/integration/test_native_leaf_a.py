"""Integration tests for pure-Python Leaf A resource archive decoder.

Tests synthetic .a archives with raw, LZSS-compressed, and key-decrypted
image entries, strict bounds validation, tight probing, and optional bridge parity.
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

_SIGNATURE = 0xAF1E
_HEADER_SIZE = 4
_ENTRY_SIZE = 0x20
_NAME_SIZE = 0x17


def _lzss_encode_literals(data: bytes) -> bytes:
    """Encode arbitrary bytes as literal-only Okumura 1989 LZSS blocks."""
    out = bytearray()
    for i in range(0, len(data), 8):
        chunk = data[i : i + 8]
        out.append((1 << len(chunk)) - 1)
        out.extend(chunk)
    return bytes(out)


def _encrypt_leaf_image(plain: bytes, key_nibble: int) -> bytes:
    """Inverse of ArcA.Decrypt for a 32-bit type=1 image payload."""
    assert len(plain) > 0x20
    width, height = struct.unpack_from("<II", plain, 0)
    img_type, bits = struct.unpack_from("<HH", plain, 0x10)
    assert img_type == 1 and bits == 0x20
    image_size = width * height
    assert 0x20 + image_size * 4 <= len(plain)

    buf = bytearray(plain)
    r = g = b = 0
    dst = 0x20
    for _ in range(image_size):
        tb = buf[dst]
        tg = buf[dst + 1]
        tr = buf[dst + 2]
        a = buf[dst + 3]
        buf[dst] = (tb - b - a + key_nibble) & 0xFF
        buf[dst + 1] = (tg - g - a + key_nibble) & 0xFF
        buf[dst + 2] = (tr - r - a + key_nibble) & 0xFF
        b, g, r = tb, tg, tr
        dst += 4
    return bytes(buf)


def _build_leaf_a(entries: list[tuple[str, int, bytes]]) -> bytes:
    """Build a synthetic Leaf .a archive.

    Each tuple is (name, key, stored_payload).
    When key != 0, stored_payload should already include the 4-byte unpacked_size header.
    """
    count = len(entries)
    header = struct.pack("<HH", _SIGNATURE, count)
    index = bytearray()
    payloads = bytearray()
    rel_offset = 0

    for name, key, payload in entries:
        raw_name = name.encode("cp932")
        assert len(raw_name) <= _NAME_SIZE
        record = bytearray(_ENTRY_SIZE)
        record[0 : len(raw_name)] = raw_name
        record[0x17] = key & 0xFF
        struct.pack_into("<II", record, 0x18, len(payload), rel_offset)
        index.extend(record)
        payloads.extend(payload)
        rel_offset += len(payload)

    return header + bytes(index) + bytes(payloads)


@pytest.fixture
def leaf_a_format():
    from garex.backends.native.formats.leaf_a import ALeafFormat

    return ALeafFormat()


class TestNativeLeafA:
    """Test suite for Leaf A (.a) native format."""

    def test_aliases_registered(self, leaf_a_format):
        assert leaf_a_format.tag == "A/Leaf"
        assert "LEAF/A" in leaf_a_format.aliases
        assert get_native_format("A/Leaf") is not None
        assert get_native_format("LEAF/A") is not None

    def test_probe_rejects_invalid_and_random_bytes(self, leaf_a_format, tmp_path: Path):
        # Too short
        with BinaryReader(b"\x1e\xaf\x01\x00") as reader:
            assert leaf_a_format.probe(reader) is False

        # Wrong signature
        bad_sig = struct.pack("<HH", 0xBEEF, 1) + b"\x00" * _ENTRY_SIZE
        with BinaryReader(bad_sig) as reader:
            assert leaf_a_format.probe(reader) is False

        # Random bytes
        with BinaryReader(b"not a leaf archive at all 1234567890" * 4) as reader:
            assert leaf_a_format.probe(reader) is False

        # Zero count
        zero_count = struct.pack("<HH", _SIGNATURE, 0) + b"\x00" * _ENTRY_SIZE
        with BinaryReader(zero_count) as reader:
            assert leaf_a_format.probe(reader) is False

        # Truncated directory table
        trunc_dir = struct.pack("<HH", _SIGNATURE, 2) + b"\x00" * _ENTRY_SIZE
        with BinaryReader(trunc_dir) as reader:
            assert leaf_a_format.probe(reader) is False

        # Wrong extension via stream_name even if bytes look valid
        valid = _build_leaf_a([("hello.txt", 0, b"abc")])
        wrong_ext = tmp_path / "archive.bin"
        wrong_ext.write_bytes(valid)
        with BinaryReader.open_file(wrong_ext) as reader:
            assert leaf_a_format.probe(reader) is False

        # Correct extension via stream_name succeeds
        good_ext = tmp_path / "archive.a"
        good_ext.write_bytes(valid)
        with BinaryReader.open_file(good_ext) as reader:
            assert leaf_a_format.probe(reader) is True

    def test_corrupt_bounds_raise_corrupt_archive_error(self, leaf_a_format, tmp_path: Path):
        dummy_path = tmp_path / "bad.a"

        # Bad signature
        bad_sig = struct.pack("<HH", 0x1234, 1) + b"\x00" * _ENTRY_SIZE
        with BinaryReader(bad_sig) as reader:
            with pytest.raises(CorruptArchiveError):
                leaf_a_format.list_entries(reader, dummy_path)

        # Zero count
        zero_count = struct.pack("<HH", _SIGNATURE, 0)
        with BinaryReader(zero_count) as reader:
            with pytest.raises(CorruptArchiveError):
                leaf_a_format.list_entries(reader, dummy_path)

        # Truncated index
        trunc_index = struct.pack("<HH", _SIGNATURE, 2) + b"\x00" * (_ENTRY_SIZE + 8)
        with BinaryReader(trunc_index) as reader:
            with pytest.raises(CorruptArchiveError):
                leaf_a_format.list_entries(reader, dummy_path)

        # Empty name
        rec_empty = bytearray(_ENTRY_SIZE)
        struct.pack_into("<II", rec_empty, 0x18, 0, 0)
        buf_empty = struct.pack("<HH", _SIGNATURE, 1) + bytes(rec_empty)
        with BinaryReader(buf_empty) as reader:
            with pytest.raises(CorruptArchiveError):
                leaf_a_format.list_entries(reader, dummy_path)

        # Out-of-bounds entry offset/size
        rec_oob = bytearray(_ENTRY_SIZE)
        rec_oob[0:5] = b"a.txt"
        struct.pack_into("<II", rec_oob, 0x18, 64, 0)
        buf_oob = struct.pack("<HH", _SIGNATURE, 1) + bytes(rec_oob) + b"tiny"
        with BinaryReader(buf_oob) as reader:
            with pytest.raises(CorruptArchiveError):
                leaf_a_format.list_entries(reader, dummy_path)

        # Packed entry smaller than 4-byte unpacked_size header
        rec_short_pack = bytearray(_ENTRY_SIZE)
        rec_short_pack[0:5] = b"p.dat"
        rec_short_pack[0x17] = 1
        struct.pack_into("<II", rec_short_pack, 0x18, 3, 0)
        buf_short_pack = struct.pack("<HH", _SIGNATURE, 1) + bytes(rec_short_pack) + b"\x01\x02\x03"
        with BinaryReader(buf_short_pack) as reader:
            with pytest.raises(CorruptArchiveError):
                leaf_a_format.list_entries(reader, dummy_path)

        # Packed entry unpacked_size exceeds DEFAULT_MAX_DECOMPRESS_SIZE
        bomb_payload = struct.pack("<I", DEFAULT_MAX_DECOMPRESS_SIZE + 1) + b"\x01\x00"
        buf_bomb = _build_leaf_a([("bomb.dat", 1, bomb_payload)])
        with BinaryReader(buf_bomb) as reader:
            with pytest.raises(CorruptArchiveError):
                leaf_a_format.list_entries(reader, dummy_path)

        # read_entry out-of-bounds and negative values
        valid_buf = _build_leaf_a([("ok.txt", 0, b"hello")])
        with BinaryReader(valid_buf) as reader:
            with pytest.raises(CorruptArchiveError):
                leaf_a_format.read_entry(reader, Entry(name="bad.txt", size=100, offset=len(valid_buf)))
            with pytest.raises(CorruptArchiveError):
                leaf_a_format.read_entry(reader, Entry(name="neg.txt", size=5, offset=-1))

    def test_open_list_read_synthetic_raw_lzss_and_encrypted_image(self, tmp_path: Path):
        raw_data = b"Leaf .a raw entry!\r\n"

        lzss_plain = b"Hello Leaf A/Leaf LZSS compression!"
        lzss_stored = struct.pack("<I", len(lzss_plain)) + _lzss_encode_literals(lzss_plain)

        # Build a tiny 2x1 32-bit image with type=1, bits=32 (header 0x20 bytes + 8 bytes pixels)
        img_header = bytearray(0x20)
        struct.pack_into("<II", img_header, 0x00, 2, 1)
        struct.pack_into("<HH", img_header, 0x10, 1, 0x20)
        # Expected decrypted output has alpha byte zeroed
        expected_pixels = bytes([10, 20, 30, 0, 40, 50, 60, 0])
        input_pixels = bytes([10, 20, 30, 0x11, 40, 50, 60, 0x22])
        key = 0x85  # in [0x7F, 0x89], nibble = 5
        enc_plain = _encrypt_leaf_image(bytes(img_header) + input_pixels, key & 0xF)
        enc_stored = struct.pack("<I", len(enc_plain)) + _lzss_encode_literals(enc_plain)

        arc_path = tmp_path / "sample.a"
        arc_path.write_bytes(
            _build_leaf_a(
                [
                    ("hello.txt", 0, raw_data),
                    ("packed.dat", 1, lzss_stored),
                    ("pic.bmp", key, enc_stored),
                    ("empty.bin", 0, b""),
                ]
            )
        )

        arc = garex.open_archive(arc_path, backend="native")
        assert arc.info.format == "A/Leaf"
        assert arc.info.count == 4
        assert arc.info.backend == "native"

        entries = arc.entries()
        assert [e.name for e in entries] == ["hello.txt", "packed.dat", "pic.bmp", "empty.bin"]

        assert not entries[0].is_packed
        assert entries[0].size == len(raw_data)
        assert entries[0].type == "script"

        assert entries[1].is_packed
        assert entries[1].size == len(lzss_plain)
        assert entries[1].packed_size == len(lzss_stored)

        assert entries[2].is_packed
        assert entries[2].type == "image"

        assert arc.read("hello.txt") == raw_data
        assert arc.read("packed.dat") == lzss_plain
        assert arc.read("pic.bmp") == bytes(img_header) + expected_pixels
        assert arc.read("empty.bin") == b""

    @pytest.mark.bridge
    def test_bridge_differential_synthetic(self, tmp_path: Path):
        raw_data = b"Leaf A/Leaf bridge differential raw"
        lzss_plain = b"Leaf A/Leaf bridge differential LZSS payload"
        lzss_stored = struct.pack("<I", len(lzss_plain)) + _lzss_encode_literals(lzss_plain)

        arc_path = tmp_path / "diff.a"
        arc_path.write_bytes(
            _build_leaf_a(
                [
                    ("raw.txt", 0, raw_data),
                    ("packed.dat", 1, lzss_stored),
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
