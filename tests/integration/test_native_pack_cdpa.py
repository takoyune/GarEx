"""Integration and unit tests for pure-Python PACK/CDPA archive decoder & creator."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.pack_cdpa import PackCdpaFormat
from garex.errors import CorruptArchiveError


def _build_pack_cdpa(entries: list[tuple[str, bytes]], encoding: str = "cp932") -> bytes:
    """Helper to construct a synthetic PACK/CDPA archive."""
    header_size = 8
    entry_size = 0x28
    count = len(entries)
    data_start = header_size + count * entry_size

    buf = bytearray(data_start)
    struct.pack_into("<4si", buf, 0, b"PACK", count)

    cur = header_size
    for name, data in entries:
        raw_name = name.encode(encoding)
        assert len(raw_name) <= 0x20
        offset = len(buf)
        size = len(data)
        buf.extend(data)

        buf[cur : cur + len(raw_name)] = raw_name
        struct.pack_into("<II", buf, cur + 0x20, size, offset)
        cur += entry_size

    return bytes(buf)


class TestNativePackCdpa:
    """Test suite for CDPA PACK archive native format."""

    def test_registered_with_alias(self) -> None:
        fmt_primary = get_native_format("PACK/CDPA")
        fmt_alias = get_native_format("CDPA/PACK")
        assert isinstance(fmt_primary, PackCdpaFormat)
        assert fmt_alias is fmt_primary
        assert fmt_primary.can_write is True

    def test_probe_valid_and_invalid(self, tmp_path: Path) -> None:
        fmt = PackCdpaFormat()

        valid = tmp_path / "valid"
        valid.write_bytes(_build_pack_cdpa([("a.bin", b"hello")]))
        with BinaryReader.open_file(valid) as reader:
            assert fmt.probe(reader) is True

        # Wrong magic
        bad_magic = tmp_path / "bad_magic"
        bad_magic.write_bytes(b"NOPE" + b"\x00" * 64)
        with BinaryReader.open_file(bad_magic) as reader:
            assert fmt.probe(reader) is False

        # Truncated header
        short = tmp_path / "short"
        short.write_bytes(b"PACK\x01")
        with BinaryReader.open_file(short) as reader:
            assert fmt.probe(reader) is False

        # Zero count
        zero_count = tmp_path / "zero"
        zero_count.write_bytes(struct.pack("<4si", b"PACK", 0))
        with BinaryReader.open_file(zero_count) as reader:
            assert fmt.probe(reader) is False

        # Negative count
        neg_count = tmp_path / "neg"
        neg_count.write_bytes(struct.pack("<4si", b"PACK", -5))
        with BinaryReader.open_file(neg_count) as reader:
            assert fmt.probe(reader) is False

        # Count exceeds file size
        huge_count = tmp_path / "huge"
        huge_count.write_bytes(struct.pack("<4si", b"PACK", 100))
        with BinaryReader.open_file(huge_count) as reader:
            assert fmt.probe(reader) is False

        # Git packfile false-positive guard (PACK + version 2 big-endian = 0x02000000 LE)
        git_pack = tmp_path / "git.pack"
        git_pack.write_bytes(b"PACK\x00\x00\x00\x02" + b"\x00" * 128)
        with BinaryReader.open_file(git_pack) as reader:
            assert fmt.probe(reader) is False

        # Valid header/count/size but empty first entry name
        empty_name = bytearray(8 + 0x28 + 4)
        struct.pack_into("<4si", empty_name, 0, b"PACK", 1)
        struct.pack_into("<II", empty_name, 8 + 0x20, 4, 8 + 0x28)
        empty_name_path = tmp_path / "empty_name"
        empty_name_path.write_bytes(bytes(empty_name))
        with BinaryReader.open_file(empty_name_path) as reader:
            assert fmt.probe(reader) is False

        # Valid header/count/name but offset overlaps index table
        bad_offset = bytearray(8 + 0x28 + 4)
        struct.pack_into("<4si", bad_offset, 0, b"PACK", 1)
        bad_offset[8:13] = b"a.bin"
        struct.pack_into("<II", bad_offset, 8 + 0x20, 4, 16)
        bad_offset_path = tmp_path / "bad_offset"
        bad_offset_path.write_bytes(bytes(bad_offset))
        with BinaryReader.open_file(bad_offset_path) as reader:
            assert fmt.probe(reader) is False

    def test_synthetic_open_list_read(self, tmp_path: Path) -> None:
        txt_data = b"CDPA PACK script payload\r\n"
        png_data = b"\x89PNG\r\n\x1a\n" + bytes(range(64))
        jp_name = "音声.wav"
        wav_data = b"RIFF" + b"\x00" * 32

        arc_path = tmp_path / "sample_pack"
        arc_path.write_bytes(
            _build_pack_cdpa(
                [
                    ("script.txt", txt_data),
                    ("title.png", png_data),
                    (jp_name, wav_data),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "PACK/CDPA"
            assert len(arc) == 3
            entries = arc.entries()
            assert [e.name for e in entries] == ["script.txt", "title.png", jp_name]
            assert [e.type for e in entries] == ["script", "image", "audio"]
            assert arc.read("script.txt") == txt_data
            assert arc.read("title.png") == png_data
            assert arc.read(jp_name) == wav_data

    def test_create_and_read_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        a_data = b"Alpha payload 12345"
        b_data = b"Beta binary \x00\x01\x02\x03\xfe\xff"
        (src_dir / "alpha.txt").write_bytes(a_data)
        (src_dir / "beta.bin").write_bytes(b_data)

        arc_path = tmp_path / "created_pack"
        with garex.create_archive(
            arc_path,
            ["alpha.txt", "beta.bin"],
            base_dir=src_dir,
            format="CDPA/PACK",
            backend="native",
        ) as created:
            assert created.format == "PACK/CDPA"
            assert len(created) == 2

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "PACK/CDPA"
            assert arc.read("alpha.txt") == a_data
            assert arc.read("beta.bin") == b_data

    def test_create_rejects_invalid_inputs(self, tmp_path: Path) -> None:
        fmt = PackCdpaFormat()
        out_path = tmp_path / "out_pack"

        with pytest.raises(ValueError):
            with out_path.open("wb") as f:
                fmt.create(f, [], base_dir=tmp_path)

        long_name = "a" * 0x21 + ".txt"
        (tmp_path / long_name).write_bytes(b"data")
        with pytest.raises(ValueError):
            with out_path.open("wb") as f:
                fmt.create(f, [long_name], base_dir=tmp_path)

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = PackCdpaFormat()

        # Truncated header
        trunc_hdr = tmp_path / "trunc_hdr"
        trunc_hdr.write_bytes(b"PACK")
        with BinaryReader.open_file(trunc_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_hdr)

        # Invalid magic
        bad_magic = tmp_path / "bad_magic"
        bad_magic.write_bytes(struct.pack("<4si", b"NOPE", 1) + b"\x00" * 0x28)
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Negative count
        neg_count = tmp_path / "neg_count"
        neg_count.write_bytes(struct.pack("<4si", b"PACK", -1))
        with BinaryReader.open_file(neg_count) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, neg_count)

        # Index table truncated
        trunc_dir = tmp_path / "trunc_dir"
        trunc_dir.write_bytes(struct.pack("<4si", b"PACK", 5))
        with BinaryReader.open_file(trunc_dir) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_dir)

        # Whitespace-only entry name
        ws_name = bytearray(8 + 0x28 + 4)
        struct.pack_into("<4si", ws_name, 0, b"PACK", 1)
        ws_name[8:11] = b"   "
        struct.pack_into("<II", ws_name, 8 + 0x20, 4, 8 + 0x28)
        ws_path = tmp_path / "ws_name"
        ws_path.write_bytes(bytes(ws_name))
        with BinaryReader.open_file(ws_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, ws_path)

        # Entry offset overlaps index table
        overlap = bytearray(8 + 0x28 + 4)
        struct.pack_into("<4si", overlap, 0, b"PACK", 1)
        overlap[8:13] = b"a.txt"
        struct.pack_into("<II", overlap, 8 + 0x20, 4, 8)
        overlap_path = tmp_path / "overlap"
        overlap_path.write_bytes(bytes(overlap))
        with BinaryReader.open_file(overlap_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, overlap_path)

        # Entry payload extends beyond file length
        oob = bytearray(8 + 0x28 + 4)
        struct.pack_into("<4si", oob, 0, b"PACK", 1)
        oob[8:13] = b"a.txt"
        struct.pack_into("<II", oob, 8 + 0x20, 100, 8 + 0x28)
        oob_path = tmp_path / "oob"
        oob_path.write_bytes(bytes(oob))
        with BinaryReader.open_file(oob_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_path)

    @pytest.mark.bridge
    def test_bridge_parity(self, tmp_path: Path) -> None:
        payload = b"Bridge parity check data\x00\xaa\x55"
        arc_path = tmp_path / "parity_pack"
        arc_path.write_bytes(_build_pack_cdpa([("test.bin", payload)]))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert len(native_arc) == len(bridge_arc) == 1
                assert (
                    hashlib.sha256(native_arc.read("test.bin")).hexdigest()
                    == hashlib.sha256(bridge_arc.read("test.bin")).hexdigest()
                )
