"""Integration, round-trip, and hardening tests for pure-Python FrontWing FLT decoder."""

from __future__ import annotations

import os
import struct
import zlib
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

FLT_MAGIC = b"LIB_PACKDATA0000"
HEADER_SIZE = 0x100
ENTRY_RECORD_SIZE = 0x100
NAME_FIELD_SIZE = 0xE8

# Exact permutation from FrontWing/ArcFLT.cs (DefaultNameKey)
DEFAULT_NAME_KEY = bytes(
    [
        0x00, 0x16, 0xC9, 0x4A, 0x91, 0x04, 0x5E, 0x20, 0x33, 0x14, 0x4B, 0x8A, 0x0A, 0x70, 0x9F, 0x36,
        0xAF, 0x0D, 0x93, 0xB0, 0x2B, 0xFE, 0x29, 0x72, 0x94, 0x99, 0x9B, 0xED, 0xCE, 0xC4, 0xF1, 0xF4,
        0x9C, 0x1B, 0xE0, 0x02, 0x87, 0x82, 0x47, 0xDF, 0xF3, 0xA9, 0xDC, 0xEF, 0x3B, 0xB9, 0xC5, 0x83,
        0xD8, 0x0F, 0x9A, 0xE2, 0xBD, 0x28, 0x9E, 0xAB, 0xB7, 0x3F, 0x75, 0x63, 0x2A, 0x5D, 0x05, 0x4E,
        0x1F, 0xCF, 0x61, 0xAA, 0x10, 0x77, 0xCC, 0x90, 0xD5, 0x43, 0xA6, 0xEC, 0x88, 0x08, 0x97, 0x7A,
        0xF5, 0x42, 0xBA, 0x3A, 0xF6, 0x7D, 0x8F, 0xB5, 0x18, 0x76, 0x40, 0x6D, 0xAC, 0x19, 0x1D, 0x4D,
        0x38, 0x03, 0x8C, 0x01, 0x7B, 0xE7, 0xB3, 0x2F, 0x67, 0xF8, 0x6A, 0x13, 0xAD, 0xF0, 0x5B, 0x7C,
        0x24, 0x6B, 0xC6, 0xC0, 0x06, 0x89, 0x71, 0xDD, 0x23, 0x11, 0x09, 0x1A, 0xF9, 0xC2, 0x31, 0xB1,
        0xBE, 0x8B, 0x6E, 0xFA, 0x48, 0x52, 0xDA, 0x17, 0x21, 0xD9, 0x60, 0x78, 0xA4, 0xA8, 0x26, 0x79,
        0x5C, 0x41, 0xBF, 0xD4, 0x3C, 0x1E, 0x86, 0xA7, 0x6F, 0xB8, 0x2C, 0xD2, 0x57, 0x56, 0x58, 0x66,
        0xE4, 0xCA, 0x55, 0x44, 0xE8, 0x85, 0x53, 0x96, 0x7F, 0x68, 0xC7, 0x73, 0x4C, 0xE6, 0x12, 0xB6,
        0x98, 0xBC, 0xAE, 0xEE, 0xA0, 0xFC, 0x69, 0x62, 0xC1, 0xE3, 0xB2, 0x95, 0xE9, 0x46, 0xCD, 0xD0,
        0x50, 0x15, 0x9D, 0x51, 0x30, 0x5A, 0x64, 0xF7, 0x8E, 0x07, 0xBB, 0xC8, 0xA2, 0x3E, 0xD3, 0x39,
        0xA5, 0x49, 0x5F, 0x3D, 0xD1, 0xCB, 0x0E, 0x54, 0xC3, 0x4F, 0x8D, 0x84, 0xDB, 0x2D, 0x0B, 0xD7,
        0x92, 0x7E, 0xE1, 0xEB, 0x81, 0xFD, 0x25, 0xEA, 0x2E, 0xB4, 0xD6, 0x37, 0xA1, 0xE5, 0x6C, 0x1C,
        0x22, 0x45, 0xF2, 0x65, 0x74, 0x34, 0x35, 0xDE, 0x59, 0x27, 0xA3, 0xFB, 0x0C, 0x80, 0x32, 0xFF,
    ]
)

_ENCRYPT_NAME_KEY = bytearray(256)
for _i, _v in enumerate(DEFAULT_NAME_KEY):
    _ENCRYPT_NAME_KEY[_v] = _i
_ENCRYPT_NAME_KEY_BYTES = bytes(_ENCRYPT_NAME_KEY)


def _entry_key(offset: int) -> int:
    key = offset & 0xFFFFFFFFFFFFFFFF
    return (
        key
        ^ (key >> 8)
        ^ (key >> 16)
        ^ (key >> 24)
        ^ (key >> 32)
        ^ (key >> 40)
        ^ (key >> 48)
        ^ (key >> 56)
    ) & 0xFF


def _build_flt(
    entries: list[tuple[str, bytes, bool, bool]],
    *,
    encrypt_index: bool = False,
) -> bytes:
    """Build a synthetic FrontWing FLT archive.

    Each tuple is (name, raw_payload, compress, encrypt_payload).
    """
    count = len(entries)
    index_end = HEADER_SIZE + count * ENTRY_RECORD_SIZE

    header = bytearray(HEADER_SIZE)
    header[0:16] = FLT_MAGIC
    struct.pack_into("<i", header, 0x14, count)
    struct.pack_into("<i", header, 0x1C, 1 if encrypt_index else 0)

    index = bytearray()
    payloads = bytearray()
    cursor = index_end

    for name, raw_payload, compress, encrypt_payload in entries:
        encoded_name = name.encode("utf-16-le")
        assert len(encoded_name) <= NAME_FIELD_SIZE - 2
        stored = zlib.compress(raw_payload) if compress else raw_payload
        if encrypt_payload:
            key = _entry_key(cursor)
            stored = bytes(b ^ key for b in stored)

        rec = bytearray(ENTRY_RECORD_SIZE)
        rec[0 : len(encoded_name)] = encoded_name
        rec[0xEA] = 1 if compress else 0
        rec[0xEB] = 1 if encrypt_payload else 0
        struct.pack_into("<IIq", rec, 0xF0, len(stored), len(raw_payload), cursor)
        index.extend(rec)
        payloads.extend(stored)
        cursor += len(stored)

    if encrypt_index:
        index = bytearray(bytes(index).translate(_ENCRYPT_NAME_KEY_BYTES))

    return bytes(header + index + payloads)


class TestNativeFlt:
    """Test suite for FrontWing FLT native archive format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("FLT")
        assert fmt is not None
        assert fmt.tag == "FLT"
        assert fmt.extensions == ("flt",)
        assert fmt.can_write is True
        assert get_native_format("FRONTWING/FLT") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("FLT")
        assert fmt is not None
        backend = NativeBackend()

        # Random bytes
        rand_file = tmp_path / "random.flt"
        rand_file.write_bytes(os.urandom(1024))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(rand_file) is None

        # Wrong magic
        wrong_magic = tmp_path / "wrong.flt"
        bad = bytearray(_build_flt([("a.txt", b"hi", False, False)]))
        bad[0:16] = b"LIB_NOTPACK00000"
        wrong_magic.write_bytes(bytes(bad))
        with BinaryReader.open_file(wrong_magic) as reader:
            assert not fmt.probe(reader)

        # Truncated header
        tiny_file = tmp_path / "tiny.flt"
        tiny_file.write_bytes(FLT_MAGIC + b"\x00" * 16)
        with BinaryReader.open_file(tiny_file) as reader:
            assert not fmt.probe(reader)

        # Zero count
        zero_hdr = bytearray(HEADER_SIZE)
        zero_hdr[0:16] = FLT_MAGIC
        struct.pack_into("<i", zero_hdr, 0x14, 0)
        zero_file = tmp_path / "zero.flt"
        zero_file.write_bytes(bytes(zero_hdr) + b"\x00" * ENTRY_RECORD_SIZE)
        with BinaryReader.open_file(zero_file) as reader:
            assert not fmt.probe(reader)

        # Insane count
        huge_hdr = bytearray(HEADER_SIZE)
        huge_hdr[0:16] = FLT_MAGIC
        struct.pack_into("<i", huge_hdr, 0x14, 0x40000)
        huge_file = tmp_path / "huge.flt"
        huge_file.write_bytes(bytes(huge_hdr) + b"\x00" * ENTRY_RECORD_SIZE)
        with BinaryReader.open_file(huge_file) as reader:
            assert not fmt.probe(reader)

        # Index truncated
        trunc_hdr = bytearray(HEADER_SIZE)
        trunc_hdr[0:16] = FLT_MAGIC
        struct.pack_into("<i", trunc_hdr, 0x14, 2)
        trunc_file = tmp_path / "trunc.flt"
        trunc_file.write_bytes(bytes(trunc_hdr) + b"\x00" * ENTRY_RECORD_SIZE)
        with BinaryReader.open_file(trunc_file) as reader:
            assert not fmt.probe(reader)

        # Valid plain & encrypted archives pass probe
        valid_file = tmp_path / "valid.flt"
        valid_file.write_bytes(_build_flt([("test.txt", b"hello", False, False)]))
        with BinaryReader.open_file(valid_file) as reader:
            assert fmt.probe(reader)
        probe_info = backend.probe(valid_file)
        assert probe_info is not None
        assert probe_info["format"] == "FLT"

        valid_enc = tmp_path / "valid_enc.flt"
        valid_enc.write_bytes(_build_flt([("enc.txt", b"secret", True, True)], encrypt_index=True))
        with BinaryReader.open_file(valid_enc) as reader:
            assert fmt.probe(reader)

    def test_open_list_read_all_combinations(self, tmp_path: Path) -> None:
        plain_data = b"Plain uncompressed FrontWing payload"
        zlib_data = b"Compressed repeating payload! " * 32
        xor_data = b"\x01\x02\x03\x04\xFE\xED\xFA\xCE" * 8
        both_data = b"Encrypted and compressed FrontWing data.\n" * 24
        empty_data = b""

        arc_path = tmp_path / "combos.flt"
        arc_path.write_bytes(
            _build_flt(
                [
                    ("plain.txt", plain_data, False, False),
                    ("sub/compressed.txt", zlib_data, True, False),
                    ("sub/encrypted.bin", xor_data, False, True),
                    ("sub/日本語.dat", both_data, True, True),
                    ("empty.bin", empty_data, False, False),
                ],
                encrypt_index=True,
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "FLT"
            entries = arc.entries()
            assert [e.name for e in entries] == [
                "plain.txt",
                "sub/compressed.txt",
                "sub/encrypted.bin",
                "sub/日本語.dat",
                "empty.bin",
            ]
            assert arc.read("plain.txt") == plain_data
            assert arc.read("sub/compressed.txt") == zlib_data
            assert arc.read("sub/encrypted.bin") == xor_data
            assert arc.read("sub/日本語.dat") == both_data
            assert arc.read("empty.bin") == empty_data
            assert entries[1].size == len(zlib_data)
            assert entries[1].packed_size == len(zlib.compress(zlib_data))
            assert entries[0].packed_size is None

    def test_create_roundtrip_and_extract(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        files_map = {
            "readme.txt": b"hello frontwing flt\n",
            "sub/data.bin": b"\x00\x11\x22\x33" * 32,
            "voice/台詞.ogg": b"OggS\x00\x02dummy",
            "zero.dat": b"",
        }
        for rel, content in files_map.items():
            full = src_dir / rel
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_bytes(content)

        out_arc = tmp_path / "created.flt"
        backend = NativeBackend()
        res = backend.create_archive(
            out_arc,
            list(files_map.keys()),
            base_dir=src_dir,
            format="FLT",
        )
        assert res["format"] == "FLT"
        assert res["entries_count"] == len(files_map)

        raw = out_arc.read_bytes()
        assert raw[:16] == FLT_MAGIC

        with garex.open_archive(out_arc, backend="native") as arc:
            assert arc.format == "FLT"
            for rel, content in files_map.items():
                assert arc.read(rel) == content

        ext_dir = tmp_path / "ext"
        backend.extract(out_arc, ext_dir)
        for rel, content in files_map.items():
            assert (ext_dir / rel).read_bytes() == content

    def test_corrupt_bounds_and_zlib_errors_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("FLT")
        assert fmt is not None

        # Empty entry name
        empty_name_hdr = bytearray(HEADER_SIZE)
        empty_name_hdr[0:16] = FLT_MAGIC
        struct.pack_into("<i", empty_name_hdr, 0x14, 1)
        empty_rec = bytearray(ENTRY_RECORD_SIZE)
        struct.pack_into("<IIq", empty_rec, 0xF0, 4, 4, HEADER_SIZE + ENTRY_RECORD_SIZE)
        empty_name_file = tmp_path / "empty_name.flt"
        empty_name_file.write_bytes(bytes(empty_name_hdr + empty_rec + b"data"))
        with BinaryReader.open_file(empty_name_file) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name_file)

        # Entry extends past EOF
        oob_hdr = bytearray(HEADER_SIZE)
        oob_hdr[0:16] = FLT_MAGIC
        struct.pack_into("<i", oob_hdr, 0x14, 1)
        oob_rec = bytearray(ENTRY_RECORD_SIZE)
        enc_name = "a.bin".encode("utf-16-le")
        oob_rec[0 : len(enc_name)] = enc_name
        struct.pack_into("<IIq", oob_rec, 0xF0, 999, 999, HEADER_SIZE + ENTRY_RECORD_SIZE)
        oob_file = tmp_path / "oob.flt"
        oob_file.write_bytes(bytes(oob_hdr + oob_rec + b"tiny"))
        with BinaryReader.open_file(oob_file) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_file)

        # Entry overlaps header/index table
        ovl_hdr = bytearray(HEADER_SIZE)
        ovl_hdr[0:16] = FLT_MAGIC
        struct.pack_into("<i", ovl_hdr, 0x14, 1)
        ovl_rec = bytearray(ENTRY_RECORD_SIZE)
        ovl_rec[0 : len(enc_name)] = enc_name
        struct.pack_into("<IIq", ovl_rec, 0xF0, 4, 4, HEADER_SIZE)
        ovl_file = tmp_path / "ovl.flt"
        ovl_file.write_bytes(bytes(ovl_hdr + ovl_rec + b"data"))
        with BinaryReader.open_file(ovl_file) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, ovl_file)

        # Corrupt zlib payload raises CorruptArchiveError
        bad_zlib_hdr = bytearray(HEADER_SIZE)
        bad_zlib_hdr[0:16] = FLT_MAGIC
        struct.pack_into("<i", bad_zlib_hdr, 0x14, 1)
        bad_rec = bytearray(ENTRY_RECORD_SIZE)
        bad_rec[0 : len(enc_name)] = enc_name
        bad_rec[0xEA] = 1  # compression = zlib
        bad_payload = b"not a valid zlib stream!"
        struct.pack_into(
            "<IIq", bad_rec, 0xF0, len(bad_payload), 128, HEADER_SIZE + ENTRY_RECORD_SIZE
        )
        bad_zlib_file = tmp_path / "bad_zlib.flt"
        bad_zlib_file.write_bytes(bytes(bad_zlib_hdr + bad_rec + bad_payload))
        with garex.open_archive(bad_zlib_file, backend="native") as arc:
            with pytest.raises(CorruptArchiveError):
                arc.read("a.bin")

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        entries_data = [
            ("alpha.txt", b"bridge parity plain", False, False),
            ("dir/beta.bin", b"bridge parity compressed! " * 16, True, False),
            ("dir/gamma.dat", b"bridge parity encrypted+zlib! " * 8, True, True),
        ]
        arc_path = tmp_path / "parity.flt"
        arc_path.write_bytes(_build_flt(entries_data, encrypt_index=True))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "FLT"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert bridge_arc.read(be.name) == native_data[ne.name]
