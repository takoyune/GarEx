"""Integration and unit tests for pure-Python CFP/CAPYBARA archive decoder & creator."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.cfp_capybara import CfpCapybaraFormat
from garex.errors import CorruptArchiveError

_MAGIC = b"CAPYBARA DAT 002"
_HEADER_SIZE = 0x20
_ENTRY_SIZE = 0x0C


def _build_cfp(
    entries: list[tuple[str, bytes]],
    *,
    newline: bytes = b"\r\n",
    encoding: str = "cp932",
    payloads_before_names: bool = False,
) -> bytes:
    """Helper to construct a synthetic CFP/CAPYBARA archive."""
    count = len(entries)
    index_size = count * _ENTRY_SIZE
    names_bytes = b"".join(name.encode(encoding) + newline for name, _ in entries)

    index = bytearray(index_size)
    payloads = bytearray()

    if payloads_before_names:
        data_offset = _HEADER_SIZE + index_size
        names_offset = data_offset + sum(len(data) for _, data in entries)
    else:
        names_offset = _HEADER_SIZE + index_size
        data_offset = names_offset + len(names_bytes)

    cur_data = data_offset
    for idx, (_name, data) in enumerate(entries):
        struct.pack_into("<III", index, idx * _ENTRY_SIZE, cur_data, len(data), 0)
        payloads.extend(data)
        cur_data += len(data)

    header = struct.pack("<16sIIII", _MAGIC, 0, names_offset, len(names_bytes), 0)
    if payloads_before_names:
        return header + bytes(index) + bytes(payloads) + names_bytes
    return header + bytes(index) + names_bytes + bytes(payloads)


class TestNativeCfpCapybara:
    """Test suite for Winters CFP/CAPYBARA archive native format."""

    def test_registered_with_alias(self) -> None:
        fmt_primary = get_native_format("CFP/CAPYBARA")
        fmt_alias = get_native_format("CAPYBARA/CFP")
        assert isinstance(fmt_primary, CfpCapybaraFormat)
        assert fmt_alias is fmt_primary
        assert fmt_primary.can_write is True
        assert ".cfp" in fmt_primary.extensions

    def test_probe_valid_and_invalid(self, tmp_path: Path) -> None:
        fmt = CfpCapybaraFormat()

        valid = tmp_path / "valid.cfp"
        valid.write_bytes(_build_cfp([("a.bin", b"hello")]))
        with BinaryReader.open_file(valid) as reader:
            assert fmt.probe(reader) is True

        # Payloads placed before names table
        valid_alt = tmp_path / "valid_alt.cfp"
        valid_alt.write_bytes(
            _build_cfp([("a.bin", b"hello")], payloads_before_names=True)
        )
        with BinaryReader.open_file(valid_alt) as reader:
            assert fmt.probe(reader) is True

        # Truncated header
        short = tmp_path / "short.cfp"
        short.write_bytes(b"CAPYBARA")
        with BinaryReader.open_file(short) as reader:
            assert fmt.probe(reader) is False

        # Wrong magic with matching CAPY prefix
        bad_magic = tmp_path / "bad_magic.cfp"
        bad_magic.write_bytes(b"CAPYBARA DAT 999" + b"\x00" * 64)
        with BinaryReader.open_file(bad_magic) as reader:
            assert fmt.probe(reader) is False

        # names_offset out of bounds
        bad_names_off = tmp_path / "bad_names_off.cfp"
        bad_names_off.write_bytes(struct.pack("<16sIIII", _MAGIC, 0, 9999, 10, 0))
        with BinaryReader.open_file(bad_names_off) as reader:
            assert fmt.probe(reader) is False

        # names_length zero
        zero_names = tmp_path / "zero_names.cfp"
        zero_names.write_bytes(
            struct.pack("<16sIIII", _MAGIC, 0, _HEADER_SIZE + _ENTRY_SIZE, 0, 0)
            + b"\x00" * _ENTRY_SIZE
        )
        with BinaryReader.open_file(zero_names) as reader:
            assert fmt.probe(reader) is False

        # names_offset before end of first index entry
        tiny_index = tmp_path / "tiny_index.cfp"
        tiny_index.write_bytes(
            struct.pack("<16sIIII", _MAGIC, 0, _HEADER_SIZE + 4, 6, 0)
            + b"\x00" * 4
            + b"a.bin\n"
        )
        with BinaryReader.open_file(tiny_index) as reader:
            assert fmt.probe(reader) is False

        # Only empty lines in names table
        empty_names = tmp_path / "empty_names.cfp"
        empty_names.write_bytes(
            struct.pack("<16sIIII", _MAGIC, 0, _HEADER_SIZE + _ENTRY_SIZE, 2, 0)
            + b"\x00" * _ENTRY_SIZE
            + b"\r\n"
        )
        with BinaryReader.open_file(empty_names) as reader:
            assert fmt.probe(reader) is False

    def test_synthetic_open_list_read(self, tmp_path: Path) -> None:
        txt_data = b"Winters CFP script payload\r\n"
        png_data = b"\x89PNG\r\n\x1a\n" + bytes(range(64))
        jp_name = "音声.wav"
        wav_data = b"RIFF" + b"\x00" * 32

        arc_path = tmp_path / "sample.cfp"
        arc_path.write_bytes(
            _build_cfp(
                [
                    ("script.txt", txt_data),
                    ("title.png", png_data),
                    (jp_name, wav_data),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "CFP/CAPYBARA"
            assert len(arc) == 3
            entries = arc.entries()
            assert [e.name for e in entries] == ["script.txt", "title.png", jp_name]
            assert [e.type for e in entries] == ["script", "image", "audio"]
            assert arc.read("script.txt") == txt_data
            assert arc.read("title.png") == png_data
            assert arc.read(jp_name) == wav_data

    def test_payloads_before_names_and_empty_line_skipped(self, tmp_path: Path) -> None:
        data_a = b"alpha"
        data_b = b"bravo"
        arc_path = tmp_path / "alt.cfp"
        arc_path.write_bytes(
            _build_cfp(
                [("a.txt", data_a), ("", b""), ("b.bin", data_b)],
                newline=b"\n",
                payloads_before_names=True,
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "CFP/CAPYBARA"
            assert [e.name for e in arc.entries()] == ["a.txt", "b.bin"]
            assert arc.read("a.txt") == data_a
            assert arc.read("b.bin") == data_b

    def test_create_and_read_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        a_data = b"Alpha payload 12345"
        b_data = b"Beta binary \x00\x01\x02\x03\xfe\xff"
        c_data = b""
        (src_dir / "alpha.txt").write_bytes(a_data)
        (src_dir / "beta.bin").write_bytes(b_data)
        (src_dir / "empty.dat").write_bytes(c_data)

        arc_path = tmp_path / "created.cfp"
        with garex.create_archive(
            arc_path,
            ["alpha.txt", "beta.bin", "empty.dat"],
            base_dir=src_dir,
            format="CAPYBARA/CFP",
            backend="native",
        ) as created:
            assert created.format == "CFP/CAPYBARA"
            assert len(created) == 3

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "CFP/CAPYBARA"
            assert arc.read("alpha.txt") == a_data
            assert arc.read("beta.bin") == b_data
            assert arc.read("empty.dat") == c_data

    def test_create_rejects_invalid_inputs(self, tmp_path: Path) -> None:
        fmt = CfpCapybaraFormat()
        out_path = tmp_path / "out.cfp"

        # Empty file list
        with pytest.raises(ValueError):
            with out_path.open("wb") as f:
                fmt.create(f, [], base_dir=tmp_path)

        # Name containing newline
        with pytest.raises(ValueError):
            with out_path.open("wb") as f:
                fmt.create(f, ["bad\nname.txt"], base_dir=tmp_path)

        # Whitespace-only name
        with pytest.raises(ValueError):
            with out_path.open("wb") as f:
                fmt.create(f, ["   "], base_dir=tmp_path)

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = CfpCapybaraFormat()

        # Truncated header
        trunc_hdr = tmp_path / "trunc_hdr.cfp"
        trunc_hdr.write_bytes(b"CAPY")
        with BinaryReader.open_file(trunc_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_hdr)

        # Invalid magic
        bad_magic = tmp_path / "bad_magic.cfp"
        bad_magic.write_bytes(struct.pack("<16sIIII", b"NOPE" + b"\x00" * 12, 0, 32, 4, 0))
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # names_offset overlaps header
        bad_off = tmp_path / "bad_off.cfp"
        bad_off.write_bytes(struct.pack("<16sIIII", _MAGIC, 0, 8, 4, 0) + b"abcd")
        with BinaryReader.open_file(bad_off) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_off)

        # names_length extends beyond file
        bad_len = tmp_path / "bad_len.cfp"
        bad_len.write_bytes(struct.pack("<16sIIII", _MAGIC, 0, _HEADER_SIZE, 100, 0))
        with BinaryReader.open_file(bad_len) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_len)

        # Index entry overlaps names table
        idx_overlap = tmp_path / "idx_overlap.cfp"
        idx_overlap.write_bytes(
            struct.pack("<16sIIII", _MAGIC, 0, _HEADER_SIZE + 4, 7, 0)
            + b"\x00" * 4
            + b"a.bin\r\n"
        )
        with BinaryReader.open_file(idx_overlap) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, idx_overlap)

        # Payload extends beyond file
        oob = bytearray(_build_cfp([("a.bin", b"1234")]))
        struct.pack_into("<II", oob, _HEADER_SIZE, _HEADER_SIZE + _ENTRY_SIZE + 7, 9999)
        oob_path = tmp_path / "oob.cfp"
        oob_path.write_bytes(bytes(oob))
        with BinaryReader.open_file(oob_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_path)

        # Non-empty payload overlaps header
        hdr_overlap = bytearray(_build_cfp([("a.bin", b"1234")]))
        struct.pack_into("<II", hdr_overlap, _HEADER_SIZE, 4, 4)
        hdr_overlap_path = tmp_path / "hdr_overlap.cfp"
        hdr_overlap_path.write_bytes(bytes(hdr_overlap))
        with BinaryReader.open_file(hdr_overlap_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, hdr_overlap_path)

        # No non-empty entries
        no_entries = tmp_path / "no_entries.cfp"
        no_entries.write_bytes(
            struct.pack("<16sIIII", _MAGIC, 0, _HEADER_SIZE + _ENTRY_SIZE, 4, 0)
            + b"\x00" * _ENTRY_SIZE
            + b"\r\n\r\n"
        )
        with BinaryReader.open_file(no_entries) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, no_entries)

    @pytest.mark.bridge
    def test_bridge_parity(self, tmp_path: Path) -> None:
        payload = b"Bridge parity check data\x00\xaa\x55"
        arc_path = tmp_path / "parity.cfp"
        arc_path.write_bytes(_build_cfp([("test.bin", payload)]))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert len(native_arc) == len(bridge_arc) == 1
                assert (
                    hashlib.sha256(native_arc.read("test.bin")).hexdigest()
                    == hashlib.sha256(bridge_arc.read("test.bin")).hexdigest()
                )
