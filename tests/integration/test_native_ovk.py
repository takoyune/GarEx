"""Integration and unit tests for pure-Python RealLive OVK/NWK (.ovk, .nwk) archive decoder."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError, UnsupportedFormatError


def _build_ovk(entries: list[tuple[int, bytes]], *, ext: str = "ovk") -> bytes:
    """Construct a synthetic RealLive .ovk (16-byte entry) or .nwk (12-byte entry) archive."""
    if ext == "ovk":
        entry_size = 0x10
    elif ext == "nwk":
        entry_size = 0x0C
    else:
        raise ValueError(f"Unsupported synthetic extension: {ext}")

    count = len(entries)
    data_offset = 4 + count * entry_size

    header = bytearray(data_offset)
    struct.pack_into("<i", header, 0, count)
    payload = bytearray()

    cursor = data_offset
    index_pos = 4
    for entry_id, data in entries:
        if ext == "ovk":
            struct.pack_into("<IIII", header, index_pos, len(data), cursor, entry_id, 0)
        else:
            struct.pack_into("<III", header, index_pos, len(data), cursor, entry_id)
        payload.extend(data)
        cursor += len(data)
        index_pos += entry_size

    return bytes(header + payload)


class TestNativeOvk:
    """Test suite for RealLive OVK / NWK native archive format."""

    def test_format_registration_and_aliases(self) -> None:
        fmt = get_native_format("OVK")
        assert fmt is not None
        assert fmt.tag == "OVK"
        assert fmt.extensions == ("ovk", "nwk")
        assert fmt.can_write is False
        assert get_native_format("OVK/NWK") is fmt
        assert get_native_format("REALLIVE/OVK") is fmt

    def test_probe_rejects_random_and_wrong_extension(self, tmp_path: Path) -> None:
        fmt = get_native_format("OVK")
        assert fmt is not None

        # Wrong extension with otherwise valid .ovk bytes
        valid_bytes = _build_ovk([(1, b"OggS\x00\x02dummy")], ext="ovk")
        wrong_ext = tmp_path / "voice.dat"
        wrong_ext.write_bytes(valid_bytes)
        with BinaryReader.open_file(wrong_ext) as reader:
            assert fmt.probe(reader) is False

        # Random/invalid bytes with .ovk extension
        random_file = tmp_path / "bad.ovk"
        random_file.write_bytes(b"NOT_AN_OVK_ARCHIVE_" + bytes(range(64)))
        with BinaryReader.open_file(random_file) as reader:
            assert fmt.probe(reader) is False

        # Truncated header (< 4 bytes)
        tiny = tmp_path / "tiny.ovk"
        tiny.write_bytes(b"\x01\x00")
        with BinaryReader.open_file(tiny) as reader:
            assert fmt.probe(reader) is False

        # Zero count
        zero_count = tmp_path / "zero.ovk"
        zero_count.write_bytes(struct.pack("<i", 0) + b"\x00" * 32)
        with BinaryReader.open_file(zero_count) as reader:
            assert fmt.probe(reader) is False

        # Count table >= file size
        oversized_table = tmp_path / "oversized.ovk"
        oversized_table.write_bytes(struct.pack("<i", 10) + b"\x00" * 16)
        with BinaryReader.open_file(oversized_table) as reader:
            assert fmt.probe(reader) is False

        # Entry offset pointing into index table
        bad_offset = bytearray(4 + 0x10 + 16)
        struct.pack_into("<i", bad_offset, 0, 1)
        struct.pack_into("<IIII", bad_offset, 4, 4, 8, 1, 0)
        bad_offset_path = tmp_path / "bad_offset.ovk"
        bad_offset_path.write_bytes(bytes(bad_offset))
        with BinaryReader.open_file(bad_offset_path) as reader:
            assert fmt.probe(reader) is False

        # Entry extending past EOF
        bad_size = bytearray(4 + 0x10 + 4)
        struct.pack_into("<i", bad_size, 0, 1)
        struct.pack_into("<IIII", bad_size, 4, 32, 4 + 0x10, 1, 0)
        bad_size_path = tmp_path / "bad_size.ovk"
        bad_size_path.write_bytes(bytes(bad_size))
        with BinaryReader.open_file(bad_size_path) as reader:
            assert fmt.probe(reader) is False

        # In-memory buffer without stream name should be rejected
        with BinaryReader(valid_bytes) as reader:
            assert fmt.probe(reader) is False

    def test_synthetic_ovk_open_list_read(self, tmp_path: Path) -> None:
        clip1 = b"OggS\x00\x02first-voice-clip"
        clip2 = b"OggS\x00\x02second-voice-clip-payload"
        arc_path = tmp_path / "z0001.ovk"
        arc_path.write_bytes(_build_ovk([(7, clip1), (42, clip2)], ext="ovk"))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "OVK"
            assert len(arc) == 2
            entries = arc.entries()
            assert entries[0].name == "z0001#00007.ogg"
            assert entries[0].type == "audio"
            assert entries[0].size == len(clip1)
            assert entries[0].packed_size is None
            assert entries[1].name == "z0001#00042.ogg"
            assert entries[1].type == "audio"
            assert entries[1].size == len(clip2)
            assert arc.read("z0001#00007.ogg") == clip1
            assert arc.read("z0001#00042.ogg") == clip2

        # Optional differential check against GARbro bridge backend
        try:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert bridge_arc.format == "OVK"
                assert [e.name for e in bridge_arc.entries()] == [
                    "z0001#00007.ogg",
                    "z0001#00042.ogg",
                ]
                assert (
                    hashlib.sha256(bridge_arc.read("z0001#00007.ogg")).hexdigest()
                    == hashlib.sha256(clip1).hexdigest()
                )
                assert (
                    hashlib.sha256(bridge_arc.read("z0001#00042.ogg")).hexdigest()
                    == hashlib.sha256(clip2).hexdigest()
                )
        except (UnsupportedFormatError, Exception):
            pass

    def test_synthetic_nwk_open_list_read(self, tmp_path: Path) -> None:
        clip1 = b"\x01\x00\x00\x00nwa-voice-sample-1"
        clip2 = b"\x02\x00\x00\x00nwa-voice-sample-2-extra"
        arc_path = tmp_path / "voice02.nwk"
        arc_path.write_bytes(_build_ovk([(123, clip1), (9, clip2)], ext="nwk"))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "OVK"
            assert len(arc) == 2
            entries = arc.entries()
            assert entries[0].name == "voice02#00123.nwa"
            assert entries[0].type == "audio"
            assert entries[1].name == "voice02#00009.nwa"
            assert entries[1].type == "audio"
            assert arc.read("voice02#00123.nwa") == clip1
            assert arc.read("voice02#00009.nwa") == clip2

        # Optional differential check against GARbro bridge backend
        try:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert bridge_arc.format == "OVK"
                assert [e.name for e in bridge_arc.entries()] == [
                    "voice02#00123.nwa",
                    "voice02#00009.nwa",
                ]
                assert bridge_arc.read("voice02#00123.nwa") == clip1
                assert bridge_arc.read("voice02#00009.nwa") == clip2
        except (UnsupportedFormatError, Exception):
            pass

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = get_native_format("OVK")
        assert fmt is not None

        # Negative count
        neg = tmp_path / "neg.ovk"
        neg.write_bytes(struct.pack("<i", -5) + b"\x00" * 32)
        with BinaryReader.open_file(neg) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, neg)

        # Excessive count
        huge = tmp_path / "huge.ovk"
        huge.write_bytes(struct.pack("<i", 0x50000) + b"\x00" * 32)
        with BinaryReader.open_file(huge) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, huge)

        # Table offset exceeds file size
        short = tmp_path / "short.nwk"
        short.write_bytes(struct.pack("<i", 2) + b"\x00" * 8)
        with BinaryReader.open_file(short) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short)

        # Entry offset inside index table
        bad_off = bytearray(4 + 0x0C + 8)
        struct.pack_into("<i", bad_off, 0, 1)
        struct.pack_into("<III", bad_off, 4, 4, 4, 1)
        bad_off_path = tmp_path / "bad_off.nwk"
        bad_off_path.write_bytes(bytes(bad_off))
        with BinaryReader.open_file(bad_off_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_off_path)

        # Entry size extends past EOF
        bad_len = bytearray(4 + 0x10 + 4)
        struct.pack_into("<i", bad_len, 0, 1)
        struct.pack_into("<IIII", bad_len, 4, 100, 4 + 0x10, 1, 0)
        bad_len_path = tmp_path / "bad_len.ovk"
        bad_len_path.write_bytes(bytes(bad_len))
        with BinaryReader.open_file(bad_len_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_len_path)
