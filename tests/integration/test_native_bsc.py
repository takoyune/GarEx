"""Integration and differential tests for pure-Python Bishop BSC archive codec."""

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

_BSC_MAGIC = b"BSS-Composition\x00"
_HEADER_SIZE = 0x20
_ENTRY_HEADER_SIZE = 0x40
_ENTRY_DATA_SIZE_OFFSET = 0x36


def _make_bsg(payload: bytes, *, tag: bytes = b"BSS-Graphics\x00") -> bytes:
    """Build a synthetic BSG entry with a 0x40-byte header and payload size at 0x36."""
    header = bytearray(_ENTRY_HEADER_SIZE)
    header[: len(tag)] = tag
    struct.pack_into("<I", header, _ENTRY_DATA_SIZE_OFFSET, len(payload))
    return bytes(header) + payload


def _build_bsc(entries: list[bytes]) -> bytes:
    """Build a synthetic Bishop BSC archive matching ArcBSC.cs layout."""
    count = len(entries)
    assert 0 <= count <= 255
    header = bytearray(_HEADER_SIZE)
    header[: len(_BSC_MAGIC)] = _BSC_MAGIC
    header[0x11] = count
    return bytes(header) + b"".join(entries)


class TestNativeBsc:
    """Test suite for Bishop BSC native format decoder and writer."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("BSC")
        assert fmt is not None
        assert fmt.tag == "BSC"
        assert fmt.extensions == ("bsc", "bsg")
        assert fmt.kind == "archive"
        assert fmt.can_write is True
        assert get_native_format("BISHOP/BSC") is fmt

    def test_probe_valid_and_invalid(self, tmp_path: Path) -> None:
        fmt = get_native_format("BSC")
        assert fmt is not None
        backend = NativeBackend()

        # Valid BSC
        valid_path = tmp_path / "valid.bsc"
        valid_path.write_bytes(_build_bsc([_make_bsg(b"pixeldata0"), _make_bsg(b"pixeldata12345")]))
        with BinaryReader.open_file(valid_path) as reader:
            assert fmt.probe(reader) is True
        probed = backend.probe(valid_path)
        assert probed is not None
        assert probed["format"] == "BSC"

        # Wrong magic (starts with BSS- but not BSS-Composition\0)
        wrong_sig = tmp_path / "wrong_sig.bsc"
        raw = bytearray(_build_bsc([_make_bsg(b"abc")]))
        raw[0:16] = b"BSS-OtherFormat\x00"
        wrong_sig.write_bytes(bytes(raw))
        with BinaryReader.open_file(wrong_sig) as reader:
            assert fmt.probe(reader) is False
        assert backend.probe(wrong_sig) is None

        # Random bytes
        rand_file = tmp_path / "random.bsc"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert fmt.probe(reader) is False

        # Truncated header (< 0x20)
        tiny_file = tmp_path / "tiny.bsc"
        tiny_file.write_bytes(_BSC_MAGIC + b"\x00\x01")
        with BinaryReader.open_file(tiny_file) as reader:
            assert fmt.probe(reader) is False

        # Zero count
        zero_count = tmp_path / "zero.bsc"
        hdr = bytearray(_HEADER_SIZE)
        hdr[: len(_BSC_MAGIC)] = _BSC_MAGIC
        hdr[0x11] = 0
        zero_count.write_bytes(bytes(hdr))
        with BinaryReader.open_file(zero_count) as reader:
            assert fmt.probe(reader) is False

        # Entry header truncated
        trunc_hdr = tmp_path / "trunc_entry_hdr.bsc"
        hdr = bytearray(_HEADER_SIZE)
        hdr[: len(_BSC_MAGIC)] = _BSC_MAGIC
        hdr[0x11] = 1
        trunc_hdr.write_bytes(bytes(hdr) + b"\x00" * 0x20)
        with BinaryReader.open_file(trunc_hdr) as reader:
            assert fmt.probe(reader) is False

        # Entry payload extends past EOF
        trunc_payload = tmp_path / "trunc_payload.bsc"
        bsg = bytearray(_make_bsg(b"short"))
        struct.pack_into("<I", bsg, _ENTRY_DATA_SIZE_OFFSET, 1024)
        trunc_payload.write_bytes(_build_bsc([bytes(bsg)]))
        with BinaryReader.open_file(trunc_payload) as reader:
            assert fmt.probe(reader) is False

    def test_synthetic_open_list_read_and_extract(self, tmp_path: Path) -> None:
        e0 = _make_bsg(b"BSG-image-zero-payload")
        e1 = _make_bsg(b"BSG-image-one-" + bytes(range(32)))
        e2 = _make_bsg(b"")

        arc_path = tmp_path / "composite.bsc"
        arc_path.write_bytes(_build_bsc([e0, e1, e2]))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.info.format == "BSC"
            assert arc.info.backend == "native"
            assert arc.info.count == 3

            entries = arc.entries()
            assert [e.name for e in entries] == [
                "composite#000.bsg",
                "composite#001.bsg",
                "composite#002.bsg",
            ]
            assert all(e.type == "image" for e in entries)
            assert [e.size for e in entries] == [len(e0), len(e1), len(e2)]
            assert entries[0].offset == _HEADER_SIZE
            assert entries[1].offset == _HEADER_SIZE + len(e0)
            assert entries[2].offset == _HEADER_SIZE + len(e0) + len(e1)

            assert arc.read("composite#000.bsg") == e0
            assert arc.read("composite#001.bsg") == e1
            assert arc.read("composite#002.bsg") == e2

            out_dir = tmp_path / "extracted"
            arc.extract_all(out_dir)
            assert (out_dir / "composite#000.bsg").read_bytes() == e0
            assert (out_dir / "composite#001.bsg").read_bytes() == e1
            assert (out_dir / "composite#002.bsg").read_bytes() == e2

    def test_corrupt_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("BSC")
        assert fmt is not None

        # Truncated archive header
        short_hdr = tmp_path / "short.bsc"
        short_hdr.write_bytes(_BSC_MAGIC)
        with BinaryReader.open_file(short_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short_hdr)

        # Invalid magic
        bad_magic = tmp_path / "bad_magic.bsc"
        raw = bytearray(_build_bsc([_make_bsg(b"ok")]))
        raw[0:4] = b"NOPE"
        bad_magic.write_bytes(bytes(raw))
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Zero count
        zero_cnt = tmp_path / "zero.bsc"
        hdr = bytearray(_HEADER_SIZE)
        hdr[: len(_BSC_MAGIC)] = _BSC_MAGIC
        hdr[0x11] = 0
        zero_cnt.write_bytes(bytes(hdr))
        with BinaryReader.open_file(zero_cnt) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, zero_cnt)

        # Truncated entry header
        trunc_ehdr = tmp_path / "trunc_ehdr.bsc"
        hdr = bytearray(_HEADER_SIZE)
        hdr[: len(_BSC_MAGIC)] = _BSC_MAGIC
        hdr[0x11] = 1
        trunc_ehdr.write_bytes(bytes(hdr) + b"\x00" * 0x10)
        with BinaryReader.open_file(trunc_ehdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_ehdr)

        # Entry data size extends past EOF
        oob = tmp_path / "oob.bsc"
        bsg = bytearray(_make_bsg(b"tiny"))
        struct.pack_into("<I", bsg, _ENTRY_DATA_SIZE_OFFSET, 4096)
        oob.write_bytes(_build_bsc([bytes(bsg)]))
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

    def test_create_roundtrip_bsg_entries(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        e0 = _make_bsg(b"layer-base-" + bytes(range(16)))
        e1 = _make_bsg(b"layer-diff-" + b"\xAA\xBB\xCC" * 8)

        (src_dir / "000.bsg").write_bytes(e0)
        (src_dir / "001.bsg").write_bytes(e1)

        out_bsc = tmp_path / "created.bsc"
        fmt = get_native_format("BSC")
        assert fmt is not None
        with out_bsc.open("wb") as fh:
            fmt.create(fh, ["000.bsg", "001.bsg"], base_dir=src_dir)

        with garex.open_archive(out_bsc, backend="native") as arc:
            assert arc.info.format == "BSC"
            assert arc.info.count == 2
            assert arc.read("created#000.bsg") == e0
            assert arc.read("created#001.bsg") == e1

    def test_create_wraps_raw_payload_and_validates_count(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "raw_src"
        src_dir.mkdir()
        raw_payload = b"raw-image-bytes"
        (src_dir / "layer.bin").write_bytes(raw_payload)

        out_bsc = tmp_path / "wrapped.bsc"
        fmt = get_native_format("BSC")
        assert fmt is not None
        with out_bsc.open("wb") as fh:
            fmt.create(fh, ["layer.bin"], base_dir=src_dir)

        with garex.open_archive(out_bsc, backend="native") as arc:
            assert arc.info.count == 1
            extracted = arc.read("wrapped#000.bsg")
            assert len(extracted) == _ENTRY_HEADER_SIZE + len(raw_payload)
            assert struct.unpack_from("<I", extracted, _ENTRY_DATA_SIZE_OFFSET)[0] == len(raw_payload)
            assert extracted[_ENTRY_HEADER_SIZE:] == raw_payload

        # Empty file list
        empty_bsc = tmp_path / "empty.bsc"
        with empty_bsc.open("wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, [], base_dir=src_dir)

        # More than 255 entries
        with empty_bsc.open("wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, ["layer.bin"] * 256, base_dir=src_dir)

    @pytest.mark.bridge
    def test_bridge_differential_parity(self, tmp_path: Path) -> None:
        e0 = _make_bsg(b"bridge-parity-zero")
        e1 = _make_bsg(b"bridge-parity-one-" + b"X" * 24)
        arc_path = tmp_path / "parity.bsc"
        arc_path.write_bytes(_build_bsc([e0, e1]))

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
