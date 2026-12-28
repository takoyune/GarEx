"""Integration and hardening tests for pure-Python X[iks] IKS (NPSR) decoder."""

from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.iks import DEFAULT_XOR_KEY, ENTRY_RECORD_SIZE, HEADER_SIZE
from garex.errors import CorruptArchiveError


def _xor(data: bytes, key: int = DEFAULT_XOR_KEY) -> bytes:
    return bytes(b ^ key for b in data)


def _build_iks(entries: list[tuple[str, bytes]], key: int = DEFAULT_XOR_KEY) -> bytes:
    """Build a valid synthetic IKS (NPSR) archive."""
    count = len(entries)
    data_offset = HEADER_SIZE + count * ENTRY_RECORD_SIZE
    header = bytearray(b"NPSR" + struct.pack("<i", count) + b"\x00" * 8)
    index = bytearray()
    payloads = bytearray()

    cursor = data_offset
    for name, plain in entries:
        encoded_name = name.encode("cp932")
        name_len = min(0x17, len(encoded_name))
        record = bytearray(ENTRY_RECORD_SIZE)
        record[0] = name_len
        record[1 : 1 + name_len] = encoded_name[:name_len]
        struct.pack_into("<II", record, 0x1C, len(plain), cursor)
        index += record
        enc = _xor(plain, key)
        payloads += enc
        cursor += len(enc)

    return bytes(header + index + payloads)


def _build_raw_iks(
    count: int,
    records: list[tuple[int, bytes, int, int]],
    payload: bytes = b"",
    magic: bytes = b"NPSR",
) -> bytes:
    """Build an IKS archive with arbitrary (possibly corrupt) header/index values.

    Each record tuple is ``(name_len_byte, name_bytes, size, offset)``.
    """
    out = bytearray(magic + struct.pack("<i", count) + b"\x00" * 8)
    for name_len_byte, name_bytes, size, offset in records:
        rec = bytearray(ENTRY_RECORD_SIZE)
        rec[0] = name_len_byte
        truncated = name_bytes[: min(0x17, len(name_bytes))]
        rec[1 : 1 + len(truncated)] = truncated
        struct.pack_into("<II", rec, 0x1C, size, offset)
        out += rec
    out += payload
    return bytes(out)


class TestNativeIks:
    """Test suite for X[iks] IKS (NPSR) native format."""

    def test_registry_and_metadata(self) -> None:
        fmt = get_native_format("IKS")
        assert fmt is not None
        assert fmt.tag == "IKS"
        assert fmt.description == "X[iks] resource archive"
        assert fmt.extensions == ("iks",)
        assert fmt.aliases == ()
        assert fmt.can_write is False

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("IKS")
        assert fmt is not None
        backend = NativeBackend()

        # Wrong magic
        wrong_magic = tmp_path / "wrong.iks"
        wrong_magic.write_bytes(_build_raw_iks(1, [(3, b"a.b", 4, 0x38)], b"1234", magic=b"NOPE"))
        with BinaryReader.open_file(wrong_magic) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(wrong_magic) is None

        # Random bytes
        rand_file = tmp_path / "random.iks"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)

        # Truncated header (< 0x10 bytes)
        tiny = tmp_path / "tiny.iks"
        tiny.write_bytes(b"NPSR\x01\x00\x00\x00")
        with BinaryReader.open_file(tiny) as reader:
            assert not fmt.probe(reader)

        # Zero count
        zero = tmp_path / "zero.iks"
        zero.write_bytes(_build_raw_iks(0, []))
        with BinaryReader.open_file(zero) as reader:
            assert not fmt.probe(reader)

        # Negative count
        neg = tmp_path / "neg.iks"
        neg.write_bytes(_build_raw_iks(-1, []))
        with BinaryReader.open_file(neg) as reader:
            assert not fmt.probe(reader)

        # Count exceeds upper bound (0xFFFFF)
        huge = tmp_path / "huge.iks"
        huge.write_bytes(_build_raw_iks(0x100000, []))
        with BinaryReader.open_file(huge) as reader:
            assert not fmt.probe(reader)

        # Index extends past EOF
        trunc_idx = tmp_path / "trunc_idx.iks"
        trunc_idx.write_bytes(_build_raw_iks(3, [(4, b"test", 4, 0x88)]))
        with BinaryReader.open_file(trunc_idx) as reader:
            assert not fmt.probe(reader)

    def test_synthetic_open_list_read_and_name_clamping(self, tmp_path: Path) -> None:
        p0 = b"hello IKS decrypted payload!"
        p1 = b"\x89PNG\r\n\x1a\n" + bytes(range(32))
        p2 = b""
        long_name = "a" * 30  # exceeds 0x17 byte limit
        jp_name = "テスト.txt"

        arc_path = tmp_path / "sample.iks"
        raw = _build_iks([(jp_name, p0), (long_name, p1), ("empty.bin", p2)])
        arc_path.write_bytes(raw)

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "IKS"
            entries = arc.entries()
            assert len(entries) == 3

            assert entries[0].name == jp_name
            assert entries[0].size == len(p0)
            assert entries[0].offset == HEADER_SIZE + 3 * ENTRY_RECORD_SIZE
            assert arc.read(entries[0].name) == p0

            # Clamped to 0x17 = 23 bytes
            assert entries[1].name == "a" * 0x17
            assert entries[1].size == len(p1)
            assert arc.read(entries[1].name) == p1

            assert entries[2].name == "empty.bin"
            assert entries[2].size == 0
            assert arc.read(entries[2].name) == b""

    def test_corrupt_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("IKS")
        assert fmt is not None

        # Wrong magic directly to list_entries
        bad_magic = tmp_path / "bad_magic.iks"
        bad_magic.write_bytes(_build_raw_iks(1, [(3, b"a.b", 4, 0x38)], b"abcd", magic=b"XXXX"))
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Truncated header directly to list_entries
        short_hdr = tmp_path / "short.iks"
        short_hdr.write_bytes(b"NPSR\x01\x00")
        with BinaryReader.open_file(short_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short_hdr)

        # Count exceeds upper bound
        insane = tmp_path / "insane.iks"
        insane.write_bytes(_build_raw_iks(0x100001, []))
        with BinaryReader.open_file(insane) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, insane)

        # Offset overlaps index table
        overlap = tmp_path / "overlap.iks"
        overlap.write_bytes(_build_raw_iks(1, [(4, b"a.tx", 4, 0x10)], b"1234"))
        with BinaryReader.open_file(overlap) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, overlap)

        # Offset + size extends beyond EOF
        oob = tmp_path / "oob.iks"
        oob.write_bytes(_build_raw_iks(1, [(4, b"a.tx", 100, 0x38)], b"short"))
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # name_length byte > 0x17 must be safely clamped to 0x17, not crash
        clamped = tmp_path / "clamped.iks"
        clamped.write_bytes(
            _build_raw_iks(1, [(0xFF, b"b" * 0x17, 4, 0x38)], _xor(b"okay"))
        )
        with BinaryReader.open_file(clamped) as reader:
            _, entries = fmt.list_entries(reader, clamped)
            assert len(entries) == 1
            assert entries[0].name == "b" * 0x17
            assert fmt.read_entry(reader, entries[0]) == b"okay"

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        arc_path = tmp_path / "parity.iks"
        arc_path.write_bytes(
            _build_iks(
                [
                    ("alpha.txt", b"bridge parity payload alpha"),
                    ("beta.bin", bytes(range(64))),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "IKS"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert be.size == ne.size
                assert bridge_arc.read(be.name) == native_data[ne.name]
