"""Integration and differential tests for pure-Python Abel ARC/ADVENGINE archive decoder."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader, DEFAULT_MAX_DECOMPRESS_SIZE
from garex.errors import CorruptArchiveError


def _lzss_encode_literals(data: bytes) -> bytes:
    """Encode raw bytes as a valid Okumura 1989 LZSS stream using literal groups."""
    out = bytearray()
    for i in range(0, len(data), 8):
        chunk = data[i : i + 8]
        ctl = (1 << len(chunk)) - 1
        out.append(ctl)
        out.extend(chunk)
    return bytes(out)


def _encode_acd(header_extra: bytes, payload: bytes) -> bytes:
    """Build an ACD\\0 entry with bytes from offset 8 onward inverted (0xFF - b)."""
    assert len(header_extra) == 4
    encrypted = bytes(0xFF - b for b in payload)
    return b"ACD\x00" + header_extra + encrypted


def _encode_cmp_lzss(header_prefix: bytes, raw_payload: bytes, *, sub_header_extra: bytes = b"\x00" * 12) -> bytes:
    """Build a CMP\\0 entry whose sub-header flag is 0 and body is LZSS-compressed."""
    assert len(sub_header_extra) == 12
    # Offset to sub-header starts at entry offset 12 + len(header_prefix)
    data_offset = 12 + len(header_prefix)
    packed = _lzss_encode_literals(raw_payload)
    # Sub-header (0x11 = 17 bytes):
    #   +0x00: flag byte (0 = LZSS compressed)
    #   +0x01: 4 bytes (unpacked size or reserved)
    #   +0x05: uint32 LE packed_size
    #   +0x09: 8 bytes reserved
    sub_header = b"\x00" + struct.pack("<II", len(raw_payload), len(packed)) + sub_header_extra[4:]
    assert len(sub_header) == 0x11
    return b"CMP\x00" + b"\x00\x00\x00\x00" + struct.pack("<I", data_offset) + header_prefix + sub_header + packed


def _build_advengine_arc(
    entries: list[tuple[str, bytes]],
    *,
    reserved: int = 0,
    index_padding: bytes = b"",
    force_index_size: int | None = None,
    base_offset_override: int | None = None,
) -> bytes:
    """Build a synthetic Abel ARC/ADVENGINE archive matching GARbro ArcARC.cs layout."""
    count = len(entries)
    index_raw = bytearray()
    data_buf = bytearray()

    rel_offset = 0
    for name, payload in entries:
        encoded_name = name.encode("cp932")
        assert len(encoded_name) < 30
        name_field = encoded_name + b"\x00" * (30 - len(encoded_name))
        index_raw.extend(name_field)
        index_raw.extend(struct.pack("<II", rel_offset, len(payload)))
        data_buf.extend(payload)
        rel_offset += len(payload)

    index_raw.extend(index_padding)
    packed_index = _lzss_encode_literals(bytes(index_raw))
    base_offset = 0x18 + len(packed_index) if base_offset_override is None else base_offset_override
    index_size = len(index_raw) if force_index_size is None else force_index_size

    header = struct.pack(
        "<4sIiIIi",
        b"arc\x00",
        reserved,
        count,
        base_offset,
        len(packed_index),
        index_size,
    )
    assert len(header) == 0x18
    return header + packed_index + bytes(data_buf)


class TestNativeAdvEngine:
    """Test suite for Abel ARC/ADVENGINE native format decoder."""

    def test_format_registration_and_aliases(self):
        fmt_primary = get_native_format("ARC/ADVENGINE")
        fmt_alias_1 = get_native_format("ADVENGINE")
        fmt_alias_2 = get_native_format("ABEL/ARC")
        assert fmt_primary is not None
        assert fmt_alias_1 is fmt_primary
        assert fmt_alias_2 is fmt_primary
        assert fmt_primary.tag == "ARC/ADVENGINE"
        assert fmt_primary.can_write is False

    def test_probe_rejects_invalid_and_random_bytes(self, tmp_path: Path):
        fmt = get_native_format("ARC/ADVENGINE")
        assert fmt is not None

        bad_magic = tmp_path / "bad_magic.arc"
        bad_magic.write_bytes(b"NOPE" + struct.pack("<IiIIi", 0, 1, 0x20, 8, 0x26) + b"\x00" * 64)
        with BinaryReader.open_file(bad_magic) as reader:
            assert fmt.probe(reader) is False

        truncated = tmp_path / "truncated.arc"
        truncated.write_bytes(b"arc\x00\x00\x00\x00\x00\x01")
        with BinaryReader.open_file(truncated) as reader:
            assert fmt.probe(reader) is False

        bad_base = tmp_path / "bad_base.arc"
        bad_base.write_bytes(struct.pack("<4sIiIIi", b"arc\x00", 0, 1, 0x18, 8, 0x26) + b"\x00" * 64)
        with BinaryReader.open_file(bad_base) as reader:
            assert fmt.probe(reader) is False

        bad_index_size = tmp_path / "bad_index_size.arc"
        bad_index_size.write_bytes(struct.pack("<4sIiIIi", b"arc\x00", 0, 2, 0x30, 8, 0x26) + b"\x00" * 64)
        with BinaryReader.open_file(bad_index_size) as reader:
            assert fmt.probe(reader) is False

        bad_packed = tmp_path / "bad_packed.arc"
        bad_packed.write_bytes(struct.pack("<4sIiIIi", b"arc\x00", 0, 1, 0x30, 9999, 0x26) + b"\x00" * 64)
        with BinaryReader.open_file(bad_packed) as reader:
            assert fmt.probe(reader) is False

        random_bytes = tmp_path / "random.bin"
        random_bytes.write_bytes(bytes((i * 73 + 19) & 0xFF for i in range(128)))
        with BinaryReader.open_file(random_bytes) as reader:
            assert fmt.probe(reader) is False

    def test_corrupt_header_and_bounds_raise(self, tmp_path: Path):
        fmt = get_native_format("ARC/ADVENGINE")
        assert fmt is not None

        # Invalid count = 0
        zero_count = tmp_path / "zero.arc"
        zero_count.write_bytes(struct.pack("<4sIiIIi", b"arc\x00", 0, 0, 0x30, 8, 0) + b"\x00" * 64)
        with BinaryReader.open_file(zero_count) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, zero_count)

        # index_size > DEFAULT_MAX_DECOMPRESS_SIZE
        huge_index = tmp_path / "huge_index.arc"
        huge_count = (DEFAULT_MAX_DECOMPRESS_SIZE // 0x26) + 1
        huge_index.write_bytes(
            struct.pack("<4sIiIIi", b"arc\x00", 0, huge_count, 0x30, 8, DEFAULT_MAX_DECOMPRESS_SIZE + 0x26)
            + b"\x00" * 64
        )
        with BinaryReader.open_file(huge_index) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, huge_index)

        # index_size / 0x26 != count
        mismatched_index = tmp_path / "mismatch.arc"
        mismatched_index.write_bytes(_build_advengine_arc([("a.bin", b"1234")], force_index_size=0x26 * 2))
        with BinaryReader.open_file(mismatched_index) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, mismatched_index)

        # base_offset >= file size
        oob_base = tmp_path / "oob_base.arc"
        oob_base.write_bytes(_build_advengine_arc([("a.bin", b"1234")], base_offset_override=99999))
        with BinaryReader.open_file(oob_base) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_base)

        # Entry extends beyond archive boundary
        oob_entry = tmp_path / "oob_entry.arc"
        raw_entry = b"test.bin".ljust(30, b"\x00") + struct.pack("<II", 0, 1024)
        packed = _lzss_encode_literals(raw_entry)
        header = struct.pack("<4sIiIIi", b"arc\x00", 0, 1, 0x18 + len(packed), len(packed), 0x26)
        oob_entry.write_bytes(header + packed + b"short")
        with BinaryReader.open_file(oob_entry) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_entry)

    def test_synthetic_raw_acd_and_cmp_open_list_extract(self, tmp_path: Path):
        raw_payload = b"PLAIN_RAW_DATA_1234567890"
        acd_header_extra = b"\x01\x02\x03\x04"
        acd_plain = b"SCRIPT HELLO WORLD! Abel ADVEngine."
        acd_entry = _encode_acd(acd_header_extra, acd_plain)
        expected_acd = b"ACD\x00" + acd_header_extra + acd_plain

        cmp_plain = b"CMP_DECOMPRESSED_PAYLOAD_" * 4
        cmp_entry = _encode_cmp_lzss(b"HDR!", cmp_plain)

        # Also test CMP uncompressed fallback (flag != 0)
        cmp_uncompressed_body = b"\x01\x02\x03UNCOMPRESSED_CMP_BODY"
        cmp_raw_entry = b"CMP\x00\x00\x00\x00\x00" + struct.pack("<I", 12) + cmp_uncompressed_body

        # Empty entry
        empty_payload = b""

        entries_data = [
            ("RAW.BIN", raw_payload),
            ("SCENE01.ACD", acd_entry),
            ("DATA01.CMP", cmp_entry),
            ("UNPACK.CMP", cmp_raw_entry),
            ("EMPTY.TXT", empty_payload),
        ]
        arc_path = tmp_path / "adv_sample"
        arc_path.write_bytes(_build_advengine_arc(entries_data))

        arc = garex.open_archive(arc_path, backend="native")
        assert arc.info.format == "ARC/ADVENGINE"
        assert arc.info.backend == "native"
        assert arc.info.count == len(entries_data)

        entries = arc.entries()
        assert [e.name for e in entries] == [name for name, _ in entries_data]
        assert entries[1].type == "script"
        assert entries[4].size == 0

        out_dir = tmp_path / "extracted"
        arc.extract_all(out_dir)

        assert (out_dir / "RAW.BIN").read_bytes() == raw_payload
        assert (out_dir / "SCENE01.ACD").read_bytes() == expected_acd
        assert (out_dir / "DATA01.CMP").read_bytes() == cmp_plain
        assert (out_dir / "UNPACK.CMP").read_bytes() == cmp_uncompressed_body
        assert (out_dir / "EMPTY.TXT").read_bytes() == b""

    def test_cmp_lzss_backreference_decompression(self, tmp_path: Path):
        # Construct an LZSS stream with a literal byte 'A' followed by a backreference
        # repeating it 5 times (copy length = 3 + 2 = 5, offset = 0xFEE).
        # ctl = 0b01: bit0=literal 'A', bit1=backref (lo=0xEE, hi=0xF2 -> offset=0xFEE, count=5)
        lzss_stream = bytes([0b01, ord("A"), 0xEE, 0xF2])
        expected = b"AAAAAA"
        sub_header = b"\x00" + struct.pack("<II", len(expected), len(lzss_stream)) + b"\x00" * 8
        cmp_entry = b"CMP\x00\x00\x00\x00\x00" + struct.pack("<I", 12) + sub_header + lzss_stream

        arc_path = tmp_path / "adv_lzss_backref"
        arc_path.write_bytes(_build_advengine_arc([("BACKREF.CMP", cmp_entry)]))

        arc = garex.open_archive(arc_path, backend="native")
        out_dir = tmp_path / "out"
        arc.extract_all(out_dir)
        assert (out_dir / "BACKREF.CMP").read_bytes() == expected

    @pytest.mark.bridge
    def test_bridge_differential_parity(self, tmp_path: Path):
        raw_payload = b"BRIDGE_RAW_PAYLOAD_012345"
        acd_entry = _encode_acd(b"\x10\x20\x30\x40", b"ACD_SCRIPT_CONTENT_FOR_DIFF")
        cmp_plain = b"CMP_DIFF_PAYLOAD_" * 5
        cmp_entry = _encode_cmp_lzss(b"META", cmp_plain)

        arc_path = tmp_path / "diff_adv"
        arc_path.write_bytes(
            _build_advengine_arc(
                [
                    ("RAW.BIN", raw_payload),
                    ("MAIN.ACD", acd_entry),
                    ("RES.CMP", cmp_entry),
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

        for name in ("RAW.BIN", "MAIN.ACD", "RES.CMP"):
            assert (out_native / name).read_bytes() == (out_bridge / name).read_bytes()
