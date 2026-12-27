"""Integration, round-trip, and hardening tests for pure-Python AliceSoft AAR decoder."""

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

AAR_MAGIC = b"AAR\x00"
ZLB_MAGIC = b"ZLB\x00"
HEADER_SIZE = 0x0C


def _wrap_zlb(raw: bytes, *, version: int = 0) -> bytes:
    """Wrap raw bytes in an AliceSoft ZLB\\0 compressed payload container."""
    compressed = zlib.compress(raw)
    header = struct.pack("<4sIII", ZLB_MAGIC, version, len(raw), len(compressed))
    return header + compressed


def _build_aar(
    entries: list[tuple[str, bytes, int]],
    *,
    header_version: int = 0,
    encoding: str = "cp932",
) -> bytes:
    """Build a synthetic AAR archive.

    Each item in ``entries`` is ``(name, stored_payload, flags)``.
    ``flags == 1`` indicates uncompressed; ``flags != 1`` indicates packed.
    """
    encoded = [(name.encode(encoding), payload, flags) for name, payload, flags in entries]
    index_size = sum(12 + len(raw_name) + 1 for raw_name, _, _ in encoded)
    data_start = HEADER_SIZE + index_size

    index = bytearray()
    payloads = bytearray()
    cursor = data_start
    for raw_name, payload, flags in encoded:
        index.extend(struct.pack("<IIi", cursor, len(payload), flags))
        index.extend(raw_name)
        index.append(0)
        payloads.extend(payload)
        cursor += len(payload)

    header = struct.pack("<4sIi", AAR_MAGIC, header_version, len(entries))
    return bytes(header + index + payloads)


class TestNativeAar:
    """Test suite for AliceSoft System engine AAR (.red) native format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("AAR")
        assert fmt is not None
        assert fmt.tag == "AAR"
        assert fmt.extensions == ("red",)
        assert fmt.can_write is True
        assert get_native_format("ALICESOFT/AAR") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("AAR")
        assert fmt is not None
        backend = NativeBackend()

        # Random bytes
        rand_file = tmp_path / "random.red"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(rand_file) is None

        # Wrong magic
        wrong_magic = tmp_path / "wrong.red"
        wrong_magic.write_bytes(b"NOPE" + struct.pack("<Ii", 0, 1) + struct.pack("<IIi", 32, 4, 1) + b"a\x00" + b"data")
        with BinaryReader.open_file(wrong_magic) as reader:
            assert not fmt.probe(reader)

        # Truncated header (< 12 bytes)
        tiny_file = tmp_path / "tiny.red"
        tiny_file.write_bytes(b"AAR\x00\x00\x00")
        with BinaryReader.open_file(tiny_file) as reader:
            assert not fmt.probe(reader)

        # Zero count
        zero_count = tmp_path / "zero.red"
        zero_count.write_bytes(struct.pack("<4sIi", AAR_MAGIC, 0, 0) + b"\x00" * 16)
        with BinaryReader.open_file(zero_count) as reader:
            assert not fmt.probe(reader)

        # Insane count (>= 0x40000)
        huge_count = tmp_path / "huge.red"
        huge_count.write_bytes(struct.pack("<4sIi", AAR_MAGIC, 0, 0x40000) + b"\x00" * 32)
        with BinaryReader.open_file(huge_count) as reader:
            assert not fmt.probe(reader)

        # Entry offset out of bounds in probe
        oob_entry = tmp_path / "oob_probe.red"
        oob_entry.write_bytes(
            struct.pack("<4sIi", AAR_MAGIC, 0, 1) + struct.pack("<IIi", 999, 10, 1) + b"a.bin\x00"
        )
        with BinaryReader.open_file(oob_entry) as reader:
            assert not fmt.probe(reader)

        # Valid archive passes probe
        valid_file = tmp_path / "valid.red"
        valid_file.write_bytes(_build_aar([("test.txt", b"hello", 1)]))
        with BinaryReader.open_file(valid_file) as reader:
            assert fmt.probe(reader)
        probe_info = backend.probe(valid_file)
        assert probe_info is not None
        assert probe_info["format"] == "AAR"

    def test_open_list_read_raw_and_zlb(self, tmp_path: Path) -> None:
        raw_text = b"AliceSoft raw script content\n" * 4
        zlb_plain = b"AliceSoft ZLB compressed resource data!\n" * 20
        zlb_blob = _wrap_zlb(zlb_plain)
        empty_data = b""

        arc_path = tmp_path / "mixed.red"
        arc_path.write_bytes(
            _build_aar(
                [
                    ("scripts\\intro.txt", raw_text, 1),
                    ("cg/title.png", zlb_blob, 0),
                    ("empty.bin", empty_data, 1),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "AAR"
            entries = arc.entries()
            assert [e.name for e in entries] == ["scripts/intro.txt", "cg/title.png", "empty.bin"]
            assert entries[0].size == len(raw_text)
            assert entries[0].packed_size is None
            assert entries[1].size == len(zlb_blob)
            assert entries[1].packed_size == len(zlb_blob)
            assert entries[2].size == 0

            assert arc.read("scripts/intro.txt") == raw_text
            assert arc.read("cg/title.png") == zlb_plain
            assert arc.read("empty.bin") == empty_data

    def test_cp932_entry_names(self, tmp_path: Path) -> None:
        payload = b"japanese filename payload"
        arc_path = tmp_path / "jp.red"
        arc_path.write_bytes(_build_aar([("画像/背景_01.bmp", payload, 1)]))

        with garex.open_archive(arc_path, backend="native") as arc:
            entries = arc.entries()
            assert len(entries) == 1
            assert entries[0].name == "画像/背景_01.bmp"
            assert arc.read("画像/背景_01.bmp") == payload

    def test_create_roundtrip_and_extract(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        files_map = {
            "readme.txt": b"hello alicesoft aar\n",
            "sub/data.bin": b"\x00\x01\x02\x03" * 32,
            "zero.dat": b"",
        }
        for rel, content in files_map.items():
            full = src_dir / rel
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_bytes(content)

        out_arc = tmp_path / "created.red"
        backend = NativeBackend()
        res = backend.create_archive(
            out_arc,
            list(files_map.keys()),
            base_dir=src_dir,
            format="AAR",
        )
        assert res["format"] == "AAR"
        assert res["entries_count"] == len(files_map)

        with garex.open_archive(out_arc, backend="native") as arc:
            assert arc.format == "AAR"
            for rel, content in files_map.items():
                assert arc.read(rel) == content

        ext_dir = tmp_path / "ext"
        backend.extract(out_arc, ext_dir)
        for rel, content in files_map.items():
            assert (ext_dir / rel).read_bytes() == content

    def test_corrupt_bounds_and_zlb_errors_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("AAR")
        assert fmt is not None

        # Truncated header
        short = tmp_path / "short.red"
        short.write_bytes(b"AAR\x00\x00")
        with BinaryReader.open_file(short) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short)

        # Invalid magic
        bad_magic = tmp_path / "bad_magic.red"
        bad_magic.write_bytes(b"XXXX" + struct.pack("<Ii", 0, 1) + b"\x00" * 32)
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Entry payload extends past EOF
        oob_hdr = struct.pack("<4sIi", AAR_MAGIC, 0, 1)
        oob_idx = struct.pack("<IIi", HEADER_SIZE + 18, 999, 1) + b"a.bin\x00"
        oob = tmp_path / "oob.red"
        oob.write_bytes(oob_hdr + oob_idx + b"tiny")
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # Entry payload overlaps directory index
        ovl_hdr = struct.pack("<4sIi", AAR_MAGIC, 0, 1)
        ovl_idx = struct.pack("<IIi", HEADER_SIZE, 4, 1) + b"a.bin\x00"
        ovl = tmp_path / "ovl.red"
        ovl.write_bytes(ovl_hdr + ovl_idx + b"data")
        with BinaryReader.open_file(ovl) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, ovl)

        # Truncated ZLB header (< 16 bytes)
        bad_zlb_hdr = tmp_path / "bad_zlb_hdr.red"
        bad_zlb_hdr.write_bytes(_build_aar([("bad.bin", b"ZLB\x00\x00\x00\x00\x00", 0)]))
        with garex.open_archive(bad_zlb_hdr, backend="native") as arc:
            with pytest.raises(CorruptArchiveError):
                arc.read("bad.bin")

        # ZLB packed_size exceeds entry size
        bad_zlb_size = tmp_path / "bad_zlb_size.red"
        payload = struct.pack("<4sIII", ZLB_MAGIC, 0, 10, 500) + b"short"
        bad_zlb_size.write_bytes(_build_aar([("bad.bin", payload, 0)]))
        with garex.open_archive(bad_zlb_size, backend="native") as arc:
            with pytest.raises(CorruptArchiveError):
                arc.read("bad.bin")

        # Corrupt zlib stream inside ZLB container
        corrupt_zlib = tmp_path / "corrupt_zlib.red"
        bad_stream = b"\x78\x9c\xff\xff\xff\xff"
        payload2 = struct.pack("<4sIII", ZLB_MAGIC, 0, 32, len(bad_stream)) + bad_stream
        corrupt_zlib.write_bytes(_build_aar([("bad.bin", payload2, 0)]))
        with garex.open_archive(corrupt_zlib, backend="native") as arc:
            with pytest.raises(CorruptArchiveError):
                arc.read("bad.bin")

        # ZLB unpacked_size mismatch
        mismatch_zlib = tmp_path / "mismatch_zlib.red"
        comp = zlib.compress(b"actual 12 b!")
        payload3 = struct.pack("<4sIII", ZLB_MAGIC, 0, 999, len(comp)) + comp
        mismatch_zlib.write_bytes(_build_aar([("bad.bin", payload3, 0)]))
        with garex.open_archive(mismatch_zlib, backend="native") as arc:
            with pytest.raises(CorruptArchiveError):
                arc.read("bad.bin")

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        entries_data = [
            ("alpha.txt", b"bridge parity payload alpha", 1),
            ("beta.bin", b"\x00\x01\x02\x03" * 16, 1),
        ]
        arc_path = tmp_path / "parity.red"
        arc_path.write_bytes(_build_aar(entries_data))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "AAR"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert be.size == ne.size
                assert bridge_arc.read(be.name) == native_data[ne.name]
