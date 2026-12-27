"""Integration and unit tests for pure-Python AI5WIN VSD (.vsd) video container decoder."""

from __future__ import annotations

import hashlib
import struct
from dataclasses import replace
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError, UnsupportedFormatError

VSD_MAGIC = b"VSD1"


def _build_vsd(payload: bytes, *, skip_bytes: bytes = b"") -> bytes:
    """Construct a synthetic AI5WIN VSD1 video container."""
    return VSD_MAGIC + struct.pack("<I", len(skip_bytes)) + skip_bytes + payload


class TestNativeVsdAi5Win:
    """Test suite for Silky's / elf AI5WIN VSD1 native archive format."""

    def test_format_registration_and_aliases(self) -> None:
        fmt = get_native_format("VSD/AI5WIN")
        assert fmt is not None
        assert fmt.tag == "VSD/AI5WIN"
        assert fmt.description == "AI5WIN engine video file"
        assert fmt.extensions == ("vsd",)
        assert fmt.can_write is False
        assert get_native_format("VSD1") is fmt
        assert get_native_format("AI5WIN/VSD") is fmt

    def test_probe_valid_and_invalid(self, tmp_path: Path) -> None:
        fmt = get_native_format("VSD/AI5WIN")
        assert fmt is not None

        # Valid minimal VSD with zero skip
        valid_zero = _build_vsd(b"\x00\x00\x01\xba" + b"mpg-data")
        with BinaryReader(valid_zero) as reader:
            assert fmt.probe(reader) is True

        # Valid VSD with non-zero skip header
        valid_skip = _build_vsd(b"\x00\x00\x01\xba" + b"mpg-payload", skip_bytes=b"META1234")
        with BinaryReader(valid_skip) as reader:
            assert fmt.probe(reader) is True

        # Too short (< 8 bytes)
        for raw in (b"", b"VSD", b"VSD1", b"VSD1\x00\x00\x00"):
            with BinaryReader(raw) as reader:
                assert fmt.probe(reader) is False

        # Wrong magic
        bad_magic = b"VSD2" + struct.pack("<I", 0) + b"mpg-data"
        with BinaryReader(bad_magic) as reader:
            assert fmt.probe(reader) is False

        # Random/arbitrary bytes
        random_bytes = bytes(range(64))
        with BinaryReader(random_bytes) as reader:
            assert fmt.probe(reader) is False

        # skip == file_size - 8 (no video payload)
        empty_payload = VSD_MAGIC + struct.pack("<I", 4) + b"1234"
        with BinaryReader(empty_payload) as reader:
            assert fmt.probe(reader) is False

        # 8 + skip > file_size (offset past EOF)
        past_eof = VSD_MAGIC + struct.pack("<I", 100) + b"short"
        with BinaryReader(past_eof) as reader:
            assert fmt.probe(reader) is False

        # skip == 0xFFFFFFFF (overflow guard)
        overflow = VSD_MAGIC + struct.pack("<I", 0xFFFFFFFF) + b"data"
        with BinaryReader(overflow) as reader:
            assert fmt.probe(reader) is False

        # Probe works from file on disk as well
        vsd_path = tmp_path / "opening.vsd"
        vsd_path.write_bytes(valid_skip)
        with BinaryReader.open_file(vsd_path) as reader:
            assert fmt.probe(reader) is True

    def test_synthetic_open_list_read_no_skip(self, tmp_path: Path) -> None:
        payload = b"\x00\x00\x01\xba" + b"synthetic-mpeg-video-stream-01" * 4
        arc_path = tmp_path / "op_movie.vsd"
        arc_path.write_bytes(_build_vsd(payload))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "VSD/AI5WIN"
            assert len(arc) == 1
            entries = arc.entries()
            assert len(entries) == 1
            entry = entries[0]
            assert entry.name == "op_movie.mpg"
            assert entry.type == "video"
            assert entry.offset == 8
            assert entry.size == len(payload)
            assert entry.packed_size is None
            assert arc.read("op_movie.mpg") == payload

    def test_synthetic_open_list_read_with_skip(self, tmp_path: Path) -> None:
        skip_header = b"HDR\x00" + bytes(range(16))
        payload = b"\x00\x00\x01\xba" + b"mpeg-body-after-skip" * 3
        arc_path = tmp_path / "ending.vsd"
        arc_path.write_bytes(_build_vsd(payload, skip_bytes=skip_header))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "VSD/AI5WIN"
            assert len(arc) == 1
            entry = arc.entries()[0]
            assert entry.name == "ending.mpg"
            assert entry.type == "video"
            assert entry.offset == 8 + len(skip_header)
            assert entry.size == len(payload)
            assert entry.packed_size is None
            assert arc.read("ending.mpg") == payload

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = get_native_format("VSD/AI5WIN")
        assert fmt is not None

        cases = {
            "tiny.vsd": b"VSD1\x00\x00",
            "bad_magic.vsd": b"BAD!" + struct.pack("<I", 0) + b"payload",
            "skip_equals_size.vsd": VSD_MAGIC + struct.pack("<I", 12) + b"abcd",
            "skip_past_eof.vsd": VSD_MAGIC + struct.pack("<I", 9) + b"12345678",
            "skip_overflow.vsd": VSD_MAGIC + struct.pack("<I", 0xFFFFFFFF) + b"1234",
            "zero_payload.vsd": VSD_MAGIC + struct.pack("<I", 4) + b"1234",
        }

        for filename, data in cases.items():
            path = tmp_path / filename
            path.write_bytes(data)
            with BinaryReader.open_file(path) as reader:
                with pytest.raises(CorruptArchiveError):
                    fmt.list_entries(reader, path)

        # Corrupt entry bounds on read_entry
        valid_path = tmp_path / "valid.vsd"
        valid_path.write_bytes(_build_vsd(b"12345678"))
        with BinaryReader.open_file(valid_path) as reader:
            _, entries = fmt.list_entries(reader, valid_path)
            bad_entry = replace(entries[0], offset=100)
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, bad_entry)
            neg_entry = replace(entries[0], size=-1)
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, neg_entry)
            oversized_entry = replace(entries[0], size=999)
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, oversized_entry)

    @pytest.mark.bridge
    def test_bridge_parity(self, tmp_path: Path) -> None:
        skip_header = b"SKIP" + b"\x00" * 12
        payload = b"\x00\x00\x01\xba" + b"bridge-parity-video-data" * 5
        arc_path = tmp_path / "parity.vsd"
        arc_path.write_bytes(_build_vsd(payload, skip_bytes=skip_header))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = native_arc.read(native_entries[0].name)

        try:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert bridge_arc.format == "VSD/AI5WIN"
                bridge_entries = bridge_arc.entries()
                assert [e.name for e in bridge_entries] == [e.name for e in native_entries]
                bridge_data = bridge_arc.read(bridge_entries[0].name)
                assert hashlib.sha256(bridge_data).hexdigest() == hashlib.sha256(native_data).hexdigest()
        except UnsupportedFormatError:
            pytest.skip("GARbro bridge backend does not support or is unavailable for VSD/AI5WIN")
