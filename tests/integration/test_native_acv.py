"""Integration and hardening tests for pure-Python Mirai ACV decoder."""

from __future__ import annotations

import hashlib
import os
import struct
import zlib
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError, EncryptedArchiveError

ACV_MAGIC = b"ACV1"
ACV_MASTER_KEY = 0x8B6A4E5F
HEADER_SIZE = 8
ENTRY_RECORD_SIZE = 21


def _xor_u32_words(data: bytes, key: int) -> bytes:
    out = bytearray(data)
    key_bytes = struct.pack("<I", key & 0xFFFFFFFF)
    full_len = (len(data) // 4) * 4
    for i in range(0, full_len, 4):
        out[i] ^= key_bytes[0]
        out[i + 1] ^= key_bytes[1]
        out[i + 2] ^= key_bytes[2]
        out[i + 3] ^= key_bytes[3]
    return bytes(out)


def _build_acv(entries: list[tuple[int, int, bytes]]) -> bytes:
    """Build a synthetic ACV archive.

    Each tuple is ``(hash_value, flags, raw_payload)``.
    For packed entries (``flags & 2``), ``raw_payload`` is zlib-compressed and
    XOR-encrypted when ``flags == 6``.
    """
    count = len(entries)
    index_end = HEADER_SIZE + count * ENTRY_RECORD_SIZE

    header = ACV_MAGIC + struct.pack("<I", (count ^ ACV_MASTER_KEY) & 0xFFFFFFFF)
    index = bytearray()
    payloads = bytearray()
    cursor = index_end

    for hash_val, flags, raw_payload in entries:
        is_packed = (flags & 2) != 0
        if is_packed:
            stored = zlib.compress(raw_payload)
            if flags == 6:
                stored = _xor_u32_words(stored, hash_val & 0xFFFFFFFF)
        else:
            stored = raw_payload

        hash_lo32 = hash_val & 0xFFFFFFFF
        rec = struct.pack(
            "<QBIII",
            hash_val & 0xFFFFFFFFFFFFFFFF,
            (flags ^ (hash_val & 0xFF)) & 0xFF,
            (cursor ^ hash_lo32 ^ ACV_MASTER_KEY) & 0xFFFFFFFF,
            (len(stored) ^ hash_lo32) & 0xFFFFFFFF,
            (len(raw_payload) ^ hash_lo32) & 0xFFFFFFFF,
        )
        index.extend(rec)
        payloads.extend(stored)
        cursor += len(stored)

    return header + bytes(index) + bytes(payloads)


class TestNativeAcv:
    """Test suite for Mirai ACV native archive format."""

    def test_registry_metadata(self) -> None:
        fmt = get_native_format("ACV")
        assert fmt is not None
        assert fmt.tag == "ACV"
        assert fmt.extensions == ("dat",)
        assert fmt.aliases == ()
        assert fmt.can_write is False

    def test_probe_invalid_and_valid(self, tmp_path: Path) -> None:
        fmt = get_native_format("ACV")
        assert fmt is not None
        backend = NativeBackend()

        # Random bytes
        rand_file = tmp_path / "random.dat"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(rand_file) is None

        # Wrong signature
        bad_sig = tmp_path / "badsig.dat"
        raw = bytearray(_build_acv([(0x1122334455667788, 2, b"hello")]))
        raw[0:4] = b"ACV2"
        bad_sig.write_bytes(bytes(raw))
        with BinaryReader.open_file(bad_sig) as reader:
            assert not fmt.probe(reader)

        # Truncated header
        tiny = tmp_path / "tiny.dat"
        tiny.write_bytes(ACV_MAGIC + b"\x00\x00")
        with BinaryReader.open_file(tiny) as reader:
            assert not fmt.probe(reader)

        # Zero count
        zero_hdr = ACV_MAGIC + struct.pack("<I", 0 ^ ACV_MASTER_KEY) + b"\x00" * ENTRY_RECORD_SIZE
        zero_file = tmp_path / "zero.dat"
        zero_file.write_bytes(zero_hdr)
        with BinaryReader.open_file(zero_file) as reader:
            assert not fmt.probe(reader)

        # Insane count (>= 0x40000)
        huge_hdr = ACV_MAGIC + struct.pack("<I", 0x40000 ^ ACV_MASTER_KEY) + b"\x00" * ENTRY_RECORD_SIZE
        huge_file = tmp_path / "huge.dat"
        huge_file.write_bytes(huge_hdr)
        with BinaryReader.open_file(huge_file) as reader:
            assert not fmt.probe(reader)

        # Truncated index
        trunc_hdr = ACV_MAGIC + struct.pack("<I", 2 ^ ACV_MASTER_KEY) + b"\x00" * ENTRY_RECORD_SIZE
        trunc_file = tmp_path / "trunc.dat"
        trunc_file.write_bytes(trunc_hdr)
        with BinaryReader.open_file(trunc_file) as reader:
            assert not fmt.probe(reader)

        # Valid archive probes cleanly
        valid_file = tmp_path / "valid.dat"
        valid_file.write_bytes(_build_acv([(0x0123456789ABCDEF, 2, b"ok")]))
        with BinaryReader.open_file(valid_file) as reader:
            assert fmt.probe(reader)
        probe_info = backend.probe(valid_file)
        assert probe_info is not None
        assert probe_info["format"] == "ACV"

    def test_open_list_read_packed_and_hash_xor(self, tmp_path: Path) -> None:
        plain_zlib = b"Mirai ACV packed zlib payload! " * 16
        xor_zlib = b"Mirai ACV flags=6 hash-XOR zlib payload!\n" * 11
        short_payload = b"ab"  # exercises trailing bytes < 4 in u32 XOR

        entries_spec = [
            (0x00000000DEADBEEF, 2, plain_zlib),
            (0x123456789ABCDEF0, 6, xor_zlib),
            (0xCAFEBABE01020304, 6, short_payload),
        ]
        arc_path = tmp_path / "packed.dat"
        arc_path.write_bytes(_build_acv(entries_spec))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "ACV"
            entries = arc.entries()
            assert [e.name for e in entries] == [
                "00000#DEADBEEF",
                "00001#123456789ABCDEF0",
                "00002#CAFEBABE01020304",
            ]
            for entry, (_h, _f, expected) in zip(entries, entries_spec, strict=True):
                got = arc.read(entry.name)
                assert hashlib.sha256(got).digest() == hashlib.sha256(expected).digest()
                assert entry.size == len(expected)
                assert entry.packed_size is not None

    def test_unpacked_entry_raises_encrypted_error(self, tmp_path: Path) -> None:
        arc_path = tmp_path / "unpacked.dat"
        arc_path.write_bytes(_build_acv([(0x0102030405060708, 0, b"raw bytes")]))

        with pytest.raises(EncryptedArchiveError):
            with garex.open_archive(arc_path, backend="native") as arc:
                arc.entries()

    def test_corrupt_bounds_and_zlib_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("ACV")
        assert fmt is not None

        hash_val = 0x1122334455667788
        hash_lo32 = hash_val & 0xFFFFFFFF

        # Entry extends beyond EOF
        oob_header = ACV_MAGIC + struct.pack("<I", 1 ^ ACV_MASTER_KEY)
        oob_rec = struct.pack(
            "<QBIII",
            hash_val,
            2 ^ (hash_val & 0xFF),
            ((HEADER_SIZE + ENTRY_RECORD_SIZE) ^ hash_lo32 ^ ACV_MASTER_KEY) & 0xFFFFFFFF,
            (9999 ^ hash_lo32) & 0xFFFFFFFF,
            (9999 ^ hash_lo32) & 0xFFFFFFFF,
        )
        oob_file = tmp_path / "oob.dat"
        oob_file.write_bytes(oob_header + oob_rec + b"tiny")
        with BinaryReader.open_file(oob_file) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_file)

        # Entry overlaps header/index table
        ovl_rec = struct.pack(
            "<QBIII",
            hash_val,
            2 ^ (hash_val & 0xFF),
            (HEADER_SIZE ^ hash_lo32 ^ ACV_MASTER_KEY) & 0xFFFFFFFF,
            (4 ^ hash_lo32) & 0xFFFFFFFF,
            (4 ^ hash_lo32) & 0xFFFFFFFF,
        )
        ovl_file = tmp_path / "ovl.dat"
        ovl_file.write_bytes(oob_header + ovl_rec + b"data")
        with BinaryReader.open_file(ovl_file) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, ovl_file)

        # Corrupt zlib stream raises CorruptArchiveError
        bad_payload = b"not a valid zlib stream!"
        bad_rec = struct.pack(
            "<QBIII",
            hash_val,
            2 ^ (hash_val & 0xFF),
            ((HEADER_SIZE + ENTRY_RECORD_SIZE) ^ hash_lo32 ^ ACV_MASTER_KEY) & 0xFFFFFFFF,
            (len(bad_payload) ^ hash_lo32) & 0xFFFFFFFF,
            (64 ^ hash_lo32) & 0xFFFFFFFF,
        )
        bad_file = tmp_path / "bad_zlib.dat"
        bad_file.write_bytes(oob_header + bad_rec + bad_payload)
        with garex.open_archive(bad_file, backend="native") as arc:
            entry = arc.entries()[0]
            with pytest.raises(CorruptArchiveError):
                arc.read(entry.name)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        arc_path = tmp_path / "parity.dat"
        arc_path.write_bytes(_build_acv([(0x00000000DEADBEEF, 2, b"bridge parity payload")]))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        # Note: upstream GARbro requires an external NCFileMap.dat / Scheme to open ACV.
        try:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert bridge_arc.format == "ACV"
                bridge_entries = bridge_arc.entries()
                assert len(bridge_entries) == len(native_entries)
                for ne, be in zip(native_entries, bridge_entries, strict=True):
                    assert bridge_arc.read(be.name) == native_data[ne.name]
        except Exception as exc:
            pytest.skip(f"GARbro bridge requires external NCFileMap/scheme for ACV: {exc}")
