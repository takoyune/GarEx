"""Integration and unit tests for pure-Python StudioJikkenshitsu PAC/UMPK archive decoder & creator."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.pac_umpk import PacUmpkFormat
from garex.errors import CorruptArchiveError


def _get_entry_key(name: str, size: int, entry_id: int) -> int:
    name_sum = sum(ord(ch) for ch in name) & 0xFFFFFFFF
    key = (size + entry_id) & 0xFFFFFFFF
    key = (key + name_sum + (key >> 8) + (key >> 16) + (key >> 24)) & 0xFF
    if key == 0:
        key = 0x37
    return key


def _xor_bytes(data: bytes, key: int) -> bytes:
    table = bytes(b ^ key for b in range(256))
    return data.translate(table)


def _build_pac_umpk(
    entries: list[tuple[str, bytes, int]],
    archive_name: bytes = b"audio",
) -> bytes:
    """Helper to construct a synthetic PAC/UMPK archive."""
    header = bytearray(0x1A + len(archive_name))
    header[0:4] = b"UMPK"
    header[4:8] = b"0001"
    header[0x18] = len(archive_name)
    if archive_name:
        header[0x19 : 0x19 + len(archive_name)] = archive_name

    base_offset = len(header)
    count = len(entries)

    encoded = [(name, name.encode("cp932"), data, eid) for name, data, eid in entries]
    index_size = sum(20 + len(raw_name) for _, raw_name, _, _ in encoded)
    data_start = base_offset + 12 + index_size

    buf = bytearray(header)
    buf.extend(struct.pack("<IIi", 0, 0, count))

    payloads = bytearray()
    for name, raw_name, data, eid in encoded:
        rel_offset = (data_start + len(payloads)) - (base_offset + 8)
        size = len(data)
        key = _get_entry_key(name, size, eid)
        payloads.extend(_xor_bytes(data, key))

        rec_length = 16 + len(raw_name)
        buf.extend(struct.pack("<IIIII", rec_length, size, rel_offset, eid, len(raw_name)))
        buf.extend(raw_name)

    buf.extend(payloads)
    return bytes(buf)


class TestNativePacUmpk:
    """Test suite for StudioJikkenshitsu PAC/UMPK native format."""

    def test_probe_invalid_and_edge_cases(self, tmp_path: Path) -> None:
        fmt = PacUmpkFormat()

        bad_magic = tmp_path / "bad_magic.pak"
        bad_magic.write_bytes(b"NOPE0001" + b"\x00" * 64)
        with BinaryReader.open_file(bad_magic) as reader:
            assert fmt.probe(reader) is False

        bad_ver = tmp_path / "bad_ver.pak"
        bad_ver.write_bytes(b"UMPK0002" + b"\x00" * 64)
        with BinaryReader.open_file(bad_ver) as reader:
            assert fmt.probe(reader) is False

        short = tmp_path / "short.pak"
        short.write_bytes(b"UMPK0001")
        with BinaryReader.open_file(short) as reader:
            assert fmt.probe(reader) is False

        nonzero_marker = bytearray(0x1A + 12)
        nonzero_marker[0:8] = b"UMPK0001"
        struct.pack_into("<IIi", nonzero_marker, 0x1A, 1, 0, 1)
        nonzero_path = tmp_path / "nonzero.pak"
        nonzero_path.write_bytes(bytes(nonzero_marker))
        with BinaryReader.open_file(nonzero_path) as reader:
            assert fmt.probe(reader) is False

        zero_count = bytearray(0x1A + 12)
        zero_count[0:8] = b"UMPK0001"
        struct.pack_into("<IIi", zero_count, 0x1A, 0, 0, 0)
        zero_path = tmp_path / "zero.pak"
        zero_path.write_bytes(bytes(zero_count))
        with BinaryReader.open_file(zero_path) as reader:
            assert fmt.probe(reader) is False

    def test_synthetic_open_list_read_and_zero_key_fallback(self, tmp_path: Path) -> None:
        wav_data = b"RIFF\x24\x00\x00\x00WAVEfmt " + bytes(range(32))
        ogg_data = b"OggS" + b"\x00\x02" + bytes(range(40))
        jp_name = "音声01.ogg"
        jp_data = "UMPKテスト".encode("utf-8")

        # Craft an entry whose raw key == 0 to verify the 0x37 fallback.
        zero_name = "a"
        zero_size = 5
        name_sum = ord("a")  # 97
        # Choose eid such that (size + eid + name_sum + shifts) & 0xFF == 0
        zero_eid = (0x100 - zero_size - name_sum) & 0xFF
        assert _get_entry_key(zero_name, zero_size, zero_eid) == 0x37
        zero_data = b"12345"

        arc_path = tmp_path / "sample.pak"
        arc_path.write_bytes(
            _build_pac_umpk(
                [
                    ("bgm01.wav", wav_data, 1),
                    ("se02.ogg", ogg_data, 200),
                    (jp_name, jp_data, 42),
                    (zero_name, zero_data, zero_eid),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "PAC/UMPK"
            assert len(arc) == 4
            entries = arc.entries()
            assert [e.name for e in entries] == ["bgm01.wav", "se02.ogg", jp_name, zero_name]
            assert arc.read("bgm01.wav") == wav_data
            assert arc.read("se02.ogg") == ogg_data
            assert arc.read(jp_name) == jp_data
            assert arc.read(zero_name) == zero_data

    def test_create_and_read_roundtrip_via_alias(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        a_data = b"Alpha UMPK payload 1234567890"
        b_data = b"Beta binary \x00\x01\x02\x03\xfe\xff"
        c_data = b""
        (src_dir / "alpha.ogg").write_bytes(a_data)
        (src_dir / "beta.wav").write_bytes(b_data)
        (src_dir / "empty.bin").write_bytes(c_data)

        arc_path = tmp_path / "created.pak"
        with garex.create_archive(
            arc_path,
            ["alpha.ogg", "beta.wav", "empty.bin"],
            base_dir=src_dir,
            format="UMPK",
            backend="native",
        ) as created:
            assert created.format == "PAC/UMPK"
            assert len(created) == 3

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "PAC/UMPK"
            assert arc.read("alpha.ogg") == a_data
            assert arc.read("beta.wav") == b_data
            assert arc.read("empty.bin") == c_data

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = PacUmpkFormat()

        # Truncated header
        trunc = tmp_path / "trunc.pak"
        trunc.write_bytes(b"UMPK0001")
        with BinaryReader.open_file(trunc) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc)

        # Negative entry count
        neg = bytearray(0x1A + 12)
        neg[0:8] = b"UMPK0001"
        struct.pack_into("<IIi", neg, 0x1A, 0, 0, -1)
        neg_path = tmp_path / "neg.pak"
        neg_path.write_bytes(bytes(neg))
        with BinaryReader.open_file(neg_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, neg_path)

        # rec_length smaller than 16 + name_length
        bad_rec = bytearray(0x1A + 12 + 24)
        bad_rec[0:8] = b"UMPK0001"
        struct.pack_into("<IIi", bad_rec, 0x1A, 0, 0, 1)
        struct.pack_into("<IIIII", bad_rec, 0x1A + 12, 10, 0, 32, 0, 4)
        bad_rec[0x1A + 32 : 0x1A + 36] = b"test"
        bad_rec_path = tmp_path / "bad_rec.pak"
        bad_rec_path.write_bytes(bytes(bad_rec))
        with BinaryReader.open_file(bad_rec_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_rec_path)

        # Entry payload extends beyond archive bounds
        bad_payload = bytearray(0x1A + 12 + 25)
        bad_payload[0:8] = b"UMPK0001"
        struct.pack_into("<IIi", bad_payload, 0x1A, 0, 0, 1)
        struct.pack_into("<IIIII", bad_payload, 0x1A + 12, 21, 100, 32, 0, 5)
        bad_payload[0x1A + 32 : 0x1A + 37] = b"a.wav"
        bad_payload_path = tmp_path / "bad_payload.pak"
        bad_payload_path.write_bytes(bytes(bad_payload))
        with BinaryReader.open_file(bad_payload_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_payload_path)

    @pytest.mark.bridge
    def test_bridge_parity(self, tmp_path: Path) -> None:
        payload = b"Bridge parity check data\x00\xaa\x55"
        arc_path = tmp_path / "parity.pak"
        arc_path.write_bytes(_build_pac_umpk([("test.ogg", payload, 7)]))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert len(native_arc) == len(bridge_arc) == 1
                assert (
                    hashlib.sha256(native_arc.read("test.ogg")).hexdigest()
                    == hashlib.sha256(bridge_arc.read("test.ogg")).hexdigest()
                )
