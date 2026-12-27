"""Integration and hardening tests for pure-Python YOX ADV+++ DAT/YOX decoder and creator."""

from __future__ import annotations

import dataclasses
import os
import struct
import zlib
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE, BinaryReader
from garex.errors import CorruptArchiveError

YOX_MAGIC = b"YOX\x00"
HEADER_SIZE = 0x10
YOX_FLAG_PACKED = 2


def _pack_yox_chunk(data: bytes, *, flags: int = YOX_FLAG_PACKED, unpacked_size: int | None = None) -> bytes:
    """Wrap raw bytes in a YOX compressed sub-chunk."""
    compressed = zlib.compress(data)
    usize = len(data) if unpacked_size is None else unpacked_size
    return struct.pack("<4sIII", YOX_MAGIC, flags, usize, 0) + compressed


def _build_yox(
    payloads: list[bytes],
    *,
    entry_size: int = 8,
    index_offset: int = HEADER_SIZE,
    magic: bytes = YOX_MAGIC,
    count_override: int | None = None,
) -> bytes:
    """Build a synthetic DAT/YOX archive with either 8-byte or 16-byte index records."""
    assert entry_size in (8, 16)
    count = len(payloads) if count_override is None else count_override
    data_start = index_offset + len(payloads) * entry_size

    header = struct.pack("<4sIIi", magic, 0, index_offset, count)
    index = bytearray()
    blob = bytearray()
    cursor = data_start
    for data in payloads:
        if entry_size == 8:
            index += struct.pack("<II", cursor, len(data))
        else:
            index += struct.pack("<IIII", cursor, len(data), 0, 0)
        blob += data
        cursor += len(data)

    return header + bytes(index) + bytes(blob)


def _build_raw_yox(
    count: int,
    index_offset: int,
    records: list[tuple[int, int]],
    payload: bytes = b"",
    *,
    entry_size: int = 8,
    magic: bytes = YOX_MAGIC,
) -> bytes:
    """Build a DAT/YOX archive with arbitrary (possibly corrupt) header and index entries."""
    header = struct.pack("<4sIIi", magic, 0, index_offset, count)
    index = bytearray()
    for offset, size in records:
        if entry_size == 8:
            index += struct.pack("<II", offset, size)
        else:
            index += struct.pack("<IIII", offset, size, 0, 0)
    return header + bytes(index) + payload


class TestNativeDatYox:
    """Test suite for YOX ADV+++ DAT/YOX native format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("DAT/YOX")
        assert fmt is not None
        assert fmt.tag == "DAT/YOX"
        assert fmt.extensions == ("dat",)
        assert fmt.can_write is True
        assert get_native_format("YOX") is fmt
        assert get_native_format("yox") is fmt

    def test_probe_valid_and_invalid(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/YOX")
        assert fmt is not None
        backend = NativeBackend()

        # Valid 8-byte index archive
        valid_8 = tmp_path / "valid8.dat"
        valid_8.write_bytes(_build_yox([b"hello", b"world"], entry_size=8))
        with BinaryReader.open_file(valid_8) as reader:
            assert fmt.probe(reader)
        probe_info = backend.probe(valid_8)
        assert probe_info is not None
        assert probe_info["format"] == "DAT/YOX"

        # Valid 16-byte index archive
        valid_16 = tmp_path / "valid16.dat"
        valid_16.write_bytes(_build_yox([b"alpha", b"beta"], entry_size=16))
        with BinaryReader.open_file(valid_16) as reader:
            assert fmt.probe(reader)
        probe_info_16 = backend.probe(valid_16)
        assert probe_info_16 is not None
        assert probe_info_16["format"] == "DAT/YOX"

        # Wrong magic
        bad_magic = tmp_path / "bad_magic.dat"
        bad_magic.write_bytes(_build_yox([b"1234"], magic=b"NOPE"))
        with BinaryReader.open_file(bad_magic) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(bad_magic) is None

        # Non-null 4th magic byte
        bad_magic4 = tmp_path / "bad_magic4.dat"
        bad_magic4.write_bytes(_build_yox([b"1234"], magic=b"YOX1"))
        with BinaryReader.open_file(bad_magic4) as reader:
            assert not fmt.probe(reader)

        # Truncated header
        tiny = tmp_path / "tiny.dat"
        tiny.write_bytes(b"YOX\x00\x00\x00\x00\x00")
        with BinaryReader.open_file(tiny) as reader:
            assert not fmt.probe(reader)

        # Random bytes
        rand = tmp_path / "rand.dat"
        rand.write_bytes(os.urandom(128))
        with BinaryReader.open_file(rand) as reader:
            assert not fmt.probe(reader)

        # Zero / negative / insane count
        for name, cnt in [("zero", 0), ("neg", -1), ("huge", 0x40000)]:
            p = tmp_path / f"{name}.dat"
            p.write_bytes(_build_raw_yox(cnt, HEADER_SIZE, []))
            with BinaryReader.open_file(p) as reader:
                assert not fmt.probe(reader)

        # index_offset inside header
        bad_idx = tmp_path / "bad_idx.dat"
        bad_idx.write_bytes(_build_raw_yox(1, 0x08, [(0x20, 4)], b"abcd"))
        with BinaryReader.open_file(bad_idx) as reader:
            assert not fmt.probe(reader)

        # index_offset >= file_size
        past_eof = tmp_path / "past_eof.dat"
        past_eof.write_bytes(_build_raw_yox(1, 0x100, []))
        with BinaryReader.open_file(past_eof) as reader:
            assert not fmt.probe(reader)

        # Both 8-byte and 16-byte index checks fail (size == 0)
        zero_sz = tmp_path / "zero_sz.dat"
        zero_sz.write_bytes(_build_raw_yox(1, HEADER_SIZE, [(0x18, 0)], b"abcd"))
        with BinaryReader.open_file(zero_sz) as reader:
            assert not fmt.probe(reader)

        # Both 8-byte and 16-byte index checks fail (out of bounds)
        oob = tmp_path / "oob.dat"
        oob.write_bytes(_build_raw_yox(1, HEADER_SIZE, [(0x18, 999)], b"abcd"))
        with BinaryReader.open_file(oob) as reader:
            assert not fmt.probe(reader)

    def test_synthetic_8byte_raw_and_packed(self, tmp_path: Path) -> None:
        png_raw = b"\x89PNG\r\n\x1a\n" + b"png-raw-data" * 4
        ogg_raw = b"OggS" + b"\x00\x01\x02\x03" * 8
        bmp_packed_src = b"BM" + b"\x00" * 30 + b"bitmap-pixels" * 5
        script_packed_src = b"YOX script payload line 1\n" * 6
        empty_packed_src = b""
        unpacked_yox_chunk = struct.pack("<4sIII", YOX_MAGIC, 0, 8, 0) + b"RAWDATA!"

        arc_path = tmp_path / "sample8.dat"
        arc_path.write_bytes(
            _build_yox(
                [
                    png_raw,
                    ogg_raw,
                    _pack_yox_chunk(bmp_packed_src),
                    _pack_yox_chunk(script_packed_src),
                    _pack_yox_chunk(empty_packed_src),
                    unpacked_yox_chunk,
                ],
                entry_size=8,
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/YOX"
            assert len(arc) == 6
            entries = arc.entries()

            assert [e.name for e in entries] == [
                "00000.png",
                "00001.ogg",
                "00002.bmp",
                "00003",
                "00004",
                "00005",
            ]
            assert entries[0].type == "image"
            assert entries[0].packed_size is None
            assert entries[1].type == "audio"
            assert entries[1].packed_size is None
            assert entries[2].type == "image"
            assert entries[2].size == len(bmp_packed_src)
            assert entries[2].packed_size is not None
            assert entries[3].size == len(script_packed_src)
            assert entries[3].packed_size is not None
            assert entries[4].size == 0
            assert entries[4].packed_size is not None
            assert entries[5].packed_size is None

            assert arc.read("00000.png") == png_raw
            assert arc.read("00001.ogg") == ogg_raw
            assert arc.read("00002.bmp") == bmp_packed_src
            assert arc.read("00003") == script_packed_src
            assert arc.read("00004") == empty_packed_src
            assert arc.read("00005") == unpacked_yox_chunk

    def test_synthetic_16byte_index_fallback(self, tmp_path: Path) -> None:
        p0 = b"\x89PNG\r\n\x1a\n" + b"img16" * 8
        p1 = b"RIFF" + struct.pack("<I", 20) + b"WAVE" + b"\x00" * 16
        arc_path = tmp_path / "sample16.dat"
        arc_path.write_bytes(_build_yox([p0, _pack_yox_chunk(p1)], entry_size=16))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/YOX"
            entries = arc.entries()
            assert [e.name for e in entries] == ["00000.png", "00001.wav"]
            assert entries[0].type == "image"
            assert entries[1].type == "audio"
            assert arc.read("00000.png") == p0
            assert arc.read("00001.wav") == p1

    def test_create_and_read_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        a_data = b"YOX archive text entry " * 20
        b_data = b"\x89PNG\r\n\x1a\n" + b"\x01\x02\x03\x04" * 16
        c_data = b""
        (src_dir / "a.txt").write_bytes(a_data)
        (src_dir / "b.png").write_bytes(b_data)
        (src_dir / "c.bin").write_bytes(c_data)

        arc_path = tmp_path / "created.dat"
        with garex.create_archive(
            arc_path,
            ["a.txt", "b.png", "c.bin"],
            base_dir=src_dir,
            format="YOX",
            backend="native",
        ) as created:
            assert created.format == "DAT/YOX"
            assert len(created) == 3

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/YOX"
            entries = arc.entries()
            assert [e.name for e in entries] == ["00000", "00001.png", "00002"]
            assert entries[1].type == "image"
            assert arc.read("00000") == a_data
            assert arc.read("00001.png") == b_data
            assert arc.read("00002") == c_data

    def test_corrupt_bounds_and_zlib_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/YOX")
        assert fmt is not None

        # Truncated header
        short_hdr = tmp_path / "short.dat"
        short_hdr.write_bytes(b"YOX\x00\x00\x00")
        with BinaryReader.open_file(short_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short_hdr)

        # Wrong magic
        bad_magic = tmp_path / "bad_magic.dat"
        bad_magic.write_bytes(_build_yox([b"abcd"], magic=b"BAD!"))
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Insane count
        insane = tmp_path / "insane.dat"
        insane.write_bytes(_build_raw_yox(0x40000, HEADER_SIZE, []))
        with BinaryReader.open_file(insane) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, insane)

        # Entry overlapping header
        ov_hdr = tmp_path / "ov_hdr.dat"
        ov_hdr.write_bytes(_build_raw_yox(1, HEADER_SIZE, [(0x04, 8)], b"12345678"))
        with BinaryReader.open_file(ov_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, ov_hdr)

        # Entry overlapping index table
        ov_idx = tmp_path / "ov_idx.dat"
        ov_idx.write_bytes(_build_raw_yox(1, HEADER_SIZE, [(HEADER_SIZE, 8)], b"12345678"))
        with BinaryReader.open_file(ov_idx) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, ov_idx)

        # Entry size == 0
        zero_sz = tmp_path / "zero_sz.dat"
        zero_sz.write_bytes(_build_raw_yox(1, HEADER_SIZE, [(0x18, 0)], b"abcd"))
        with BinaryReader.open_file(zero_sz) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, zero_sz)

        # Packed YOX chunk truncated (< 0x10 bytes)
        trunc_chunk = tmp_path / "trunc_chunk.dat"
        trunc_chunk.write_bytes(_build_yox([YOX_MAGIC + struct.pack("<I", YOX_FLAG_PACKED)]))
        with BinaryReader.open_file(trunc_chunk) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_chunk)

        # Packed YOX chunk with empty compressed payload (size == 0x10)
        empty_comp = tmp_path / "empty_comp.dat"
        empty_comp.write_bytes(_build_yox([struct.pack("<4sIII", YOX_MAGIC, YOX_FLAG_PACKED, 10, 0)]))
        with BinaryReader.open_file(empty_comp) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_comp)

        # Corrupt zlib stream
        corrupt_zlib = tmp_path / "corrupt_zlib.dat"
        bad_chunk = struct.pack("<4sIII", YOX_MAGIC, YOX_FLAG_PACKED, 16, 0) + b"\x78\x9c\xff\xff\xff\xff"
        corrupt_zlib.write_bytes(_build_yox([bad_chunk]))
        with BinaryReader.open_file(corrupt_zlib) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, corrupt_zlib)

        # Unpacked size exceeds DEFAULT_MAX_DECOMPRESS_SIZE
        bomb_hdr = tmp_path / "bomb_hdr.dat"
        bomb_chunk = _pack_yox_chunk(b"small", unpacked_size=DEFAULT_MAX_DECOMPRESS_SIZE + 1)
        bomb_hdr.write_bytes(_build_yox([bomb_chunk]))
        with BinaryReader.open_file(bomb_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bomb_hdr)

        # Decompressed data exceeds declared unpacked_size
        overflow = tmp_path / "overflow.dat"
        overflow_chunk = _pack_yox_chunk(b"A" * 64, unpacked_size=8)
        overflow.write_bytes(_build_yox([overflow_chunk]))
        with BinaryReader.open_file(overflow) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, overflow)

        # read_entry with tampered out-of-bounds offset/size
        valid = tmp_path / "valid.dat"
        valid.write_bytes(_build_yox([_pack_yox_chunk(b"safe payload")]))
        with BinaryReader.open_file(valid) as reader:
            _, entries = fmt.list_entries(reader, valid)
            bad_entry = dataclasses.replace(entries[0], packed_size=99999)
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, bad_entry)

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/YOX")
        assert fmt is not None

        out = tmp_path / "invalid.dat"
        with open(out, "wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, [], base_dir=tmp_path)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        p0 = b"\x89PNG\r\n\x1a\n" + b"bridge-parity-raw" * 4
        p1 = b"bridge-parity-zlib-payload" * 8
        arc_path = tmp_path / "parity.dat"
        arc_path.write_bytes(_build_yox([p0, _pack_yox_chunk(p1)]))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "DAT/YOX"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert Path(be.name).stem == Path(ne.name).stem
                assert be.size == ne.size
                assert bridge_arc.read(be.name) == native_data[ne.name]
