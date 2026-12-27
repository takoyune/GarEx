"""Integration and hardening tests for pure-Python AliceSoft System 4 ALK decoder."""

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


def _build_alk(entries: list[tuple[int, bytes] | None]) -> bytes:
    """Build a valid synthetic ALK0 archive.

    Each element is either ``(slot_offset_override_or_unused, payload)`` when
    we pass ``(offset, size)`` explicitly via ``_build_raw_alk``, or ``None``
    to emit a zero-size skipped index slot.
    """
    count = len(entries)
    index_end = 8 + count * 8
    header = bytearray(b"ALK0" + struct.pack("<i", count))
    index = bytearray()
    data = bytearray()

    cursor = index_end
    for item in entries:
        if item is None:
            index += struct.pack("<II", 0, 0)
            continue
        _unused, payload = item
        size = len(payload)
        offset = cursor if size > 0 else 0
        index += struct.pack("<II", offset, size)
        data += payload
        cursor += size

    return bytes(header + index + data)


def _build_raw_alk(count: int, records: list[tuple[int, int]], payload: bytes = b"") -> bytes:
    """Build an ALK0 archive with arbitrary (possibly corrupt) header/index values."""
    out = bytearray(b"ALK0" + struct.pack("<i", count))
    for offset, size in records:
        out += struct.pack("<II", offset, size)
    out += payload
    return bytes(out)


class TestNativeAliceSoftAlk:
    """Test suite for AliceSoft System 4 ALK native format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("ALK")
        assert fmt is not None
        assert fmt.tag == "ALK"
        assert fmt.extensions == ("alk",)
        assert fmt.can_write is False
        assert get_native_format("ALICESOFT/ALK") is fmt
        assert get_native_format("ALK0") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("ALK")
        assert fmt is not None
        backend = NativeBackend()

        # Random / wrong magic
        wrong_magic = tmp_path / "wrong.alk"
        wrong_magic.write_bytes(b"NOPE" + struct.pack("<i", 1) + struct.pack("<II", 16, 4) + b"1234")
        with BinaryReader.open_file(wrong_magic) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(wrong_magic) is None

        # Deterministic pseudo-random bytes
        rand_file = tmp_path / "random.alk"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)

        # Truncated header (< 8 bytes)
        tiny_file = tmp_path / "tiny.alk"
        tiny_file.write_bytes(b"ALK0\x01\x00")
        with BinaryReader.open_file(tiny_file) as reader:
            assert not fmt.probe(reader)

        # Zero count
        zero_count = tmp_path / "zero.alk"
        zero_count.write_bytes(_build_raw_alk(0, []))
        with BinaryReader.open_file(zero_count) as reader:
            assert not fmt.probe(reader)

        # Negative count
        neg_count = tmp_path / "neg.alk"
        neg_count.write_bytes(_build_raw_alk(-5, []))
        with BinaryReader.open_file(neg_count) as reader:
            assert not fmt.probe(reader)

        # Insane count (>= 0x40000)
        huge_count = tmp_path / "huge.alk"
        huge_count.write_bytes(_build_raw_alk(0x40000, []))
        with BinaryReader.open_file(huge_count) as reader:
            assert not fmt.probe(reader)

        # Index table truncated past EOF
        trunc_idx = tmp_path / "trunc_idx.alk"
        trunc_idx.write_bytes(_build_raw_alk(4, [(40, 4)]))
        with BinaryReader.open_file(trunc_idx) as reader:
            assert not fmt.probe(reader)

    def test_synthetic_open_list_read(self, tmp_path: Path) -> None:
        p0 = b"hello ALK0 entry zero"
        p2 = b"\x89PNG\r\n\x1a\n" + b"payload-two"
        arc_path = tmp_path / "sample.alk"
        arc_path.write_bytes(_build_alk([(0, p0), None, (0, p2)]))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "ALK"
            entries = arc.entries()
            assert len(entries) == 2

            assert entries[0].name == "sample#0000"
            assert entries[0].size == len(p0)
            assert entries[0].offset == 8 + 3 * 8

            assert entries[1].name == "sample#0002"
            assert entries[1].size == len(p2)
            assert entries[1].offset == 8 + 3 * 8 + len(p0)

            assert arc.read("sample#0000") == p0
            assert arc.read("sample#0002") == p2

    def test_corrupt_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("ALK")
        assert fmt is not None

        # Wrong magic directly to list_entries
        bad_magic = tmp_path / "bad_magic.alk"
        bad_magic.write_bytes(b"XXXX\x01\x00\x00\x00\x10\x00\x00\x00\x04\x00\x00\x00abcd")
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Truncated header directly to list_entries
        short_hdr = tmp_path / "short.alk"
        short_hdr.write_bytes(b"ALK0")
        with BinaryReader.open_file(short_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short_hdr)

        # Count exceeds insane upper bound
        insane_cnt = tmp_path / "insane.alk"
        insane_cnt.write_bytes(_build_raw_alk(0x50000, []))
        with BinaryReader.open_file(insane_cnt) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, insane_cnt)

        # Offset overlaps index table
        overlap = tmp_path / "overlap.alk"
        overlap.write_bytes(_build_raw_alk(1, [(8, 4)], b"1234"))
        with BinaryReader.open_file(overlap) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, overlap)

        # Offset + size extends beyond EOF
        oob = tmp_path / "oob.alk"
        oob.write_bytes(_build_raw_alk(1, [(16, 100)], b"short"))
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        p0 = b"bridge parity payload A"
        p1 = b"bridge parity payload B" * 4
        arc_path = tmp_path / "parity.alk"
        arc_path.write_bytes(_build_alk([(0, p0), None, (0, p1)]))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "ALK"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.size == ne.size
                assert bridge_arc.read(be.name) == native_data[ne.name]
