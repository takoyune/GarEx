"""Integration and unit tests for pure-Python Software House Parsley PAC/PARSLEY (.pac) decoder & creator."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.pac_parsley import PacParsleyFormat
from garex.errors import CorruptArchiveError


def _build_pac_parsley(entries: list[tuple[str, bytes]]) -> bytes:
    """Helper to construct a synthetic PAC/PARSLEY archive."""
    header_size = 0x08
    entry_size = 0x28
    name_size = 0x20
    count = len(entries)
    data_start = header_size + count * entry_size

    buf = bytearray(data_start)
    struct.pack_into("<4si", buf, 0, b"PAC0", count)

    cur = header_size
    for name, data in entries:
        raw_name = name.encode("cp932")
        assert 1 <= len(raw_name) <= name_size
        offset = len(buf)
        size = len(data)
        buf.extend(data)

        buf[cur : cur + len(raw_name)] = raw_name
        struct.pack_into("<II", buf, cur + name_size, offset, size)
        cur += entry_size

    return bytes(buf)


class TestNativePacParsley:
    """Test suite for Software House Parsley PAC/PARSLEY native format."""

    def test_probe_invalid_and_random_signatures(self, tmp_path: Path) -> None:
        fmt = PacParsleyFormat()

        bad = tmp_path / "bad.pac"
        bad.write_bytes(b"NOPE" + b"\x00" * 64)
        with BinaryReader.open_file(bad) as reader:
            assert fmt.probe(reader) is False

        short = tmp_path / "short.pac"
        short.write_bytes(b"PAC0")
        with BinaryReader.open_file(short) as reader:
            assert fmt.probe(reader) is False

        zero_count = tmp_path / "zero.pac"
        zero_count.write_bytes(struct.pack("<4si", b"PAC0", 0))
        with BinaryReader.open_file(zero_count) as reader:
            assert fmt.probe(reader) is False

        neg_count = tmp_path / "neg.pac"
        neg_count.write_bytes(struct.pack("<4si", b"PAC0", -5))
        with BinaryReader.open_file(neg_count) as reader:
            assert fmt.probe(reader) is False

        oversized_count = tmp_path / "huge.pac"
        oversized_count.write_bytes(struct.pack("<4si", b"PAC0", 9999))
        with BinaryReader.open_file(oversized_count) as reader:
            assert fmt.probe(reader) is False

        # Valid header, empty first entry name
        empty_name = bytearray(0x08 + 0x28)
        struct.pack_into("<4si", empty_name, 0, b"PAC0", 1)
        struct.pack_into("<II", empty_name, 0x08 + 0x20, 0x30, 0)
        empty_name_path = tmp_path / "empty_name.pac"
        empty_name_path.write_bytes(bytes(empty_name))
        with BinaryReader.open_file(empty_name_path) as reader:
            assert fmt.probe(reader) is False

        # Valid header, first entry out of bounds
        oob_entry = bytearray(0x08 + 0x28)
        struct.pack_into("<4si", oob_entry, 0, b"PAC0", 1)
        oob_entry[0x08 : 0x08 + 5] = b"a.bmp"
        struct.pack_into("<II", oob_entry, 0x08 + 0x20, 0x30, 50)
        oob_entry_path = tmp_path / "oob_entry.pac"
        oob_entry_path.write_bytes(bytes(oob_entry))
        with BinaryReader.open_file(oob_entry_path) as reader:
            assert fmt.probe(reader) is False

    def test_synthetic_open_list_read(self, tmp_path: Path) -> None:
        bmp_data = b"BM" + bytes(range(64))
        txt_data = b"Software House Parsley test\r\n"
        name_jp = "画像01.png"
        png_data = b"\x89PNG\r\n\x1a\n" + b"\x00\x01\x02\x03"

        arc_path = tmp_path / "sample.pac"
        arc_path.write_bytes(
            _build_pac_parsley(
                [
                    ("cg01.bmp", bmp_data),
                    ("note.txt", txt_data),
                    (name_jp, png_data),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "PAC/PARSLEY"
            assert len(arc) == 3
            entries = arc.entries()
            assert [e.name for e in entries] == ["cg01.bmp", "note.txt", name_jp]
            assert entries[0].type == "image"
            assert entries[1].type == "script"
            assert entries[2].type == "image"
            assert arc.read("cg01.bmp") == bmp_data
            assert arc.read("note.txt") == txt_data
            assert arc.read(name_jp) == png_data

    def test_create_and_read_roundtrip_with_alias(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        a_data = b"Alpha payload 12345"
        b_data = b"Beta binary \x00\x01\x02\x03\xfe\xff"
        (src_dir / "alpha.bmp").write_bytes(a_data)
        (src_dir / "beta.bin").write_bytes(b_data)

        arc_path = tmp_path / "created.pac"
        with garex.create_archive(
            arc_path,
            ["alpha.bmp", "beta.bin"],
            base_dir=src_dir,
            format="PARSLEY/PAC",
            backend="native",
        ) as created:
            assert created.format == "PAC/PARSLEY"
            assert len(created) == 2

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "PAC/PARSLEY"
            assert arc.read("alpha.bmp") == a_data
            assert arc.read("beta.bin") == b_data

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = PacParsleyFormat()

        # Truncated header
        trunc_hdr = tmp_path / "trunc_hdr.pac"
        trunc_hdr.write_bytes(b"PAC0\x01")
        with BinaryReader.open_file(trunc_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_hdr)

        # Directory count exceeds file length
        trunc_dir = tmp_path / "trunc_dir.pac"
        trunc_dir.write_bytes(struct.pack("<4si", b"PAC0", 5))
        with BinaryReader.open_file(trunc_dir) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_dir)

        # Negative count
        neg_count = tmp_path / "neg.pac"
        neg_count.write_bytes(struct.pack("<4si", b"PAC0", -1))
        with BinaryReader.open_file(neg_count) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, neg_count)

        # Empty entry name
        empty_name = bytearray(0x08 + 0x28)
        struct.pack_into("<4si", empty_name, 0, b"PAC0", 1)
        struct.pack_into("<II", empty_name, 0x08 + 0x20, 0x30, 0)
        empty_name_path = tmp_path / "empty_name.pac"
        empty_name_path.write_bytes(bytes(empty_name))
        with BinaryReader.open_file(empty_name_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name_path)

        # Entry payload extends beyond file length
        bad_payload = bytearray(0x08 + 0x28)
        struct.pack_into("<4si", bad_payload, 0, b"PAC0", 1)
        bad_payload[0x08 : 0x08 + 5] = b"a.bmp"
        struct.pack_into("<II", bad_payload, 0x08 + 0x20, 0x30, 100)
        bad_payload_path = tmp_path / "bad_payload.pac"
        bad_payload_path.write_bytes(bytes(bad_payload))
        with BinaryReader.open_file(bad_payload_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_payload_path)

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = PacParsleyFormat()
        out = tmp_path / "out.pac"

        with out.open("wb") as f:
            with pytest.raises(ValueError):
                fmt.create(f, [], base_dir=tmp_path)

        long_name = "a" * 33 + ".bmp"
        (tmp_path / long_name).write_bytes(b"data")
        with out.open("wb") as f:
            with pytest.raises(ValueError):
                fmt.create(f, [long_name], base_dir=tmp_path)

    @pytest.mark.bridge
    def test_bridge_parity(self, tmp_path: Path) -> None:
        payload = b"Bridge parity check data\x00\xaa\x55"
        arc_path = tmp_path / "parity.pac"
        arc_path.write_bytes(_build_pac_parsley([("test.bin", payload)]))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert len(native_arc) == len(bridge_arc) == 1
                assert (
                    hashlib.sha256(native_arc.read("test.bin")).hexdigest()
                    == hashlib.sha256(bridge_arc.read("test.bin")).hexdigest()
                )
