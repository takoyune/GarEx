"""Integration and hardening tests for pure-Python BlackRainbow CCF (.pak) format."""

from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

CCF_MAGIC = b'CCf"'


def _build_ccf(payloads: list[bytes]) -> bytes:
    """Build a valid synthetic BlackRainbow CCF archive."""
    count = len(payloads)
    header = struct.pack("<4si", CCF_MAGIC, count)
    index = bytearray()
    data = bytearray()

    rel_offset = 0
    for payload in payloads:
        index += struct.pack("<I", rel_offset)
        data += payload
        rel_offset += len(payload)

    return header + bytes(index) + bytes(data)


def _build_raw_ccf(count: int, offsets: list[int], payload: bytes = b"") -> bytes:
    """Build a CCF archive with arbitrary (possibly corrupt) header/index values."""
    out = bytearray(struct.pack("<4si", CCF_MAGIC, count))
    for offset in offsets:
        out += struct.pack("<I", offset)
    out += payload
    return bytes(out)


class TestNativeBlackRainbowCcf:
    """Test suite for BlackRainbow CCF native archive format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("CCF")
        assert fmt is not None
        assert fmt.tag == "CCF"
        assert fmt.extensions == ("pak",)
        assert fmt.aliases == ("BLACKRAINBOW/CCF",)
        assert fmt.can_write is True
        assert get_native_format("BLACKRAINBOW/CCF") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("CCF")
        assert fmt is not None
        backend = NativeBackend()

        # Wrong magic
        wrong_magic = tmp_path / "wrong.pak"
        wrong_magic.write_bytes(b"NOPE" + struct.pack("<iI", 1, 0) + b"1234")
        with BinaryReader.open_file(wrong_magic) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(wrong_magic) is None

        # Random bytes
        rand_file = tmp_path / "random.pak"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)

        # Truncated header (< 8 bytes) and header-only (< 12 bytes)
        for size in (0, 3, 4, 7, 8, 11):
            tiny_file = tmp_path / f"tiny_{size}.pak"
            tiny_file.write_bytes((CCF_MAGIC + struct.pack("<iI", 1, 0))[:size])
            with BinaryReader.open_file(tiny_file) as reader:
                assert not fmt.probe(reader)

        # Invalid counts
        for count in (0, -1, 0x40000):
            bad_cnt = tmp_path / f"bad_cnt_{count}.pak"
            bad_cnt.write_bytes(_build_raw_ccf(count, [0], b"data"))
            with BinaryReader.open_file(bad_cnt) as reader:
                assert not fmt.probe(reader)

        # Truncated index table
        trunc_idx = tmp_path / "trunc_idx.pak"
        trunc_idx.write_bytes(_build_raw_ccf(4, [0, 4], b"1234"))
        with BinaryReader.open_file(trunc_idx) as reader:
            assert not fmt.probe(reader)

        # First entry offset >= file_size
        first_oob = tmp_path / "first_oob.pak"
        first_oob.write_bytes(_build_raw_ccf(1, [4], b"1234"))
        with BinaryReader.open_file(first_oob) as reader:
            assert not fmt.probe(reader)

        # Non-monotonic last entry offset
        non_mono = tmp_path / "non_mono.pak"
        non_mono.write_bytes(_build_raw_ccf(2, [4, 0], b"12345678"))
        with BinaryReader.open_file(non_mono) as reader:
            assert not fmt.probe(reader)

        # Last entry offset >= file_size
        last_oob = tmp_path / "last_oob.pak"
        last_oob.write_bytes(_build_raw_ccf(2, [0, 8], b"12345678"))
        with BinaryReader.open_file(last_oob) as reader:
            assert not fmt.probe(reader)

    def test_synthetic_open_list_read(self, tmp_path: Path) -> None:
        p0 = b"OggS\x00\x02audio-clip-zero"
        p1 = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"clip-one"
        p2 = b"voice-payload-two" * 3
        arc_path = tmp_path / "voice.pak"
        arc_path.write_bytes(_build_ccf([p0, p1, p2]))

        backend = NativeBackend()
        probe_res = backend.probe(arc_path)
        assert probe_res is not None
        assert probe_res["format"] == "CCF"

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "CCF"
            entries = arc.entries()
            assert len(entries) == 3

            base_offset = 8 + 3 * 4
            assert entries[0].name == "voice#0000"
            assert entries[0].size == len(p0)
            assert entries[0].offset == base_offset
            assert entries[0].type == "audio"

            assert entries[1].name == "voice#0001"
            assert entries[1].size == len(p1)
            assert entries[1].offset == base_offset + len(p0)

            assert entries[2].name == "voice#0002"
            assert entries[2].size == len(p2)
            assert entries[2].offset == base_offset + len(p0) + len(p1)

            assert arc.read("voice#0000") == p0
            assert arc.read("voice#0001") == p1
            assert arc.read("voice#0002") == p2

    def test_corrupt_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("CCF")
        assert fmt is not None

        # Wrong magic directly to list_entries
        bad_magic = tmp_path / "bad_magic.pak"
        bad_magic.write_bytes(b"XXXX\x01\x00\x00\x00\x00\x00\x00\x00abcd")
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Truncated header
        short_hdr = tmp_path / "short.pak"
        short_hdr.write_bytes(CCF_MAGIC)
        with BinaryReader.open_file(short_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short_hdr)

        # Insane count
        insane_cnt = tmp_path / "insane.pak"
        insane_cnt.write_bytes(_build_raw_ccf(0x50000, []))
        with BinaryReader.open_file(insane_cnt) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, insane_cnt)

        # Truncated index table
        trunc_idx = tmp_path / "trunc_idx.pak"
        trunc_idx.write_bytes(_build_raw_ccf(3, [0, 4]))
        with BinaryReader.open_file(trunc_idx) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_idx)

        # Entry offset >= EOF
        oob = tmp_path / "oob.pak"
        oob.write_bytes(_build_raw_ccf(2, [0, 10], b"short"))
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # Decreasing offsets (would produce negative entry size)
        decreasing = tmp_path / "decreasing.pak"
        decreasing.write_bytes(_build_raw_ccf(2, [4, 2], b"0123456789"))
        with BinaryReader.open_file(decreasing) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, decreasing)

    def test_roundtrip_create_open_read(self, tmp_path: Path) -> None:
        fmt = get_native_format("CCF")
        assert fmt is not None

        src_dir = tmp_path / "src"
        src_dir.mkdir()
        files = ["00.bin", "01.bin", "02.bin"]
        payloads = [
            b"first ccf entry payload",
            b"\x00\x01\x02\x03" * 16,
            b"final ccf audio payload",
        ]
        for fname, data in zip(files, payloads, strict=True):
            (src_dir / fname).write_bytes(data)

        out_pak = tmp_path / "created.pak"
        with out_pak.open("wb") as fp:
            fmt.create(fp, files, base_dir=src_dir)

        with garex.open_archive(out_pak, backend="native") as arc:
            assert arc.format == "CCF"
            entries = arc.entries()
            assert len(entries) == len(payloads)
            for idx, (entry, expected) in enumerate(zip(entries, payloads, strict=True)):
                assert entry.name == f"created#{idx:04d}"
                assert entry.size == len(expected)
                assert arc.read(entry.name) == expected

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = get_native_format("CCF")
        assert fmt is not None

        out_pak = tmp_path / "invalid.pak"
        with out_pak.open("wb") as fp:
            with pytest.raises(ValueError, match="count"):
                fmt.create(fp, [], base_dir=tmp_path)

        empty_file = tmp_path / "empty.bin"
        empty_file.write_bytes(b"")
        with out_pak.open("wb") as fp:
            with pytest.raises(ValueError, match="empty"):
                fmt.create(fp, ["empty.bin"], base_dir=tmp_path)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        p0 = b"bridge parity payload A" * 3
        p1 = b"bridge parity payload B" * 5
        arc_path = tmp_path / "parity.pak"
        arc_path.write_bytes(_build_ccf([p0, p1]))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = [native_arc.read(e.name) for e in native_entries]

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "CCF"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for be, expected in zip(bridge_entries, native_data, strict=True):
                assert be.size == len(expected)
                assert bridge_arc.read(be.name) == expected
