"""Integration and differential tests for pure-Python Circus CRM archive codec."""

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

_CRM_MAGIC = b"CRXB"
_HEADER_SIZE = 0x10
_ENTRY_SIZE = 0x20
_NAME_FIELD_SIZE = 0x18


def _build_crm(items: list[tuple[str, bytes]], *, reverse_index: bool = False) -> bytes:
    """Build a synthetic Circus CRM (CRXB) archive matching ArcCRM.cs layout."""
    count = len(items)
    header = bytearray(_HEADER_SIZE)
    header[0:4] = _CRM_MAGIC
    struct.pack_into("<i", header, 0x08, count)

    index_end = _HEADER_SIZE + count * _ENTRY_SIZE
    offsets: list[int] = []
    cur = index_end
    payload = bytearray()
    for _name, data in items:
        offsets.append(cur)
        payload.extend(data)
        cur += len(data)

    records = list(zip(items, offsets, strict=True))
    if reverse_index:
        records = list(reversed(records))

    index = bytearray()
    for (name, _data), off in records:
        rec = bytearray(_ENTRY_SIZE)
        struct.pack_into("<I", rec, 0x00, off)
        encoded = name.encode("cp932")
        assert len(encoded) <= _NAME_FIELD_SIZE
        rec[0x08 : 0x08 + len(encoded)] = encoded
        index.extend(rec)

    return bytes(header) + bytes(index) + bytes(payload)


class TestNativeCrm:
    """Test suite for Circus CRM (CRXB) native format decoder and writer."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("CRM")
        assert fmt is not None
        assert fmt.tag == "CRM"
        assert fmt.extensions == ("crm",)
        assert fmt.kind == "archive"
        assert fmt.can_write is True
        assert get_native_format("CIRCUS/CRM") is fmt
        assert get_native_format("CRXB") is fmt

    def test_probe_valid_and_invalid(self, tmp_path: Path) -> None:
        fmt = get_native_format("CRM")
        assert fmt is not None
        backend = NativeBackend()

        # Valid CRM
        valid_path = tmp_path / "valid.crm"
        valid_path.write_bytes(_build_crm([("cg01.crx", b"CRXDATA0"), ("bg02.bmp", b"BMPDATA1234")]))
        with BinaryReader.open_file(valid_path) as reader:
            assert fmt.probe(reader) is True
        probed = backend.probe(valid_path)
        assert probed is not None
        assert probed["format"] == "CRM"

        # Wrong magic
        wrong_sig = tmp_path / "wrong_sig.crm"
        raw = bytearray(_build_crm([("a.crx", b"abc")]))
        raw[0:4] = b"CRXC"
        wrong_sig.write_bytes(bytes(raw))
        with BinaryReader.open_file(wrong_sig) as reader:
            assert fmt.probe(reader) is False
        assert backend.probe(wrong_sig) is None

        # Random bytes
        rand_file = tmp_path / "random.crm"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert fmt.probe(reader) is False

        # Truncated header (< 0x10)
        tiny_file = tmp_path / "tiny.crm"
        tiny_file.write_bytes(b"CRXB\x00\x00\x00\x00\x01\x00")
        with BinaryReader.open_file(tiny_file) as reader:
            assert fmt.probe(reader) is False

        # Zero count
        zero_count = tmp_path / "zero.crm"
        hdr = bytearray(_HEADER_SIZE)
        hdr[0:4] = _CRM_MAGIC
        struct.pack_into("<i", hdr, 0x08, 0)
        zero_count.write_bytes(bytes(hdr))
        with BinaryReader.open_file(zero_count) as reader:
            assert fmt.probe(reader) is False

        # Negative count
        neg_count = tmp_path / "neg.crm"
        hdr = bytearray(_HEADER_SIZE)
        hdr[0:4] = _CRM_MAGIC
        struct.pack_into("<i", hdr, 0x08, -1)
        neg_count.write_bytes(bytes(hdr))
        with BinaryReader.open_file(neg_count) as reader:
            assert fmt.probe(reader) is False

        # Truncated index
        trunc_idx = tmp_path / "trunc_idx.crm"
        hdr = bytearray(_HEADER_SIZE)
        hdr[0:4] = _CRM_MAGIC
        struct.pack_into("<i", hdr, 0x08, 2)
        trunc_idx.write_bytes(bytes(hdr) + b"\x00" * 0x10)
        with BinaryReader.open_file(trunc_idx) as reader:
            assert fmt.probe(reader) is False

        # Offset before index end
        bad_off = tmp_path / "bad_off.crm"
        raw = bytearray(_build_crm([("a.crx", b"1234")]))
        struct.pack_into("<I", raw, _HEADER_SIZE, 0x04)
        bad_off.write_bytes(bytes(raw))
        with BinaryReader.open_file(bad_off) as reader:
            assert fmt.probe(reader) is False

        # Offset past EOF
        oob_off = tmp_path / "oob_off.crm"
        raw = bytearray(_build_crm([("a.crx", b"1234")]))
        struct.pack_into("<I", raw, _HEADER_SIZE, len(raw) + 16)
        oob_off.write_bytes(bytes(raw))
        with BinaryReader.open_file(oob_off) as reader:
            assert fmt.probe(reader) is False

        # Empty name
        empty_name = tmp_path / "empty_name.crm"
        raw = bytearray(_build_crm([("a.crx", b"1234")]))
        raw[_HEADER_SIZE + 0x08 : _HEADER_SIZE + _ENTRY_SIZE] = b"\x00" * _NAME_FIELD_SIZE
        empty_name.write_bytes(bytes(raw))
        with BinaryReader.open_file(empty_name) as reader:
            assert fmt.probe(reader) is False

    def test_synthetic_open_list_read_and_extract(self, tmp_path: Path) -> None:
        items = [
            ("hero01.crx", b"CRX-image-zero-payload"),
            ("voice01.ogg", b"OggS-audio-data-" + bytes(range(16))),
            ("script.mes", b"MES-script"),
            ("empty.bin", b""),
        ]
        arc_path = tmp_path / "sample.crm"
        arc_path.write_bytes(_build_crm(items))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.info.format == "CRM"
            assert arc.info.backend == "native"
            assert arc.info.count == 4

            entries = arc.entries()
            assert [e.name for e in entries] == [name for name, _ in items]
            assert [e.size for e in entries] == [len(data) for _, data in items]
            assert [e.type for e in entries] == ["image", "audio", "script", "unknown"]

            expected_offset = _HEADER_SIZE + len(items) * _ENTRY_SIZE
            for e, (_, data) in zip(entries, items, strict=True):
                assert e.offset == expected_offset
                assert arc.read(e.name) == data
                expected_offset += len(data)

            out_dir = tmp_path / "extracted"
            arc.extract_all(out_dir)
            for name, data in items:
                assert (out_dir / name).read_bytes() == data

    def test_unsorted_offset_table_computes_sizes_correctly(self, tmp_path: Path) -> None:
        items = [
            ("first.crx", b"FIRST-DATA-0123"),
            ("second.crx", b"SECOND-LONGER-DATA-0123456789"),
            ("third.crx", b"THIRD"),
        ]
        arc_path = tmp_path / "unsorted.crm"
        arc_path.write_bytes(_build_crm(items, reverse_index=True))

        with garex.open_archive(arc_path, backend="native") as arc:
            entries = arc.entries()
            assert [e.name for e in entries] == ["third.crx", "second.crx", "first.crx"]
            by_name = {e.name: e for e in entries}
            for name, data in items:
                assert by_name[name].size == len(data)
                assert arc.read(name) == data

    def test_corrupt_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("CRM")
        assert fmt is not None

        # Truncated header
        short_hdr = tmp_path / "short.crm"
        short_hdr.write_bytes(b"CRXB\x00\x00")
        with BinaryReader.open_file(short_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short_hdr)

        # Invalid magic
        bad_magic = tmp_path / "bad_magic.crm"
        raw = bytearray(_build_crm([("ok.crx", b"data")]))
        raw[0:4] = b"NOPE"
        bad_magic.write_bytes(bytes(raw))
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Zero count
        zero_cnt = tmp_path / "zero.crm"
        hdr = bytearray(_HEADER_SIZE)
        hdr[0:4] = _CRM_MAGIC
        struct.pack_into("<i", hdr, 0x08, 0)
        zero_cnt.write_bytes(bytes(hdr))
        with BinaryReader.open_file(zero_cnt) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, zero_cnt)

        # Insane count
        huge_cnt = tmp_path / "huge.crm"
        hdr = bytearray(_HEADER_SIZE)
        hdr[0:4] = _CRM_MAGIC
        struct.pack_into("<i", hdr, 0x08, 0x40001)
        huge_cnt.write_bytes(bytes(hdr))
        with BinaryReader.open_file(huge_cnt) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, huge_cnt)

        # Truncated directory table
        trunc_dir = tmp_path / "trunc_dir.crm"
        hdr = bytearray(_HEADER_SIZE)
        hdr[0:4] = _CRM_MAGIC
        struct.pack_into("<i", hdr, 0x08, 2)
        trunc_dir.write_bytes(bytes(hdr) + b"\x00" * _ENTRY_SIZE)
        with BinaryReader.open_file(trunc_dir) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_dir)

        # Entry offset inside index
        bad_off = tmp_path / "bad_off.crm"
        raw = bytearray(_build_crm([("a.crx", b"hello")]))
        struct.pack_into("<I", raw, _HEADER_SIZE, _HEADER_SIZE)
        bad_off.write_bytes(bytes(raw))
        with BinaryReader.open_file(bad_off) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_off)

        # Entry offset past EOF
        oob_off = tmp_path / "oob_off.crm"
        raw = bytearray(_build_crm([("a.crx", b"hello")]))
        struct.pack_into("<I", raw, _HEADER_SIZE, len(raw) + 1)
        oob_off.write_bytes(bytes(raw))
        with BinaryReader.open_file(oob_off) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_off)

        # Empty filename
        empty_name = tmp_path / "empty_name.crm"
        raw = bytearray(_build_crm([("a.crx", b"hello")]))
        raw[_HEADER_SIZE + 0x08 : _HEADER_SIZE + _ENTRY_SIZE] = b"\x00" * _NAME_FIELD_SIZE
        empty_name.write_bytes(bytes(raw))
        with BinaryReader.open_file(empty_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name)

        # read_entry out of bounds
        valid_path = tmp_path / "valid_ro.crm"
        valid_path.write_bytes(_build_crm([("a.crx", b"hello")]))
        with BinaryReader.open_file(valid_path) as reader:
            _, entries = fmt.list_entries(reader, valid_path)
            bad_entry = type(entries[0])(name="a.crx", size=9999, offset=entries[0].offset, type="image")
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, bad_entry)

    def test_create_roundtrip_and_validation(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        d0 = b"CRX-layer-base-" + bytes(range(16))
        d1 = b"CRX-layer-face-" + b"\xAA\xBB\xCC" * 8
        (src_dir / "base.crx").write_bytes(d0)
        (src_dir / "face.crx").write_bytes(d1)

        out_crm = tmp_path / "created.crm"
        fmt = get_native_format("CRM")
        assert fmt is not None
        with out_crm.open("wb") as fh:
            fmt.create(fh, ["base.crx", "face.crx"], base_dir=src_dir)

        with garex.open_archive(out_crm, backend="native") as arc:
            assert arc.info.format == "CRM"
            assert arc.info.count == 2
            assert arc.read("base.crx") == d0
            assert arc.read("face.crx") == d1

        # Empty file list rejected
        empty_crm = tmp_path / "empty.crm"
        with empty_crm.open("wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, [], base_dir=src_dir)

        # Name exceeding 24-byte CP932 field rejected
        long_name = "a" * (_NAME_FIELD_SIZE + 1) + ".crx"
        (src_dir / long_name).write_bytes(b"x")
        with empty_crm.open("wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, [long_name], base_dir=src_dir)

    @pytest.mark.bridge
    def test_bridge_differential_parity(self, tmp_path: Path) -> None:
        items = [
            ("cg01.crx", b"bridge-parity-zero"),
            ("cg02.crx", b"bridge-parity-one-" + b"X" * 24),
        ]
        arc_path = tmp_path / "parity.crm"
        arc_path.write_bytes(_build_crm(items))

        try:
            arc_bridge = garex.open_archive(arc_path, backend="bridge")
        except Exception:
            pytest.skip("GARbro bridge backend not available in this environment.")

        with garex.open_archive(arc_path, backend="native") as arc_native:
            native_entries = arc_native.entries()
            bridge_entries = arc_bridge.entries()
            assert len(native_entries) == len(bridge_entries)
            assert [e.name for e in native_entries] == [e.name for e in bridge_entries]
            assert [e.size for e in native_entries] == [e.size for e in bridge_entries]
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert arc_native.read(ne.name) == arc_bridge.read(be.name)
