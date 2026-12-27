"""Integration tests for BELL-DA DAT/BLD native format decoder and creator."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.bellda_bld import (
    BLD_MAGIC,
    ENTRY_RECORD_SIZE,
    HEADER_SIZE,
    BellDaBldFormat,
)
from garex.errors import CorruptArchiveError


def _lzss_literal_encode(data: bytes) -> bytes:
    """Encode bytes as valid Okumura LZSS literal-only blocks (every ctl byte = 0xFF)."""
    out = bytearray()
    for i in range(0, len(data), 8):
        chunk = data[i : i + 8]
        ctl = (1 << len(chunk)) - 1
        out.append(ctl)
        out.extend(chunk)
    return bytes(out)


def _build_bld(entries: list[tuple[bytes, bytes]], *, version: bytes = b"0\x1a\x1a\x1a") -> bytes:
    """Build a synthetic DAT/BLD archive byte buffer."""
    data_blob = b"".join(payload for _name, payload in entries)
    index_offset = HEADER_SIZE + len(data_blob)

    header = bytearray(HEADER_SIZE)
    header[0:4] = BLD_MAGIC
    header[4:8] = version[:4].ljust(4, b"\x00")
    struct.pack_into("<hI", header, 0x08, len(entries), index_offset)

    index = bytearray()
    for raw_name, payload in entries:
        rec = bytearray(ENTRY_RECORD_SIZE)
        rec[: len(raw_name)] = raw_name[:12]
        struct.pack_into("<I", rec, 0x0C, len(payload))
        index.extend(rec)

    return bytes(header) + data_blob + bytes(index)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class TestBellDaBldRegistration:
    def test_registered_by_tag(self) -> None:
        fmt = get_native_format("DAT/BLD")
        assert isinstance(fmt, BellDaBldFormat)
        assert fmt.tag == "DAT/BLD"
        assert fmt.can_write is True
        assert fmt.extensions == ("dat", "bld")
        assert fmt.aliases == ()


class TestBellDaBldValidation:
    def test_invalid_signature_rejected(self) -> None:
        fmt = BellDaBldFormat()
        bad = b"NOPE" + b"\x00" * 60
        reader = BinaryReader(bad, name="bad.bld")
        assert fmt.probe(reader) is False
        with pytest.raises(CorruptArchiveError, match="Invalid DAT/BLD signature"):
            fmt.list_entries(reader, Path("bad.bld"))

    @pytest.mark.parametrize("bad_ver", [b"2\x1a\x1a\x1a", b"99\x00\x00", b"X\x1a\x1a\x1a"])
    def test_unsupported_version_rejected(self, bad_ver: bytes) -> None:
        fmt = BellDaBldFormat()
        blob = _build_bld([(b"a.txt", b"hello")], version=bad_ver)
        reader = BinaryReader(blob, name="badver.bld")
        assert fmt.probe(reader) is False
        with pytest.raises(CorruptArchiveError, match="Unsupported DAT/BLD version"):
            fmt.list_entries(reader, Path("badver.bld"))

    @pytest.mark.parametrize("valid_ver", [b"0\x1a\x1a\x1a", b"1\x1a\x1a\x1a", b"12\x1a\x1a", b"3\x00\x00\x00"])
    def test_valid_versions_accepted(self, valid_ver: bytes) -> None:
        fmt = BellDaBldFormat()
        blob = _build_bld([(b"a.txt", b"ok")], version=valid_ver)
        reader = BinaryReader(blob, name="ver.bld")
        assert fmt.probe(reader) is True
        info, entries = fmt.list_entries(reader, Path("ver.bld"))
        assert info.count == 1
        assert fmt.read_entry(reader, entries[0]) == b"ok"

    def test_truncated_header_raises(self) -> None:
        fmt = BellDaBldFormat()
        reader = BinaryReader(b"BLD00\x1a\x1a\x1a", name="short.bld")
        assert fmt.probe(reader) is False
        with pytest.raises(CorruptArchiveError, match="truncated"):
            fmt.list_entries(reader, Path("short.bld"))

    def test_invalid_count_raises(self) -> None:
        fmt = BellDaBldFormat()
        header = bytearray(HEADER_SIZE + ENTRY_RECORD_SIZE)
        header[0:4] = BLD_MAGIC
        header[4:8] = b"0\x1a\x1a\x1a"
        struct.pack_into("<hI", header, 0x08, 0, HEADER_SIZE)
        reader = BinaryReader(bytes(header), name="zero.bld")
        assert fmt.probe(reader) is False
        with pytest.raises(CorruptArchiveError, match="count"):
            fmt.list_entries(reader, Path("zero.bld"))

    def test_index_out_of_bounds_raises(self) -> None:
        fmt = BellDaBldFormat()
        header = bytearray(HEADER_SIZE + 4)
        header[0:4] = BLD_MAGIC
        header[4:8] = b"0\x1a\x1a\x1a"
        struct.pack_into("<hI", header, 0x08, 1, 0x100)
        reader = BinaryReader(bytes(header), name="oob_idx.bld")
        assert fmt.probe(reader) is False
        with pytest.raises(CorruptArchiveError, match="index offset"):
            fmt.list_entries(reader, Path("oob_idx.bld"))

    def test_overlapping_index_rejected(self) -> None:
        fmt = BellDaBldFormat()
        header = bytearray(HEADER_SIZE)
        header[0:4] = BLD_MAGIC
        header[4:8] = b"0\x1a\x1a\x1a"
        struct.pack_into("<hI", header, 0x08, 1, HEADER_SIZE)
        rec = bytearray(ENTRY_RECORD_SIZE)
        rec[:5] = b"a.bin"
        struct.pack_into("<I", rec, 0x0C, 8)
        reader = BinaryReader(bytes(header) + bytes(rec), name="overlap.bld")
        assert fmt.probe(reader) is False
        with pytest.raises(CorruptArchiveError, match="overlaps"):
            fmt.list_entries(reader, Path("overlap.bld"))


class TestBellDaBldRoundTripAndCompression:
    def test_create_open_read_roundtrip_sha256(self, tmp_path: Path) -> None:
        fmt = BellDaBldFormat()
        src = tmp_path / "src"
        src.mkdir()
        files_data = {
            "test.txt": b"Hello BELL-DA archive!",
            "empty.bin": b"",
            "data.bin": bytes(range(256)) * 4,
        }
        for name, content in files_data.items():
            (src / name).write_bytes(content)

        arc_path = tmp_path / "out.bld"
        with open(arc_path, "wb") as fp:
            fmt.create(fp, list(files_data.keys()), base_dir=src)

        with BinaryReader.open_file(arc_path) as reader:
            assert fmt.probe(reader) is True
            info, entries = fmt.list_entries(reader, arc_path)
            assert info.format == "DAT/BLD"
            assert info.count == len(files_data)
            for entry in entries:
                got = fmt.read_entry(reader, entry)
                assert _sha256(got) == _sha256(files_data[entry.name])

    def test_create_rejects_long_name(self, tmp_path: Path) -> None:
        fmt = BellDaBldFormat()
        long_name = "this_name_is_way_too_long.txt"
        (tmp_path / long_name).write_bytes(b"x")
        with open(tmp_path / "out.bld", "wb") as fp:
            with pytest.raises(ValueError, match="exceeds 12 bytes"):
                fmt.create(fp, [long_name], base_dir=tmp_path)

    def test_mk2_e1_scrambled_lzss_bpr02_entry(self) -> None:
        expected = b"AAAA" + b"XYZ" + b"BBBBBBBB"
        bpr_stream = (
            b"BPR02"
            + bytes([3])
            + struct.pack("<i", 4)
            + b"A"
            + bytes([0])
            + struct.pack("<i", 3)
            + b"XYZ"
            + bytes([3])
            + struct.pack("<i", 8)
            + b"B"
            + bytes([0xFF])
        )
        lzss_bytes = bytearray(_lzss_literal_encode(bpr_stream))
        assert len(lzss_bytes) >= 14
        # Apply forward scramble (same swaps since swapping is an involution)
        lzss_bytes[7], lzss_bytes[11] = lzss_bytes[11], lzss_bytes[7]
        lzss_bytes[9], lzss_bytes[12] = lzss_bytes[12], lzss_bytes[9]

        wrapped = b"E1" + struct.pack("<II", len(lzss_bytes), len(expected)) + bytes(lzss_bytes)
        blob = _build_bld([(b"pack.bin", wrapped)])

        fmt = BellDaBldFormat()
        reader = BinaryReader(blob, name="packed.bld")
        _info, entries = fmt.list_entries(reader, Path("packed.bld"))
        assert fmt.read_entry(reader, entries[0]) == expected

    def test_mk2_c1_lzss_bpr01_entry(self) -> None:
        expected = b"111111hello"
        bpr_stream = (
            b"BPR01"
            + bytes([1])
            + struct.pack("<i", 6)
            + b"1"
            + bytes([0])
            + struct.pack("<i", 5)
            + b"hello"
            + bytes([0xFF])
        )
        lzss_bytes = _lzss_literal_encode(bpr_stream)
        wrapped = b"C1" + struct.pack("<II", len(lzss_bytes), len(expected)) + lzss_bytes
        blob = _build_bld([(b"bpr1.bin", wrapped)])

        fmt = BellDaBldFormat()
        reader = BinaryReader(blob, name="packed1.bld")
        _info, entries = fmt.list_entries(reader, Path("packed1.bld"))
        assert fmt.read_entry(reader, entries[0]) == expected

    def test_optional_bridge_parity(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        bridge = get_bridge_backend()
        if bridge is None:
            pytest.skip("GARbro bridge backend not available")

        fmt = BellDaBldFormat()
        src = tmp_path / "src"
        src.mkdir()
        (src / "hello.txt").write_bytes(b"bridge parity check!")
        arc_path = tmp_path / "parity.bld"
        with open(arc_path, "wb") as fp:
            fmt.create(fp, ["hello.txt"], base_dir=src)

        native_reader = BinaryReader.open_file(arc_path)
        try:
            native_info, native_entries = fmt.list_entries(native_reader, arc_path)
            native_data = fmt.read_entry(native_reader, native_entries[0])
        finally:
            native_reader.close()

        bridge_info, bridge_entries = bridge.list_entries(arc_path)
        assert native_info.count == bridge_info.count
        assert native_entries[0].name == bridge_entries[0].name
        assert native_data == bridge.read_entry(arc_path, bridge_entries[0])
