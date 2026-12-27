"""Integration and differential tests for pure-Python MicroVision GSD archive codec."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

_GSD_MAGIC = b"GSD\x00"
_HEADER_SIZE = 0x34
_INDEX_ENTRY_SIZE = 0x20


def _build_gsd(
    payloads: list[bytes],
    *,
    base_offset: int | None = None,
) -> bytes:
    """Build a synthetic MicroVision GSD archive matching GARbro ArcGSD.cs layout."""
    count = len(payloads)
    index_end = _HEADER_SIZE + count * _INDEX_ENTRY_SIZE
    actual_base = index_end if base_offset is None else base_offset

    header = bytearray(_HEADER_SIZE)
    header[0:4] = _GSD_MAGIC
    struct.pack_into("<I", header, 0x08, actual_base)
    struct.pack_into("<i", header, 0x1C, count)

    index_buf = bytearray()
    data_buf = bytearray()
    rel_offset = 0
    for payload in payloads:
        rec = bytearray(_INDEX_ENTRY_SIZE)
        struct.pack_into("<II", rec, 0x00, rel_offset, len(payload))
        index_buf.extend(rec)
        data_buf.extend(payload)
        rel_offset += len(payload)

    padding = b"\x00" * max(0, actual_base - index_end)
    return bytes(header) + bytes(index_buf) + padding + bytes(data_buf)


class TestNativeGsd:
    """Test suite for MicroVision GSD native format decoder and creator."""

    def test_format_registration_and_alias(self) -> None:
        fmt_primary = get_native_format("GSD")
        fmt_alias = get_native_format("MICROVISION/GSD")
        assert fmt_primary is not None
        assert fmt_alias is fmt_primary
        assert fmt_primary.tag == "GSD"
        assert "gsd" in fmt_primary.extensions
        assert fmt_primary.can_write is True

    def test_probe_invalid_random_and_truncated(self, tmp_path: Path) -> None:
        fmt = get_native_format("GSD")
        assert fmt is not None

        # Wrong magic
        bad_magic = tmp_path / "bad_magic.gsd"
        raw = bytearray(_build_gsd([b"RIFFWAVE"]))
        raw[0:4] = b"NOPE"
        bad_magic.write_bytes(bytes(raw))
        with BinaryReader.open_file(bad_magic) as reader:
            assert fmt.probe(reader) is False

        # Random/garbage bytes
        garbage = tmp_path / "garbage.gsd"
        garbage.write_bytes(bytes((i * 37) % 256 for i in range(128)))
        with BinaryReader.open_file(garbage) as reader:
            assert fmt.probe(reader) is False

        # Truncated header
        truncated = tmp_path / "truncated.gsd"
        truncated.write_bytes(_GSD_MAGIC + b"\x00" * 16)
        with BinaryReader.open_file(truncated) as reader:
            assert fmt.probe(reader) is False

        # Valid magic, zero count
        zero_count = tmp_path / "zero_count.gsd"
        hdr = bytearray(_HEADER_SIZE)
        hdr[0:4] = _GSD_MAGIC
        struct.pack_into("<I", hdr, 0x08, _HEADER_SIZE)
        struct.pack_into("<i", hdr, 0x1C, 0)
        zero_count.write_bytes(bytes(hdr))
        with BinaryReader.open_file(zero_count) as reader:
            assert fmt.probe(reader) is False

        # Valid magic, index extends past EOF
        bad_index = tmp_path / "bad_index.gsd"
        hdr = bytearray(_HEADER_SIZE)
        hdr[0:4] = _GSD_MAGIC
        struct.pack_into("<I", hdr, 0x08, _HEADER_SIZE)
        struct.pack_into("<i", hdr, 0x1C, 10)
        bad_index.write_bytes(bytes(hdr))
        with BinaryReader.open_file(bad_index) as reader:
            assert fmt.probe(reader) is False

        # Valid magic, base_offset past EOF
        bad_base = tmp_path / "bad_base.gsd"
        hdr = bytearray(_HEADER_SIZE + _INDEX_ENTRY_SIZE)
        hdr[0:4] = _GSD_MAGIC
        struct.pack_into("<I", hdr, 0x08, 9999)
        struct.pack_into("<i", hdr, 0x1C, 1)
        bad_base.write_bytes(bytes(hdr))
        with BinaryReader.open_file(bad_base) as reader:
            assert fmt.probe(reader) is False

    def test_corrupt_header_and_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("GSD")
        assert fmt is not None

        # Truncated file
        trunc = tmp_path / "trunc.gsd"
        trunc.write_bytes(_GSD_MAGIC + b"\x00" * 4)
        with BinaryReader.open_file(trunc) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc)

        # Invalid count = -1
        neg_count = tmp_path / "neg.gsd"
        hdr = bytearray(_HEADER_SIZE)
        hdr[0:4] = _GSD_MAGIC
        struct.pack_into("<i", hdr, 0x1C, -1)
        neg_count.write_bytes(bytes(hdr))
        with BinaryReader.open_file(neg_count) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, neg_count)

        # Huge count beyond limit
        huge_count = tmp_path / "huge.gsd"
        hdr = bytearray(_HEADER_SIZE)
        hdr[0:4] = _GSD_MAGIC
        struct.pack_into("<i", hdr, 0x1C, 0x100000)
        huge_count.write_bytes(bytes(hdr))
        with BinaryReader.open_file(huge_count) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, huge_count)

        # Index table extends beyond EOF
        oob_index = tmp_path / "oob_index.gsd"
        hdr = bytearray(_HEADER_SIZE + 8)
        hdr[0:4] = _GSD_MAGIC
        struct.pack_into("<I", hdr, 0x08, _HEADER_SIZE)
        struct.pack_into("<i", hdr, 0x1C, 2)
        oob_index.write_bytes(bytes(hdr))
        with BinaryReader.open_file(oob_index) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_index)

        # Entry offset + size extends beyond EOF
        oob_entry = tmp_path / "oob_entry.gsd"
        data = bytearray(_build_gsd([b"short"]))
        struct.pack_into("<I", data, _HEADER_SIZE + 4, 1024)
        oob_entry.write_bytes(bytes(data))
        with BinaryReader.open_file(oob_entry) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_entry)

        # Base offset extends beyond EOF
        oob_base = tmp_path / "oob_base.gsd"
        data = bytearray(_build_gsd([b"abc"]))
        struct.pack_into("<I", data, 0x08, len(data) + 16)
        oob_base.write_bytes(bytes(data))
        with BinaryReader.open_file(oob_base) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_base)

    def test_synthetic_open_list_read_and_extract(self, tmp_path: Path) -> None:
        payloads = [
            b"RIFF\x24\x00\x00\x00WAVEfmt " + bytes(range(24)),
            b"RIFF\x10\x00\x00\x00WAVEdata\x01\x02\x03\x04",
            b"",
        ]
        arc_path = tmp_path / "sample.gsd"
        arc_path.write_bytes(_build_gsd(payloads))

        arc = garex.open_archive(arc_path, backend="native")
        assert arc.info.format == "GSD"
        assert arc.info.backend == "native"
        assert arc.info.count == len(payloads)

        entries = arc.entries()
        assert [e.name for e in entries] == ["00000.wav", "00001.wav", "00002.wav"]
        assert all(e.type == "audio" for e in entries)
        assert [e.size for e in entries] == [len(p) for p in payloads]

        out_dir = tmp_path / "extracted"
        arc.extract_all(out_dir)

        for idx, expected in enumerate(payloads):
            assert (out_dir / f"{idx:05d}.wav").read_bytes() == expected

    def test_create_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        inputs = [
            ("voice0.wav", b"RIFF_VOICE_0_" + b"\x11\x22\x33\x44" * 4),
            ("voice1.wav", b"RIFF_VOICE_1_" + bytes(range(32))),
            ("empty.wav", b""),
        ]
        file_names: list[str] = []
        for name, content in inputs:
            (src_dir / name).write_bytes(content)
            file_names.append(name)

        out_gsd = tmp_path / "created.gsd"
        fmt = get_native_format("GSD")
        assert fmt is not None
        with out_gsd.open("wb") as fh:
            fmt.create(fh, file_names, base_dir=src_dir)

        arc = garex.open_archive(out_gsd, backend="native")
        assert arc.info.format == "GSD"
        assert arc.info.count == len(inputs)

        extracted_dir = tmp_path / "roundtrip_out"
        arc.extract_all(extracted_dir)
        for idx, (_, expected) in enumerate(inputs):
            assert (extracted_dir / f"{idx:05d}.wav").read_bytes() == expected

    def test_create_empty_raises(self, tmp_path: Path) -> None:
        fmt = get_native_format("GSD")
        assert fmt is not None
        out_gsd = tmp_path / "empty.gsd"
        with out_gsd.open("wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, [], base_dir=tmp_path)

    @pytest.mark.bridge
    def test_bridge_differential_parity(self, tmp_path: Path) -> None:
        payloads = [
            b"RIFF\x20\x00\x00\x00WAVEfmt " + b"A" * 16,
            b"RIFF\x20\x00\x00\x00WAVEfmt " + b"B" * 24,
        ]
        arc_path = tmp_path / "diff.gsd"
        arc_path.write_bytes(_build_gsd(payloads))

        try:
            arc_bridge = garex.open_archive(arc_path, backend="bridge")
        except Exception:
            pytest.skip("GARbro bridge backend not available in this environment.")

        arc_native = garex.open_archive(arc_path, backend="native")
        native_entries = arc_native.entries()
        bridge_entries = arc_bridge.entries()
        assert len(native_entries) == len(bridge_entries)
        assert [e.name for e in native_entries] == [e.name for e in bridge_entries]

        out_native = tmp_path / "out_native"
        out_bridge = tmp_path / "out_bridge"
        arc_native.extract_all(out_native)
        arc_bridge.extract_all(out_bridge)

        for idx in range(len(payloads)):
            name = f"{idx:05d}.wav"
            assert (out_native / name).read_bytes() == (out_bridge / name).read_bytes()
