"""Integration and unit tests for pure-Python DAT/CAPYBARA archive decoder."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.winters_capybara import DatCapybaraFormat
from garex.errors import CorruptArchiveError

_MAGIC = b"CAPYBARA DAT 001"
_HEADER_SIZE = 0x18
_ENTRY_SIZE = 0x08


def _build_dat(
    entries: list[tuple[str, bytes]],
    *,
    newline: bytes = b"\r\n",
    encoding: str = "cp932",
    trailing_names: list[str] | None = None,
    payloads_before_names: bool = False,
) -> bytes:
    """Helper to construct a synthetic DAT/CAPYBARA archive."""
    count = len(entries)
    index_size = count * _ENTRY_SIZE
    all_names = [name for name, _ in entries]
    if trailing_names:
        all_names.extend(trailing_names)
    names_bytes = b"".join(name.encode(encoding) + newline for name in all_names)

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
        struct.pack_into("<II", index, idx * _ENTRY_SIZE, cur_data, len(data))
        payloads.extend(data)
        cur_data += len(data)

    header = struct.pack("<16sII", _MAGIC, names_offset, len(names_bytes))
    if payloads_before_names:
        return header + bytes(index) + bytes(payloads) + names_bytes
    return header + bytes(index) + names_bytes + bytes(payloads)


class TestNativeDatCapybara:
    """Test suite for Winters DAT/CAPYBARA archive native format."""

    def test_registered_read_only(self) -> None:
        fmt = get_native_format("DAT/CAPYBARA")
        assert isinstance(fmt, DatCapybaraFormat)
        assert fmt.aliases == ()
        assert fmt.can_write is False
        assert ".dat" in fmt.extensions

    def test_probe_valid_and_invalid(self, tmp_path: Path) -> None:
        fmt = DatCapybaraFormat()

        valid = tmp_path / "valid.dat"
        valid.write_bytes(_build_dat([("a.bin", b"hello")]))
        with BinaryReader.open_file(valid) as reader:
            assert fmt.probe(reader) is True

        # Payloads placed before names table
        valid_alt = tmp_path / "valid_alt.dat"
        valid_alt.write_bytes(
            _build_dat([("a.bin", b"hello")], payloads_before_names=True)
        )
        with BinaryReader.open_file(valid_alt) as reader:
            assert fmt.probe(reader) is True

        # Truncated header
        short = tmp_path / "short.dat"
        short.write_bytes(b"CAPYBARA")
        with BinaryReader.open_file(short) as reader:
            assert fmt.probe(reader) is False

        # Wrong magic with matching CAPY prefix (e.g., CFP DAT 002)
        bad_magic = tmp_path / "bad_magic.dat"
        bad_magic.write_bytes(b"CAPYBARA DAT 002" + b"\x00" * 64)
        with BinaryReader.open_file(bad_magic) as reader:
            assert fmt.probe(reader) is False

        # names_offset out of bounds
        bad_names_off = tmp_path / "bad_names_off.dat"
        bad_names_off.write_bytes(struct.pack("<16sII", _MAGIC, 9999, 10))
        with BinaryReader.open_file(bad_names_off) as reader:
            assert fmt.probe(reader) is False

        # names_length zero
        zero_names = tmp_path / "zero_names.dat"
        zero_names.write_bytes(
            struct.pack("<16sII", _MAGIC, _HEADER_SIZE + _ENTRY_SIZE, 0)
            + b"\x00" * _ENTRY_SIZE
        )
        with BinaryReader.open_file(zero_names) as reader:
            assert fmt.probe(reader) is False

        # names_offset before end of first index entry
        tiny_index = tmp_path / "tiny_index.dat"
        tiny_index.write_bytes(
            struct.pack("<16sII", _MAGIC, _HEADER_SIZE + 4, 6)
            + b"\x00" * 4
            + b"a.bin\n"
        )
        with BinaryReader.open_file(tiny_index) as reader:
            assert fmt.probe(reader) is False

        # Only :END sentinel in names table
        only_end = tmp_path / "only_end.dat"
        only_end.write_bytes(
            struct.pack("<16sII", _MAGIC, _HEADER_SIZE + _ENTRY_SIZE, 6)
            + b"\x00" * _ENTRY_SIZE
            + b":END\r\n"
        )
        with BinaryReader.open_file(only_end) as reader:
            assert fmt.probe(reader) is False

    def test_synthetic_open_list_read(self, tmp_path: Path) -> None:
        txt_data = b"Winters DAT script payload\r\n"
        png_data = b"\x89PNG\r\n\x1a\n" + bytes(range(64))
        jp_name = "音声.wav"
        wav_data = b"RIFF" + b"\x00" * 32

        arc_path = tmp_path / "sample.dat"
        arc_path.write_bytes(
            _build_dat(
                [
                    ("script.txt", txt_data),
                    ("title.png", png_data),
                    (jp_name, wav_data),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/CAPYBARA"
            assert len(arc) == 3
            entries = arc.entries()
            assert [e.name for e in entries] == ["script.txt", "title.png", jp_name]
            assert [e.type for e in entries] == ["script", "image", "audio"]
            assert arc.read("script.txt") == txt_data
            assert arc.read("title.png") == png_data
            assert arc.read(jp_name) == wav_data

    def test_end_sentinel_and_empty_line_and_zero_size(self, tmp_path: Path) -> None:
        data_a = b"alpha"
        data_b = b"bravo"
        # Include empty line (skipped), zero-size entry, and :END sentinel followed by ignored line
        entries = [
            ("a.txt", data_a),
            ("", b""),
            ("empty.dat", b""),
            ("b.bin", data_b),
            (":END", b""),
            ("ignored.bin", b"should-not-appear"),
        ]
        arc_path = tmp_path / "sentinel.dat"
        arc_path.write_bytes(
            _build_dat(entries, newline=b"\n", payloads_before_names=True)
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/CAPYBARA"
            assert [e.name for e in arc.entries()] == ["a.txt", "empty.dat", "b.bin"]
            assert arc.read("a.txt") == data_a
            assert arc.read("empty.dat") == b""
            assert arc.read("b.bin") == data_b

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = DatCapybaraFormat()

        # Truncated header
        trunc_hdr = tmp_path / "trunc_hdr.dat"
        trunc_hdr.write_bytes(b"CAPY")
        with BinaryReader.open_file(trunc_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_hdr)

        # Invalid magic
        bad_magic = tmp_path / "bad_magic.dat"
        bad_magic.write_bytes(struct.pack("<16sII", b"NOPE" + b"\x00" * 12, 24, 4))
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # names_offset overlaps header
        bad_off = tmp_path / "bad_off.dat"
        bad_off.write_bytes(struct.pack("<16sII", _MAGIC, 8, 4) + b"abcd")
        with BinaryReader.open_file(bad_off) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_off)

        # names_length extends beyond file
        bad_len = tmp_path / "bad_len.dat"
        bad_len.write_bytes(struct.pack("<16sII", _MAGIC, _HEADER_SIZE, 100))
        with BinaryReader.open_file(bad_len) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_len)

        # Index entry overlaps names table
        idx_overlap = tmp_path / "idx_overlap.dat"
        idx_overlap.write_bytes(
            struct.pack("<16sII", _MAGIC, _HEADER_SIZE + 4, 7)
            + b"\x00" * 4
            + b"a.bin\r\n"
        )
        with BinaryReader.open_file(idx_overlap) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, idx_overlap)

        # Payload extends beyond file
        oob = bytearray(_build_dat([("a.bin", b"1234")]))
        struct.pack_into("<II", oob, _HEADER_SIZE, _HEADER_SIZE + _ENTRY_SIZE + 7, 9999)
        oob_path = tmp_path / "oob.dat"
        oob_path.write_bytes(bytes(oob))
        with BinaryReader.open_file(oob_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_path)

        # Non-empty payload overlaps header
        hdr_overlap = bytearray(_build_dat([("a.bin", b"1234")]))
        struct.pack_into("<II", hdr_overlap, _HEADER_SIZE, 4, 4)
        hdr_overlap_path = tmp_path / "hdr_overlap.dat"
        hdr_overlap_path.write_bytes(bytes(hdr_overlap))
        with BinaryReader.open_file(hdr_overlap_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, hdr_overlap_path)

        # No valid entries
        no_entries = tmp_path / "no_entries.dat"
        no_entries.write_bytes(
            struct.pack("<16sII", _MAGIC, _HEADER_SIZE + _ENTRY_SIZE, 4)
            + b"\x00" * _ENTRY_SIZE
            + b"\r\n\r\n"
        )
        with BinaryReader.open_file(no_entries) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, no_entries)

    @pytest.mark.bridge
    def test_bridge_parity(self, tmp_path: Path) -> None:
        payload = b"Bridge parity check data\x00\xaa\x55"
        arc_path = tmp_path / "parity.dat"
        arc_path.write_bytes(_build_dat([("test.bin", payload)]))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert len(native_arc) == len(bridge_arc) == 1
                assert (
                    hashlib.sha256(native_arc.read("test.bin")).hexdigest()
                    == hashlib.sha256(bridge_arc.read("test.bin")).hexdigest()
                )
