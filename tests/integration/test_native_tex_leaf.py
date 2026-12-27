"""Integration tests for pure-Python Leaf TEX archive decoder and creator.

Tests synthetic .tex archives, create() roundtrip, strict bounds validation,
tight probing, alias registration, and optional bridge parity.
"""

from __future__ import annotations

import hashlib
import io
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError
from garex.models import Entry

_MAGIC = b"TEX "
_VERSION = b"PACK0.02"
_HEADER_SIZE = 0x20
_ENTRY_SIZE = 0x28
_NAME_SIZE = 0x20


def _build_tex_leaf(entries: list[tuple[str, bytes]]) -> bytes:
    """Build a synthetic Leaf TEX (PACK0.02) archive."""
    count = len(entries)
    header = bytearray(_HEADER_SIZE)
    header[0:4] = _MAGIC
    header[4:12] = _VERSION
    struct.pack_into("<i", header, 12, count)

    index = bytearray()
    payloads = bytearray()
    rel_offset = 0

    for name, data in entries:
        raw_name = name.encode("cp932")
        assert len(raw_name) <= _NAME_SIZE
        record = bytearray(_ENTRY_SIZE)
        record[0 : len(raw_name)] = raw_name
        struct.pack_into("<II", record, _NAME_SIZE, rel_offset, len(data))
        index.extend(record)
        payloads.extend(data)
        rel_offset += len(data)

    return bytes(header) + bytes(index) + bytes(payloads)


@pytest.fixture
def tex_leaf_format():
    from garex.backends.native.formats.tex_leaf import TexLeafFormat

    return TexLeafFormat()


class TestNativeTexLeaf:
    """Test suite for TEX/LEAF (.tex) native format."""

    def test_aliases_and_capabilities(self, tex_leaf_format):
        assert tex_leaf_format.tag == "TEX/LEAF"
        assert tex_leaf_format.can_write is True
        assert "LEAF/TEX" in tex_leaf_format.aliases
        assert get_native_format("TEX/LEAF") is not None
        assert get_native_format("LEAF/TEX") is not None

    def test_probe_rejects_invalid_and_accepts_valid(self, tex_leaf_format):
        # Too short
        with BinaryReader(_MAGIC + _VERSION) as reader:
            assert tex_leaf_format.probe(reader) is False

        # Wrong magic
        bad_magic = bytearray(_HEADER_SIZE + _ENTRY_SIZE)
        bad_magic[0:4] = b"NOPE"
        bad_magic[4:12] = _VERSION
        struct.pack_into("<i", bad_magic, 12, 1)
        with BinaryReader(bytes(bad_magic)) as reader:
            assert tex_leaf_format.probe(reader) is False

        # Wrong version string
        bad_ver = bytearray(_HEADER_SIZE + _ENTRY_SIZE)
        bad_ver[0:4] = _MAGIC
        bad_ver[4:12] = b"PACK0.01"
        struct.pack_into("<i", bad_ver, 12, 1)
        with BinaryReader(bytes(bad_ver)) as reader:
            assert tex_leaf_format.probe(reader) is False

        # Zero / negative count
        for bad_count in (0, -1, 0x40000):
            bad = bytearray(_HEADER_SIZE + _ENTRY_SIZE)
            bad[0:4] = _MAGIC
            bad[4:12] = _VERSION
            struct.pack_into("<i", bad, 12, bad_count)
            with BinaryReader(bytes(bad)) as reader:
                assert tex_leaf_format.probe(reader) is False

        # Truncated directory table
        trunc = bytearray(_HEADER_SIZE + _ENTRY_SIZE)
        trunc[0:4] = _MAGIC
        trunc[4:12] = _VERSION
        struct.pack_into("<i", trunc, 12, 2)
        with BinaryReader(bytes(trunc)) as reader:
            assert tex_leaf_format.probe(reader) is False

        # First entry out of bounds
        oob = bytearray(_HEADER_SIZE + _ENTRY_SIZE)
        oob[0:4] = _MAGIC
        oob[4:12] = _VERSION
        struct.pack_into("<i", oob, 12, 1)
        oob[_HEADER_SIZE : _HEADER_SIZE + 5] = b"a.tga"
        struct.pack_into("<II", oob, _HEADER_SIZE + _NAME_SIZE, 0, 16)
        with BinaryReader(bytes(oob)) as reader:
            assert tex_leaf_format.probe(reader) is False

        # Valid synthetic archive
        valid = _build_tex_leaf([("bg01.tga", b"PIXELDATA")])
        with BinaryReader(valid) as reader:
            assert tex_leaf_format.probe(reader) is True

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tex_leaf_format, tmp_path: Path):
        dummy_path = tmp_path / "bad.tex"

        # Truncated before header
        with BinaryReader(b"TEX PACK0.02") as reader:
            with pytest.raises(CorruptArchiveError):
                tex_leaf_format.list_entries(reader, dummy_path)

        # Invalid magic
        bad_magic = b"BAD " + _VERSION + struct.pack("<i", 1) + b"\x00" * 16
        with BinaryReader(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                tex_leaf_format.list_entries(reader, dummy_path)

        # Invalid version
        bad_ver = _MAGIC + b"PACK9.99" + struct.pack("<i", 1) + b"\x00" * 16
        with BinaryReader(bad_ver) as reader:
            with pytest.raises(CorruptArchiveError):
                tex_leaf_format.list_entries(reader, dummy_path)

        # Invalid count
        bad_count = _MAGIC + _VERSION + struct.pack("<i", 0) + b"\x00" * 16
        with BinaryReader(bad_count) as reader:
            with pytest.raises(CorruptArchiveError):
                tex_leaf_format.list_entries(reader, dummy_path)

        # Truncated index
        trunc_index = _MAGIC + _VERSION + struct.pack("<i", 2) + b"\x00" * (16 + _ENTRY_SIZE)
        with BinaryReader(trunc_index) as reader:
            with pytest.raises(CorruptArchiveError):
                tex_leaf_format.list_entries(reader, dummy_path)

        # Empty entry name
        empty_name = bytearray(_HEADER_SIZE + _ENTRY_SIZE)
        empty_name[0:4] = _MAGIC
        empty_name[4:12] = _VERSION
        struct.pack_into("<i", empty_name, 12, 1)
        with BinaryReader(bytes(empty_name)) as reader:
            with pytest.raises(CorruptArchiveError):
                tex_leaf_format.list_entries(reader, dummy_path)

        # Out-of-bounds entry offset/size
        oob = bytearray(_HEADER_SIZE + _ENTRY_SIZE + 4)
        oob[0:4] = _MAGIC
        oob[4:12] = _VERSION
        struct.pack_into("<i", oob, 12, 1)
        oob[_HEADER_SIZE : _HEADER_SIZE + 5] = b"x.bmp"
        struct.pack_into("<II", oob, _HEADER_SIZE + _NAME_SIZE, 2, 10)
        with BinaryReader(bytes(oob)) as reader:
            with pytest.raises(CorruptArchiveError):
                tex_leaf_format.list_entries(reader, dummy_path)

        # read_entry bounds checks
        valid = _build_tex_leaf([("ok.bin", b"hello")])
        with BinaryReader(valid) as reader:
            with pytest.raises(CorruptArchiveError):
                tex_leaf_format.read_entry(reader, Entry(name="oob.bin", size=100, offset=len(valid)))
            with pytest.raises(CorruptArchiveError):
                tex_leaf_format.read_entry(reader, Entry(name="neg_off.bin", size=1, offset=-1))
            with pytest.raises(CorruptArchiveError):
                tex_leaf_format.read_entry(reader, Entry(name="neg_sz.bin", size=-1, offset=0))

    def test_open_list_read_synthetic(self, tmp_path: Path):
        data_tga = b"\x00\x00\x02" + b"LeafTexturePayload" * 4
        data_bmp = b"BM" + b"\x11\x22\x33\x44"
        arc_path = tmp_path / "sample.tex"
        arc_path.write_bytes(
            _build_tex_leaf(
                [
                    ("bg01.tga", data_tga),
                    ("icon.bmp", data_bmp),
                    ("empty.bin", b""),
                ]
            )
        )

        arc = garex.open_archive(arc_path, backend="native")
        assert arc.info.format == "TEX/LEAF"
        assert arc.info.count == 3
        assert arc.info.backend == "native"

        entries = arc.entries()
        assert [e.name for e in entries] == ["bg01.tga", "icon.bmp", "empty.bin"]
        assert entries[0].type == "image"
        assert entries[0].size == len(data_tga)
        assert not entries[0].is_packed
        assert entries[1].type == "image"
        assert entries[2].size == 0

        assert arc.read("bg01.tga") == data_tga
        assert arc.read("icon.bmp") == data_bmp
        assert arc.read("empty.bin") == b""

    def test_create_roundtrip(self, tex_leaf_format, tmp_path: Path):
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        payloads = {
            "tex_a.tga": b"TGA_DATA_" * 16,
            "tex_b.png": b"\x89PNG\r\n\x1a\n" + b"BODY",
            "zero.dat": b"",
        }
        for name, data in payloads.items():
            (src_dir / name).write_bytes(data)

        arc_path = tmp_path / "created.tex"
        with arc_path.open("wb") as fp:
            tex_leaf_format.create(fp, list(payloads.keys()), base_dir=src_dir)

        arc = garex.open_archive(arc_path, backend="native")
        assert arc.info.format == "TEX/LEAF"
        assert arc.info.count == len(payloads)
        assert [e.name for e in arc.entries()] == list(payloads.keys())
        for name, expected in payloads.items():
            assert arc.read(name) == expected

    def test_create_validation_errors(self, tex_leaf_format, tmp_path: Path):
        buf = io.BytesIO()
        with pytest.raises(ValueError):
            tex_leaf_format.create(buf, [])

        long_name = "a" * (_NAME_SIZE + 1) + ".tga"
        (tmp_path / long_name).write_bytes(b"x")
        with pytest.raises(ValueError):
            tex_leaf_format.create(buf, [long_name], base_dir=tmp_path)

    @pytest.mark.bridge
    def test_bridge_differential_synthetic(self, tmp_path: Path):
        entries = [
            ("alpha.tga", b"AlphaLeafTex" * 8),
            ("beta.bmp", b"BM" + bytes(range(32))),
        ]
        arc_path = tmp_path / "diff.tex"
        arc_path.write_bytes(_build_tex_leaf(entries))

        try:
            arc_bridge = garex.open_archive(arc_path, backend="bridge")
        except Exception as exc:
            pytest.skip(f"Bridge backend unavailable: {exc}")

        arc_native = garex.open_archive(arc_path, backend="native")
        native_entries = arc_native.entries()
        bridge_entries = arc_bridge.entries()
        assert len(native_entries) == len(bridge_entries)

        for e_nat, e_br in zip(native_entries, bridge_entries):
            assert e_nat.name == e_br.name
            nat_data = arc_native.read(e_nat.name)
            br_data = arc_bridge.read(e_br.name)
            assert hashlib.sha256(nat_data).hexdigest() == hashlib.sha256(br_data).hexdigest()
