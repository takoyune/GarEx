"""Integration, round-trip, and hardening tests for pure-Python CAB/PackDat3 decoder."""

from __future__ import annotations

import hashlib
import os
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

PACKDAT3_MAGIC = b"PackDat3"
HEADER_SIZE = 0x0C
ENTRY_RECORD_SIZE = 0x10C
NAME_FIELD_SIZE = 0x100


def _build_packdat3(entries: list[tuple[str, bytes] | tuple[str, bytes, int]]) -> bytes:
    """Build a synthetic CAB/PackDat3 archive.

    Each tuple is (name, payload) or (name, payload, unpacked_size).
    """
    count = len(entries)
    index_end = HEADER_SIZE + count * ENTRY_RECORD_SIZE

    header = struct.pack("<8si", PACKDAT3_MAGIC, count)
    index = bytearray()
    payloads = bytearray()
    cursor = index_end

    for item in entries:
        if len(item) == 2:
            name, payload = item
            unpacked_size = len(payload)
        else:
            name, payload, unpacked_size = item

        encoded_name = name.encode("cp932")
        assert len(encoded_name) <= NAME_FIELD_SIZE - 1

        rec = bytearray(ENTRY_RECORD_SIZE)
        rec[0 : len(encoded_name)] = encoded_name
        struct.pack_into("<III", rec, NAME_FIELD_SIZE, cursor, len(payload), unpacked_size)
        index.extend(rec)
        payloads.extend(payload)
        cursor += len(payload)

    return header + bytes(index) + bytes(payloads)


class TestNativePackDat3:
    """Test suite for Entertainment Executive Engine CAB/PackDat3 native archive format."""

    def test_registry_metadata(self) -> None:
        fmt = get_native_format("CAB/PackDat3")
        assert fmt is not None
        assert fmt.tag == "CAB/PackDat3"
        assert fmt.description == "Entertainment Executive Engine resource archive"
        assert fmt.extensions == ("cab",)
        assert fmt.aliases == ()
        assert fmt.kind == "archive"
        assert fmt.can_write is True

    def test_probe_invalid_and_valid(self, tmp_path: Path) -> None:
        fmt = get_native_format("CAB/PackDat3")
        assert fmt is not None
        backend = NativeBackend()

        # Random bytes
        rand_file = tmp_path / "random.cab"
        rand_file.write_bytes(os.urandom(1024))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(rand_file) is None

        # Wrong primary signature ('NotP')
        bad_sig = bytearray(_build_packdat3([("a.txt", b"hi")]))
        bad_sig[0:4] = b"NotP"
        bad_sig_file = tmp_path / "bad_sig.cab"
        bad_sig_file.write_bytes(bytes(bad_sig))
        with BinaryReader.open_file(bad_sig_file) as reader:
            assert not fmt.probe(reader)

        # Right primary signature ('Pack'), wrong sub-magic ('Dat2')
        bad_sub = bytearray(_build_packdat3([("a.txt", b"hi")]))
        bad_sub[4:8] = b"Dat2"
        bad_sub_file = tmp_path / "bad_sub.cab"
        bad_sub_file.write_bytes(bytes(bad_sub))
        with BinaryReader.open_file(bad_sub_file) as reader:
            assert not fmt.probe(reader)

        # Truncated header
        tiny_file = tmp_path / "tiny.cab"
        tiny_file.write_bytes(PACKDAT3_MAGIC)
        with BinaryReader.open_file(tiny_file) as reader:
            assert not fmt.probe(reader)

        # Zero count
        zero_file = tmp_path / "zero.cab"
        zero_file.write_bytes(struct.pack("<8si", PACKDAT3_MAGIC, 0) + b"\x00" * ENTRY_RECORD_SIZE)
        with BinaryReader.open_file(zero_file) as reader:
            assert not fmt.probe(reader)

        # Insane count (>= 0x40000)
        huge_file = tmp_path / "huge.cab"
        huge_file.write_bytes(
            struct.pack("<8si", PACKDAT3_MAGIC, 0x40000) + b"\x00" * ENTRY_RECORD_SIZE
        )
        with BinaryReader.open_file(huge_file) as reader:
            assert not fmt.probe(reader)

        # Truncated index
        trunc_file = tmp_path / "trunc.cab"
        trunc_file.write_bytes(
            struct.pack("<8si", PACKDAT3_MAGIC, 2) + b"\x00" * ENTRY_RECORD_SIZE
        )
        with BinaryReader.open_file(trunc_file) as reader:
            assert not fmt.probe(reader)

        # Valid archive
        valid_file = tmp_path / "valid.cab"
        valid_file.write_bytes(_build_packdat3([("test.txt", b"hello")]))
        with BinaryReader.open_file(valid_file) as reader:
            assert fmt.probe(reader)
        probe_info = backend.probe(valid_file)
        assert probe_info is not None
        assert probe_info["format"] == "CAB/PackDat3"

    def test_open_list_read_entries(self, tmp_path: Path) -> None:
        plain_data = b"Entertainment Executive Engine payload"
        jp_data = b"Shift-JIS filename payload\n"
        empty_data = b""
        raw_diff_data = b"raw-bytes-stored"

        arc_path = tmp_path / "sample.cab"
        arc_path.write_bytes(
            _build_packdat3(
                [
                    ("plain.txt", plain_data),
                    ("日本語.bin", jp_data),
                    ("empty.dat", empty_data),
                    ("diff.bin", raw_diff_data, 128),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "CAB/PackDat3"
            entries = arc.entries()
            assert [e.name for e in entries] == [
                "plain.txt",
                "日本語.bin",
                "empty.dat",
                "diff.bin",
            ]
            assert arc.read("plain.txt") == plain_data
            assert arc.read("日本語.bin") == jp_data
            assert arc.read("empty.dat") == empty_data
            # Upstream does not decompress; read_entry returns raw stored size bytes.
            assert arc.read("diff.bin") == raw_diff_data
            assert entries[0].packed_size is None
            assert entries[3].size == 128
            assert entries[3].packed_size == len(raw_diff_data)

    def test_corrupt_header_and_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("CAB/PackDat3")
        assert fmt is not None

        # Empty entry filename
        empty_rec = bytearray(ENTRY_RECORD_SIZE)
        struct.pack_into("<III", empty_rec, NAME_FIELD_SIZE, HEADER_SIZE + ENTRY_RECORD_SIZE, 4, 4)
        empty_name_file = tmp_path / "empty_name.cab"
        empty_name_file.write_bytes(
            struct.pack("<8si", PACKDAT3_MAGIC, 1) + bytes(empty_rec) + b"data"
        )
        with BinaryReader.open_file(empty_name_file) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name_file)

        # Entry extends past EOF
        oob_rec = bytearray(ENTRY_RECORD_SIZE)
        name_bytes = b"a.bin"
        oob_rec[0 : len(name_bytes)] = name_bytes
        struct.pack_into("<III", oob_rec, NAME_FIELD_SIZE, HEADER_SIZE + ENTRY_RECORD_SIZE, 999, 999)
        oob_file = tmp_path / "oob.cab"
        oob_file.write_bytes(struct.pack("<8si", PACKDAT3_MAGIC, 1) + bytes(oob_rec) + b"tiny")
        with BinaryReader.open_file(oob_file) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_file)

        # Entry overlaps header/index table
        ovl_rec = bytearray(ENTRY_RECORD_SIZE)
        ovl_rec[0 : len(name_bytes)] = name_bytes
        struct.pack_into("<III", ovl_rec, NAME_FIELD_SIZE, HEADER_SIZE, 4, 4)
        ovl_file = tmp_path / "ovl.cab"
        ovl_file.write_bytes(struct.pack("<8si", PACKDAT3_MAGIC, 1) + bytes(ovl_rec) + b"data")
        with BinaryReader.open_file(ovl_file) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, ovl_file)

        # Negative count
        neg_file = tmp_path / "neg.cab"
        neg_file.write_bytes(struct.pack("<8si", PACKDAT3_MAGIC, -1) + b"\x00" * ENTRY_RECORD_SIZE)
        with BinaryReader.open_file(neg_file) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, neg_file)

    def test_create_roundtrip_sha256_and_extract(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        files_map = {
            "readme.txt": b"hello entexec packdat3\n",
            "data.bin": b"\x00\x11\x22\x33\xFE\xED\xFA\xCE" * 64,
            "台詞.txt": "日本語テスト".encode("utf-8"),
            "zero.dat": b"",
        }
        expected_hashes = {
            name: hashlib.sha256(content).hexdigest() for name, content in files_map.items()
        }
        for rel, content in files_map.items():
            full = src_dir / rel
            full.write_bytes(content)

        out_arc = tmp_path / "created.cab"
        backend = NativeBackend()
        res = backend.create_archive(
            out_arc,
            list(files_map.keys()),
            base_dir=src_dir,
            format="CAB/PackDat3",
        )
        assert res["format"] == "CAB/PackDat3"
        assert res["entries_count"] == len(files_map)

        raw = out_arc.read_bytes()
        assert raw[:8] == PACKDAT3_MAGIC

        with garex.open_archive(out_arc, backend="native") as arc:
            assert arc.format == "CAB/PackDat3"
            for rel in files_map:
                data = arc.read(rel)
                assert hashlib.sha256(data).hexdigest() == expected_hashes[rel]

        ext_dir = tmp_path / "ext"
        backend.extract(out_arc, ext_dir)
        for rel in files_map:
            extracted = (ext_dir / rel).read_bytes()
            assert hashlib.sha256(extracted).hexdigest() == expected_hashes[rel]

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = get_native_format("CAB/PackDat3")
        assert fmt is not None
        out = tmp_path / "out.cab"

        # Empty file list
        with out.open("wb") as fh:
            with pytest.raises(ValueError, match="entry count"):
                fmt.create(fh, [], base_dir=tmp_path)

        # Filename exceeding 255 bytes in CP932
        long_name = "a" * NAME_FIELD_SIZE + ".txt"
        with out.open("wb") as fh:
            with pytest.raises(ValueError, match="exceeds"):
                fmt.create(fh, [long_name], base_dir=tmp_path)

        # NUL byte in filename
        with out.open("wb") as fh:
            with pytest.raises(ValueError, match="Invalid"):
                fmt.create(fh, ["bad\x00name.txt"], base_dir=tmp_path)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        entries_data = [
            ("alpha.txt", b"bridge parity plain"),
            ("empty_mid.dat", b""),
            ("beta.bin", b"\x10\x20\x30\x40" * 32),
        ]
        arc_path = tmp_path / "parity.cab"
        arc_path.write_bytes(_build_packdat3(entries_data))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "CAB/PackDat3"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert bridge_arc.read(be.name) == native_data[ne.name]
