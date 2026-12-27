"""Integration, round-trip, and hardening tests for pure-Python XARC/XUSE decoder."""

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

XARC_MAGIC = b"XARC"
DATA_MAGIC = b"DATA"
DATA_HEADER_SIZE = 0x22


def _rotl4(data: bytes) -> bytes:
    """Rotate each byte left by 4 bits (involution for XARC/XUSE names)."""
    return bytes(((b << 4) | (b >> 4)) & 0xFF for b in data)


def _build_xarc(
    entries: list[tuple[str, bytes]],
    *,
    encoding: str = "cp932",
    header_pad: bytes = b"\x00\x00",
    record_meta: bytes = b"\x00" * 0x14,
    name_pad: bytes = b"\x00\x00",
) -> bytes:
    """Build a valid synthetic XARC/XUSE archive."""
    count = len(entries)
    first_offset = count * 4 + 10
    offsets: list[int] = []
    body = bytearray()
    cursor = first_offset

    for name, payload in entries:
        raw_name = name.encode(encoding)
        enc_name = _rotl4(raw_name)
        offsets.append(cursor)
        record_hdr = (
            DATA_MAGIC
            + record_meta
            + struct.pack("<HHI", len(enc_name), 0, len(payload))
            + enc_name
            + name_pad
        )
        body.extend(record_hdr)
        body.extend(payload)
        cursor += len(record_hdr) + len(payload)

    header = XARC_MAGIC + struct.pack("<i", count)
    offset_table = struct.pack(f"<{count}I", *offsets)
    return header + offset_table + header_pad + bytes(body)


class TestNativeXarcXuse:
    """Test suite for Xuse XARC/XUSE native format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("XARC/XUSE")
        assert fmt is not None
        assert fmt.tag == "XARC/XUSE"
        assert fmt.extensions == ("arc",)
        assert fmt.can_write is True
        assert get_native_format("XUSE/XARC") is fmt
        assert get_native_format("XARC") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("XARC/XUSE")
        assert fmt is not None
        backend = NativeBackend()

        # Random bytes
        rand_file = tmp_path / "random.arc"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(rand_file) is None

        # Wrong magic
        wrong_magic = tmp_path / "wrong.arc"
        wrong_magic.write_bytes(b"NOPE" + struct.pack("<iIH", 1, 14, 0) + b"DATA" + b"\x00" * 64)
        with BinaryReader.open_file(wrong_magic) as reader:
            assert not fmt.probe(reader)

        # Truncated file
        tiny = tmp_path / "tiny.arc"
        tiny.write_bytes(b"XARC\x01\x00\x00\x00")
        with BinaryReader.open_file(tiny) as reader:
            assert not fmt.probe(reader)

        # Zero count
        zero_count = tmp_path / "zero.arc"
        zero_count.write_bytes(XARC_MAGIC + struct.pack("<iIH", 0, 10, 0) + b"\x00" * 64)
        with BinaryReader.open_file(zero_count) as reader:
            assert not fmt.probe(reader)

        # Insane count (>= 0x40000)
        huge_count = tmp_path / "huge.arc"
        huge_count.write_bytes(XARC_MAGIC + struct.pack("<iI", 0x40000, 0x40000 * 4 + 10) + b"\x00" * 64)
        with BinaryReader.open_file(huge_count) as reader:
            assert not fmt.probe(reader)

        # Mismatched first_offset (not count * 4 + 10)
        bad_first = tmp_path / "bad_first.arc"
        bad_first.write_bytes(
            XARC_MAGIC + struct.pack("<iIH", 1, 16, 0) + b"\x00\x00" + DATA_MAGIC + b"\x00" * 64
        )
        with BinaryReader.open_file(bad_first) as reader:
            assert not fmt.probe(reader)

        # Missing DATA signature at first_offset
        bad_data_sig = tmp_path / "bad_data_sig.arc"
        bad_data_sig.write_bytes(
            XARC_MAGIC + struct.pack("<iIH", 1, 14, 0) + b"XXXX" + b"\x00" * 64
        )
        with BinaryReader.open_file(bad_data_sig) as reader:
            assert not fmt.probe(reader)

        # Entry name length overflows file
        bad_name = tmp_path / "bad_name.arc"
        bad_name.write_bytes(
            XARC_MAGIC
            + struct.pack("<iIH", 1, 14, 0)
            + DATA_MAGIC
            + b"\x00" * 0x14
            + struct.pack("<HHI", 500, 0, 0)
            + b"\x00\x00"
        )
        with BinaryReader.open_file(bad_name) as reader:
            assert not fmt.probe(reader)

    def test_open_list_read_and_types(self, tmp_path: Path) -> None:
        entries_data = [
            ("bg01.png", b"\x89PNG\r\n\x1a\n" + b"image-data"),
            ("voice01.ogg", b"OggS" + b"audio-data" * 3),
            ("script.txt", b"hello xuse"),
            ("empty.bin", b""),
        ]
        arc_path = tmp_path / "sample.arc"
        arc_path.write_bytes(_build_xarc(entries_data))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "XARC/XUSE"
            entries = arc.entries()
            assert [e.name for e in entries] == [n for n, _ in entries_data]
            assert [e.size for e in entries] == [len(d) for _, d in entries_data]
            assert entries[0].type == "image"
            assert entries[1].type == "audio"
            assert entries[2].type == "script"
            for name, payload in entries_data:
                assert arc.read(name) == payload

    def test_cp932_rotl4_entry_names(self, tmp_path: Path) -> None:
        entries_data = [("背景_01.bmp", b"BM\x00\x00\x00\x00\x01\x02")]
        arc_path = tmp_path / "jp.arc"
        arc_path.write_bytes(_build_xarc(entries_data))

        with garex.open_archive(arc_path, backend="native") as arc:
            entries = arc.entries()
            assert len(entries) == 1
            assert entries[0].name == "背景_01.bmp"
            assert arc.read("背景_01.bmp") == b"BM\x00\x00\x00\x00\x01\x02"

    def test_create_roundtrip_and_extract(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        files_map = {
            "script.txt": b"hello xarc xuse\n",
            "title.png": b"\x89PNG\r\n\x1a\n" + b"X" * 64,
            "zero.bin": b"",
        }
        for fname, content in files_map.items():
            (src_dir / fname).write_bytes(content)

        out_arc = tmp_path / "created.arc"
        backend = NativeBackend()
        res = backend.create_archive(
            out_arc,
            list(files_map.keys()),
            base_dir=src_dir,
            format="XARC/XUSE",
        )
        assert res["format"] == "XARC/XUSE"
        assert res["entries_count"] == len(files_map)

        with garex.open_archive(out_arc, backend="native") as arc:
            assert arc.format == "XARC/XUSE"
            for fname, content in files_map.items():
                assert arc.read(fname) == content

        ext_dir = tmp_path / "ext"
        backend.extract(out_arc, ext_dir)
        for fname, content in files_map.items():
            assert (ext_dir / fname).read_bytes() == content

    def test_corrupt_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("XARC/XUSE")
        assert fmt is not None

        # Truncated header
        short = tmp_path / "short.arc"
        short.write_bytes(b"XARC\x01\x00")
        with BinaryReader.open_file(short) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short)

        # Invalid magic
        bad_magic = tmp_path / "bad_magic.arc"
        bad_magic.write_bytes(b"XXXX" + b"\x00" * 64)
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Mismatched first_offset
        bad_first = tmp_path / "bad_first.arc"
        bad_first.write_bytes(XARC_MAGIC + struct.pack("<iIH", 1, 20, 0) + b"\x00" * 64)
        with BinaryReader.open_file(bad_first) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_first)

        # Offset pointing inside header/index table
        valid_first = 2 * 4 + 10
        rec0 = DATA_MAGIC + b"\x00" * 0x14 + struct.pack("<HHI", 4, 0, 2) + _rotl4(b"a.tx") + b"\x00\x00hi"
        ovl_hdr = XARC_MAGIC + struct.pack("<iIIH", 2, valid_first, 4, 0)
        ovl = tmp_path / "ovl.arc"
        ovl.write_bytes(ovl_hdr + rec0)
        with BinaryReader.open_file(ovl) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, ovl)

        # Missing DATA magic at entry offset
        bad_sig = tmp_path / "bad_sig.arc"
        bad_sig.write_bytes(
            XARC_MAGIC
            + struct.pack("<iIH", 1, 14, 0)
            + b"NOPE"
            + b"\x00" * 0x14
            + struct.pack("<HHI", 4, 0, 0)
            + _rotl4(b"a.tx")
            + b"\x00\x00"
        )
        with BinaryReader.open_file(bad_sig) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_sig)

        # Entry payload extends past EOF
        oob = tmp_path / "oob.arc"
        oob.write_bytes(
            XARC_MAGIC
            + struct.pack("<iIH", 1, 14, 0)
            + DATA_MAGIC
            + b"\x00" * 0x14
            + struct.pack("<HHI", 5, 0, 999)
            + _rotl4(b"a.bin")
            + b"\x00\x00"
            + b"tiny"
        )
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # Truncated DATA header
        trunc_rec = tmp_path / "trunc_rec.arc"
        trunc_rec.write_bytes(XARC_MAGIC + struct.pack("<iIH", 1, 14, 0) + DATA_MAGIC + b"\x00" * 10)
        with BinaryReader.open_file(trunc_rec) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_rec)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        entries_data = [
            ("alpha.txt", b"bridge parity payload alpha"),
            ("beta.bin", b"\x00\x01\x02\x03" * 16),
        ]
        arc_path = tmp_path / "parity.arc"
        arc_path.write_bytes(_build_xarc(entries_data))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "XARC/XUSE"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert be.size == ne.size
                assert bridge_arc.read(be.name) == native_data[ne.name]
