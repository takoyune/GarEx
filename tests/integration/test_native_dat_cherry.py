"""Integration and hardening tests for pure-Python Cherry Soft DAT/CHERRY (MYK0) decoder and creator."""

from __future__ import annotations

import dataclasses
import os
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

MYK0_MAGIC = b"MYK0"
CHE0_MAGIC = b"CHE0"
HEADER_SIG_4 = 0x1A30
HEADER_SIZE = 0x10
ENTRY_SIZE = 0x10
ENTRY_NAME_SIZE = 0x0C


def _build_myk(
    entries: list[tuple[str, bytes]],
    *,
    magic: bytes = MYK0_MAGIC,
    encoding: str = "cp932",
) -> bytes:
    """Build a valid synthetic DAT/CHERRY archive."""
    count = len(entries)
    payloads = bytearray()
    index = bytearray()
    for name, data in entries:
        raw_name = name.encode(encoding)
        if len(raw_name) > ENTRY_NAME_SIZE:
            raise ValueError(f"Name too long for MYK0: {name!r}")
        padded = raw_name.ljust(ENTRY_NAME_SIZE, b"\x00")
        index += struct.pack("<12sI", padded, len(data))
        payloads += data

    index_offset = HEADER_SIZE + len(payloads)
    header = struct.pack("<4sHHHIH", magic, HEADER_SIG_4, 0, count, index_offset, 0)
    assert len(header) == HEADER_SIZE
    return header + bytes(payloads) + bytes(index)


def _build_raw_myk(
    count: int,
    index_offset: int,
    payload: bytes,
    records: list[tuple[bytes, int]],
    *,
    magic: bytes = MYK0_MAGIC,
    sig4: int = HEADER_SIG_4,
) -> bytes:
    """Build a DAT/CHERRY archive with arbitrary (possibly corrupt) fields."""
    header = struct.pack("<4sHHHIH", magic, sig4, 0, count, index_offset, 0)
    index = bytearray()
    for raw_name, size in records:
        index += struct.pack("<12sI", raw_name[:ENTRY_NAME_SIZE].ljust(ENTRY_NAME_SIZE, b"\x00"), size)
    return header + payload + bytes(index)


class TestNativeDatCherry:
    """Test suite for Cherry Soft DAT/CHERRY native format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("DAT/CHERRY")
        assert fmt is not None
        assert fmt.tag == "DAT/CHERRY"
        assert fmt.extensions == ("dat",)
        assert fmt.can_write is True
        assert get_native_format("MYK0") is fmt
        assert get_native_format("CHERRY/MYK") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/CHERRY")
        assert fmt is not None
        backend = NativeBackend()

        # Wrong magic
        wrong_magic = tmp_path / "wrong.dat"
        wrong_magic.write_bytes(_build_myk([("a.bin", b"1234")], magic=b"NOPE"))
        with BinaryReader.open_file(wrong_magic) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(wrong_magic) is None

        # Wrong uint16 signature at offset 4 (expected 0x1A30)
        wrong_sig4 = tmp_path / "wrong_sig4.dat"
        wrong_sig4.write_bytes(_build_raw_myk(1, 0x14, b"1234", [(b"a.bin", 4)], sig4=0x0000))
        with BinaryReader.open_file(wrong_sig4) as reader:
            assert not fmt.probe(reader)

        # Random bytes
        rand_file = tmp_path / "random.dat"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)

        # Truncated header (< 16 bytes)
        tiny_file = tmp_path / "tiny.dat"
        tiny_file.write_bytes(b"MYK00\x1a\x00\x00")
        with BinaryReader.open_file(tiny_file) as reader:
            assert not fmt.probe(reader)

        # Zero count
        zero_count = tmp_path / "zero.dat"
        zero_count.write_bytes(_build_raw_myk(0, 0x10, b"", []))
        with BinaryReader.open_file(zero_count) as reader:
            assert not fmt.probe(reader)

        # index_offset < HEADER_SIZE
        bad_idx_low = tmp_path / "idx_low.dat"
        bad_idx_low.write_bytes(_build_raw_myk(1, 0x08, b"1234", [(b"a.bin", 4)]))
        with BinaryReader.open_file(bad_idx_low) as reader:
            assert not fmt.probe(reader)

        # index_offset >= file_size
        bad_idx_high = tmp_path / "idx_high.dat"
        bad_idx_high.write_bytes(_build_raw_myk(1, 0x9999, b"1234", [(b"a.bin", 4)]))
        with BinaryReader.open_file(bad_idx_high) as reader:
            assert not fmt.probe(reader)

        # Index table truncated past EOF
        trunc_idx = tmp_path / "trunc_idx.dat"
        trunc_idx.write_bytes(_build_raw_myk(4, 0x14, b"1234", [(b"a.bin", 4)]))
        with BinaryReader.open_file(trunc_idx) as reader:
            assert not fmt.probe(reader)

        # First entry out of bounds (exceeds index_offset / EOF)
        bad_entry = tmp_path / "bad_entry.dat"
        bad_entry.write_bytes(_build_raw_myk(1, 0x14, b"1234", [(b"a.bin", 999)]))
        with BinaryReader.open_file(bad_entry) as reader:
            assert not fmt.probe(reader)

        # Empty first entry name
        empty_name = tmp_path / "empty_name.dat"
        empty_name.write_bytes(_build_raw_myk(1, 0x14, b"1234", [(b"", 4)]))
        with BinaryReader.open_file(empty_name) as reader:
            assert not fmt.probe(reader)

    def test_synthetic_open_list_read(self, tmp_path: Path) -> None:
        png_data = b"\x89PNG\r\n\x1a\n" + b"img-payload"
        ogg_data = b"OggS" + b"\x00\x01\x02\x03" * 5
        empty_data = b""
        jp_name = "背景.bmp"  # 4 bytes CP932 + 4 bytes ".bmp" = 8 bytes <= 12
        jp_data = b"BM" + b"\x00" * 16

        arc_path = tmp_path / "sample.dat"
        arc_path.write_bytes(
            _build_myk(
                [
                    ("title.png", png_data),
                    ("bgm.ogg", ogg_data),
                    ("empty.txt", empty_data),
                    (jp_name, jp_data),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/CHERRY"
            assert len(arc) == 4
            entries = arc.entries()

            assert [e.name for e in entries] == ["title.png", "bgm.ogg", "empty.txt", jp_name]
            assert entries[0].type == "image"
            assert entries[1].type == "audio"
            assert entries[2].type == "script"
            assert entries[3].type == "image"

            assert arc.read("title.png") == png_data
            assert arc.read("bgm.ogg") == ogg_data
            assert arc.read("empty.txt") == empty_data
            assert arc.read(jp_name) == jp_data

    def test_che0_variant_read(self, tmp_path: Path) -> None:
        payload = b"CHE0 variant payload"
        arc_path = tmp_path / "che0.dat"
        arc_path.write_bytes(_build_myk([("voice.wav", payload)], magic=CHE0_MAGIC))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/CHERRY"
            assert len(arc) == 1
            assert arc.entries()[0].type == "audio"
            assert arc.read("voice.wav") == payload

    def test_create_and_read_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        a_data = b"Alpha MYK0 payload 12345"
        b_data = b"Beta binary \x00\x01\x02\x03\xfe\xff"
        c_data = b""
        (src_dir / "alpha.txt").write_bytes(a_data)
        (src_dir / "beta.bin").write_bytes(b_data)
        (src_dir / "empty.dat").write_bytes(c_data)

        arc_path = tmp_path / "created.dat"
        with garex.create_archive(
            arc_path,
            ["alpha.txt", "beta.bin", "empty.dat"],
            base_dir=src_dir,
            format="MYK0",
            backend="native",
        ) as created:
            assert created.format == "DAT/CHERRY"
            assert len(created) == 3

        raw = arc_path.read_bytes()
        assert raw[:4] == MYK0_MAGIC
        assert struct.unpack_from("<H", raw, 4)[0] == HEADER_SIG_4

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/CHERRY"
            assert [e.name for e in arc.entries()] == ["alpha.txt", "beta.bin", "empty.dat"]
            assert arc.read("alpha.txt") == a_data
            assert arc.read("beta.bin") == b_data
            assert arc.read("empty.dat") == c_data

    def test_corrupt_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/CHERRY")
        assert fmt is not None

        # Wrong magic directly to list_entries
        bad_magic = tmp_path / "bad_magic.dat"
        bad_magic.write_bytes(_build_myk([("a.bin", b"abcd")], magic=b"XXXX"))
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Wrong uint16 at offset 4
        bad_sig4 = tmp_path / "bad_sig4.dat"
        bad_sig4.write_bytes(_build_raw_myk(1, 0x14, b"abcd", [(b"a.bin", 4)], sig4=0x1234))
        with BinaryReader.open_file(bad_sig4) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_sig4)

        # Truncated header
        short_hdr = tmp_path / "short.dat"
        short_hdr.write_bytes(b"MYK00\x1a")
        with BinaryReader.open_file(short_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short_hdr)

        # Zero count
        zero_cnt = tmp_path / "zero.dat"
        zero_cnt.write_bytes(_build_raw_myk(0, 0x10, b"", []))
        with BinaryReader.open_file(zero_cnt) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, zero_cnt)

        # Payload overlaps index table
        overlap = tmp_path / "overlap.dat"
        overlap.write_bytes(_build_raw_myk(1, 0x14, b"1234", [(b"a.bin", 8)]))
        with BinaryReader.open_file(overlap) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, overlap)

        # Cumulative size exceeds file size
        oob = tmp_path / "oob.dat"
        oob.write_bytes(_build_raw_myk(1, 0x14, b"1234", [(b"a.bin", 100)]))
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # Index extends past EOF
        trunc_idx = tmp_path / "trunc_idx.dat"
        trunc_idx.write_bytes(_build_raw_myk(2, 0x14, b"1234", [(b"a.bin", 4)]))
        with BinaryReader.open_file(trunc_idx) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_idx)

        # Empty entry name
        empty_name = tmp_path / "empty_name.dat"
        empty_name.write_bytes(_build_raw_myk(1, 0x14, b"1234", [(b"\x00\x00", 4)]))
        with BinaryReader.open_file(empty_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name)

        # read_entry out-of-bounds
        valid_path = tmp_path / "valid.dat"
        valid_path.write_bytes(_build_myk([("ok.bin", b"1234")]))
        with BinaryReader.open_file(valid_path) as reader:
            _, entries = fmt.list_entries(reader, valid_path)
            bad = dataclasses.replace(entries[0], size=9999)
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, bad)

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/CHERRY")
        assert fmt is not None

        out = tmp_path / "invalid.dat"
        with open(out, "wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, [], base_dir=tmp_path)

        long_name = "this_filename_is_way_too_long.txt"
        (tmp_path / long_name).write_bytes(b"data")
        with open(out, "wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, [long_name], base_dir=tmp_path)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        p0 = b"bridge parity payload A"
        p1 = b"bridge parity payload B" * 4
        arc_path = tmp_path / "parity.dat"
        arc_path.write_bytes(_build_myk([("first.txt", p0), ("second.bin", p1)]))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "DAT/CHERRY"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert be.size == ne.size
                assert bridge_arc.read(be.name) == native_data[ne.name]
