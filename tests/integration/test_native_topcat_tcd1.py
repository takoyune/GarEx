"""Integration and unit tests for pure-Python TopCat TCD1 (.tcd) archive format."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.topcat_tcd1 import _ogg_crc32
from garex.errors import CorruptArchiveError, UnsupportedFormatError

TCD1_MAGIC = b"TCD1"
HEADER_SIZE = 16
NAME_KEY = 0x57


def _build_tcd1(
    entries: list[tuple[str, bytes]],
    *,
    header_magic: bytes = TCD1_MAGIC,
) -> bytes:
    """Construct a synthetic TopCat TCD1 archive."""
    count = len(entries)
    payload = bytearray()
    raw_offsets: list[int] = []
    pos = HEADER_SIZE

    for _name, data in entries:
        raw_offsets.append(pos)
        payload.extend(data)
        pos += len(data)
    raw_offsets.append(pos)  # sentinel end offset

    index_offset = pos
    encoded_offsets = bytearray()
    for i in range(count):
        delta = (index_offset << ((i & 7) + 8)) & 0xFFFFFFFF
        enc = (raw_offsets[i] + delta) & 0xFFFFFFFF
        encoded_offsets.extend(struct.pack("<I", enc))
    encoded_offsets.extend(struct.pack("<I", raw_offsets[count]))

    names_offset = index_offset + len(encoded_offsets)
    encoded_names = bytearray()
    for name, _data in entries:
        for b in name.encode("cp932"):
            encoded_names.append((b + NAME_KEY) & 0xFF)
        encoded_names.append(0)

    header = struct.pack("<4siII", header_magic, count, index_offset, names_offset)
    return header + bytes(payload) + bytes(encoded_offsets) + bytes(encoded_names)


def _encode_script(plain: bytes) -> bytes:
    """Encode a script payload using ROL1 and all-literal LZ chunks."""
    rotated = bytes(((b << 1) | (b >> 7)) & 0xFF for b in plain)
    out = bytearray(struct.pack("<i", len(rotated)))
    for i in range(0, len(rotated), 8):
        chunk = rotated[i : i + 8]
        out.append((1 << len(chunk)) - 1)
        out.extend(chunk)
    return bytes(out)


def _build_fake_ogg_page(body: bytes) -> tuple[bytes, bytes]:
    """Return (zeroed_crc_page, expected_restored_page)."""
    segments = [len(body)]
    header = (
        b"OggS"
        + b"\x00"  # version
        + b"\x02"  # BOS flag
        + b"\x00" * 8  # granule pos
        + b"\x01\x00\x00\x00"  # serial
        + b"\x00\x00\x00\x00"  # sequence
        + b"\x00\x00\x00\x00"  # CRC placeholder at +0x16
        + bytes([len(segments)])
        + bytes(segments)
    )
    zeroed = header + body
    crc = _ogg_crc32(zeroed, 0, len(zeroed))
    restored = bytearray(zeroed)
    struct.pack_into("<I", restored, 0x16, crc)
    return zeroed, bytes(restored)


class TestNativeTopcatTcd1:
    """Test suite for TopCat TCD1 native archive format."""

    def test_format_registration(self) -> None:
        fmt = get_native_format("TCD1")
        assert fmt is not None
        assert fmt.tag == "TCD1"
        assert fmt.extensions == ("tcd",)
        assert fmt.aliases == ()
        assert fmt.can_write is False
        assert get_native_format("tcd1") is fmt

    def test_probe_valid_and_invalid(self) -> None:
        fmt = get_native_format("TCD1")
        assert fmt is not None

        valid = _build_tcd1([("hello.txt", b"hello world")])
        with BinaryReader(valid) as reader:
            assert fmt.probe(reader) is True

        # Invalid signature
        with BinaryReader(_build_tcd1([("a.bin", b"1234")], header_magic=b"TCD2")) as reader:
            assert fmt.probe(reader) is False

        # Truncated header
        with BinaryReader(b"TCD1\x01\x00\x00\x00") as reader:
            assert fmt.probe(reader) is False

        # Corrupt index offset
        bad = bytearray(valid)
        struct.pack_into("<I", bad, 8, 99999)
        with BinaryReader(bytes(bad)) as reader:
            assert fmt.probe(reader) is False

    def test_open_list_read_raw_and_transformed_entries(self, tmp_path: Path) -> None:
        raw_payload = b"topcat-raw-data-1234"
        script_plain = b"SCRIPT_TEST_LINE\r\n"
        script_packed = _encode_script(script_plain)

        ogg_zeroed, ogg_expected = _build_fake_ogg_page(b"OggTestPayload")

        spd_plain = bytearray(b"SPDC" + b"\x00" * 12 + b"\x03\x00\x02\x00" + b"BODYDATA")
        spd_key = (spd_plain[0x12] + spd_plain[0x10]) & 0xFF
        spd_obf = bytearray(spd_plain)
        for i in range(4):
            spd_obf[i] = (spd_obf[i] + spd_key) & 0xFF

        arc_path = tmp_path / "data.tcd"
        arc_path.write_bytes(
            _build_tcd1(
                [
                    ("readme.txt", raw_payload),
                    ("scene01.tsf", script_packed),
                    ("bgm01.ogg", ogg_zeroed),
                    ("cg01.spd", bytes(spd_obf)),
                    ("empty.bin", b""),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "TCD1"
            assert len(arc) == 5
            entries = arc.entries()
            assert [e.name for e in entries] == [
                "readme.txt",
                "scene01.tsf",
                "bgm01.ogg",
                "cg01.spd",
                "empty.bin",
            ]
            assert entries[0].type is None
            assert entries[1].type == "script"
            assert entries[2].type == "audio"
            assert entries[3].type == "image"

            assert arc.read("readme.txt") == raw_payload
            assert arc.read("scene01.tsf") == script_plain
            assert arc.read("bgm01.ogg") == ogg_expected
            assert arc.read("cg01.spd") == bytes(spd_plain)
            assert arc.read("empty.bin") == b""

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = get_native_format("TCD1")
        assert fmt is not None

        # Truncated header
        p_trunc = tmp_path / "trunc.tcd"
        p_trunc.write_bytes(b"TCD1\x01\x00")
        with BinaryReader.open_file(p_trunc) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_trunc)

        # Invalid signature
        p_sig = tmp_path / "bad_sig.tcd"
        p_sig.write_bytes(_build_tcd1([("a.bin", b"x")], header_magic=b"NOPE"))
        with BinaryReader.open_file(p_sig) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_sig)

        # Invalid entry counts
        for label, count in (("zero", 0), ("neg", -5), ("huge", 0x40000)):
            p = tmp_path / f"count_{label}.tcd"
            p.write_bytes(struct.pack("<4siII", TCD1_MAGIC, count, 16, 16))
            with BinaryReader.open_file(p) as reader:
                with pytest.raises(CorruptArchiveError):
                    fmt.list_entries(reader, p)

        # index_offset out of bounds
        valid = _build_tcd1([("a.bin", b"abcd")])
        bad_idx = bytearray(valid)
        struct.pack_into("<I", bad_idx, 8, len(valid) - 2)
        p_idx = tmp_path / "bad_idx.tcd"
        p_idx.write_bytes(bytes(bad_idx))
        with BinaryReader.open_file(p_idx) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_idx)

        # names_offset out of bounds
        bad_names = bytearray(valid)
        struct.pack_into("<I", bad_names, 12, len(valid) + 10)
        p_names = tmp_path / "bad_names.tcd"
        p_names.write_bytes(bytes(bad_names))
        with BinaryReader.open_file(p_names) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_names)

        # Entry count mismatch in names table (missing final NUL)
        p_short_names = tmp_path / "short_names.tcd"
        p_short_names.write_bytes(valid[:-1])
        with BinaryReader.open_file(p_short_names) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_short_names)

        # Extra NUL terminator in names table
        p_extra_names = tmp_path / "extra_names.tcd"
        p_extra_names.write_bytes(valid + b"\x00")
        with BinaryReader.open_file(p_extra_names) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_extra_names)

        # Inverted / out-of-bounds entry offset (corrupt sentinel)
        bad_sentinel = bytearray(valid)
        index_offset = struct.unpack_from("<I", bad_sentinel, 8)[0]
        struct.pack_into("<I", bad_sentinel, index_offset + 4, 0)
        p_sent = tmp_path / "bad_sentinel.tcd"
        p_sent.write_bytes(bytes(bad_sentinel))
        with BinaryReader.open_file(p_sent) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_sent)

    @pytest.mark.bridge
    def test_bridge_parity_tcd1(self, tmp_path: Path) -> None:
        raw_payload = b"bridge-parity-raw-bytes"
        script_plain = b"BRIDGE_SCRIPT\n"
        script_packed = _encode_script(script_plain)

        arc_path = tmp_path / "parity.tcd"
        arc_path.write_bytes(
            _build_tcd1(
                [
                    ("info.txt", raw_payload),
                    ("test.tsf", script_packed),
                ]
            )
        )

        try:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert bridge_arc.format == "TCD1"
                assert [e.name for e in bridge_arc.entries()] == [
                    "info.txt",
                    "test.tsf",
                ]
                assert (
                    hashlib.sha256(bridge_arc.read("info.txt")).hexdigest()
                    == hashlib.sha256(raw_payload).hexdigest()
                )
                assert (
                    hashlib.sha256(bridge_arc.read("test.tsf")).hexdigest()
                    == hashlib.sha256(script_plain).hexdigest()
                )
        except UnsupportedFormatError:
            pytest.skip("GARbro bridge does not support TCD1 in this environment")
