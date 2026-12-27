"""Integration and hardening tests for pure-Python DJSYSTEM DAT/DJSYSTEM decoder and creator."""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

MAGIC = b"FILECMB-DATA-LIST-IN\n"
LIST_END = b"LIST-END\n"
DJCODE_ENCODE_PREFIX = b"DJCODE NLINE-ENCODE\n"
DJCODE_NO_ENCODE_PREFIX = b"DJCODE NLINE-NO-ENCODE\n"


def _encode_djcode_full(data: bytes) -> bytes:
    """Wrap payload with DJCODE NLINE-ENCODE header and XOR all bytes with 0xFF."""
    return DJCODE_ENCODE_PREFIX + bytes(b ^ 0xFF for b in data)


def _encode_djcode_no_crlf(data: bytes) -> bytes:
    """Wrap payload with DJCODE NLINE-NO-ENCODE header, leaving CRLF un-XORed."""
    out = bytearray(data)
    i = 0
    length = len(out)
    while i < length:
        if out[i] == 0x0D and i + 1 < length and out[i + 1] == 0x0A:
            i += 2
        else:
            out[i] ^= 0xFF
            i += 1
    return DJCODE_NO_ENCODE_PREFIX + bytes(out)


def _build_djsystem(
    entries: list[tuple[str, bytes]],
    *,
    encoding: str = "cp932",
    line_ending: bytes = b"\n",
    include_end: bool = True,
    trailing_tab_spaces: str = "",
) -> bytes:
    """Build a valid synthetic DAT/DJSYSTEM archive."""
    encoded_names = [name.encode(encoding) for name, _ in entries]
    header_magic = b"FILECMB-DATA-LIST-IN" + (b"\n" if line_ending == b"\n" else line_ending)
    # Wait: canonical magic always ends with LF; preserve exact header when testing CRLF body.
    if line_ending != b"\n":
        header_magic = MAGIC
    end_marker = (b"LIST-END" + line_ending) if include_end else b""

    data_start = 0
    for _ in range(16):
        cursor = data_start
        index_buf = bytearray()
        for raw_name, (_, payload) in zip(encoded_names, entries, strict=True):
            start = cursor
            end = cursor + len(payload)
            index_buf += raw_name + b"\t" + str(start).encode("ascii")
            index_buf += trailing_tab_spaces.encode("ascii") + b"\t" + str(end).encode("ascii")
            index_buf += line_ending
            cursor = end
        new_data_start = len(header_magic) + len(index_buf) + len(end_marker)
        if new_data_start == data_start:
            break
        data_start = new_data_start

    return header_magic + bytes(index_buf) + end_marker + b"".join(p for _, p in entries)


class TestNativeDatDjSystem:
    """Test suite for DJSYSTEM DAT/DJSYSTEM native format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("DAT/DJSYSTEM")
        assert fmt is not None
        assert fmt.tag == "DAT/DJSYSTEM"
        assert fmt.extensions == ("dat",)
        assert fmt.can_write is True
        assert get_native_format("DJSYSTEM/DAT") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/DJSYSTEM")
        assert fmt is not None
        backend = NativeBackend()

        # Wrong magic
        wrong_magic = tmp_path / "wrong_magic.dat"
        wrong_magic.write_bytes(b"FILECMB-OTHER-HEADER\na.bin\t0\t4\nLIST-END\n1234")
        with BinaryReader.open_file(wrong_magic) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(wrong_magic) is None

        # Random bytes
        rand_file = tmp_path / "random.dat"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)

        # Truncated magic
        tiny_file = tmp_path / "tiny.dat"
        tiny_file.write_bytes(b"FILECMB-DATA")
        with BinaryReader.open_file(tiny_file) as reader:
            assert not fmt.probe(reader)

        # Magic only (zero entries)
        empty_idx = tmp_path / "empty.dat"
        empty_idx.write_bytes(MAGIC + LIST_END)
        with BinaryReader.open_file(empty_idx) as reader:
            assert not fmt.probe(reader)

        # Malformed index line
        bad_line = tmp_path / "bad_line.dat"
        bad_line.write_bytes(MAGIC + b"not_a_valid_line\nLIST-END\n")
        with BinaryReader.open_file(bad_line) as reader:
            assert not fmt.probe(reader)

        # Entry out of bounds
        oob = tmp_path / "oob.dat"
        oob.write_bytes(MAGIC + b"a.bin\t100\t9999\nLIST-END\n1234")
        with BinaryReader.open_file(oob) as reader:
            assert not fmt.probe(reader)

        # Entry with end < start
        inverted = tmp_path / "inverted.dat"
        inverted.write_bytes(MAGIC + b"a.bin\t50\t40\nLIST-END\n" + b"x" * 60)
        with BinaryReader.open_file(inverted) as reader:
            assert not fmt.probe(reader)

        # Entry overlapping header/index
        overlap = tmp_path / "overlap.dat"
        overlap.write_bytes(MAGIC + b"a.bin\t0\t10\nLIST-END\n" + b"x" * 16)
        with BinaryReader.open_file(overlap) as reader:
            assert not fmt.probe(reader)

    def test_synthetic_open_list_read_raw_and_djcode(self, tmp_path: Path) -> None:
        raw_text = b"Plain DJSYSTEM payload\n"
        vic_audio = b"VIC0" + b"\x11\x22\x33\x44" * 4
        encoded_plain = b"Secret script line 1\nSecret script line 2\n"
        encoded_payload = _encode_djcode_full(encoded_plain)
        noenc_plain = b"Line A\r\nLine B\r\nEnd"
        noenc_payload = _encode_djcode_no_crlf(noenc_plain)
        jp_name = "音声テスト.vic"
        jp_data = b"VOICE-DATA-JP"

        arc_path = tmp_path / "sample.dat"
        arc_path.write_bytes(
            _build_djsystem(
                [
                    ("intro.txt", raw_text),
                    ("voice01.vic", vic_audio),
                    ("script_enc.txt", encoded_payload),
                    ("script_noenc.txt", noenc_payload),
                    ("empty.bin", b""),
                    (jp_name, jp_data),
                ],
                trailing_tab_spaces="  ",
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/DJSYSTEM"
            assert len(arc) == 6
            entries = arc.entries()

            assert [e.name for e in entries] == [
                "intro.txt",
                "voice01.vic",
                "script_enc.txt",
                "script_noenc.txt",
                "empty.bin",
                jp_name,
            ]
            assert entries[0].type == "script"
            assert entries[1].type == "audio"
            assert entries[2].size == len(encoded_payload)
            assert entries[3].size == len(noenc_payload)
            assert entries[4].size == 0
            assert entries[5].type == "audio"

            assert arc.read("intro.txt") == raw_text
            assert arc.read("voice01.vic") == vic_audio
            assert arc.read("script_enc.txt") == encoded_plain
            assert arc.read("script_noenc.txt") == noenc_plain
            assert arc.read("empty.bin") == b""
            assert arc.read(jp_name) == jp_data

    def test_synthetic_crlf_index_lines(self, tmp_path: Path) -> None:
        arc_path = tmp_path / "crlf.dat"
        arc_path.write_bytes(
            _build_djsystem(
                [
                    ("a.txt", b"hello"),
                    ("b.vic", b"audio!"),
                ],
                line_ending=b"\r\n",
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/DJSYSTEM"
            assert arc.read("a.txt") == b"hello"
            assert arc.read("b.vic") == b"audio!"

    def test_djcode_edge_cases(self, tmp_path: Path) -> None:
        # Payload starting with DJCODE NLINE- but unknown mode stays raw.
        unknown_mode = b"DJCODE NLINE-OTHER\n1234"
        # Empty DJCODE NLINE-ENCODE\n decodes to b"".
        empty_enc = DJCODE_ENCODE_PREFIX
        # Empty DJCODE NLINE-NO-ENCODE\n decodes to b"".
        empty_noenc = DJCODE_NO_ENCODE_PREFIX
        # Trailing bare CR at EOF should be XORed with 0xFF.
        bare_cr_plain = b"abc\r"
        bare_cr_payload = _encode_djcode_no_crlf(bare_cr_plain)

        arc_path = tmp_path / "edge.dat"
        arc_path.write_bytes(
            _build_djsystem(
                [
                    ("unknown_mode.bin", unknown_mode),
                    ("empty_enc.txt", empty_enc),
                    ("empty_noenc.txt", empty_noenc),
                    ("bare_cr.txt", bare_cr_payload),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.read("unknown_mode.bin") == unknown_mode
            assert arc.read("empty_enc.txt") == b""
            assert arc.read("empty_noenc.txt") == b""
            assert arc.read("bare_cr.txt") == bare_cr_plain

    def test_create_and_read_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir(parents=True)

        a_data = b"DJSYSTEM stored payload A"
        b_data = b"VIC-audio-bytes-12345"
        c_data = b""
        (src_dir / "alpha.txt").write_bytes(a_data)
        (src_dir / "beta.vic").write_bytes(b_data)
        (src_dir / "empty.dat").write_bytes(c_data)

        arc_path = tmp_path / "created.dat"
        with garex.create_archive(
            arc_path,
            ["alpha.txt", "beta.vic", "empty.dat"],
            base_dir=src_dir,
            format="DJSYSTEM/DAT",
            backend="native",
        ) as created:
            assert created.format == "DAT/DJSYSTEM"
            assert len(created) == 3

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/DJSYSTEM"
            entries = arc.entries()
            assert [e.name for e in entries] == ["alpha.txt", "beta.vic", "empty.dat"]
            assert entries[1].type == "audio"
            assert arc.read("alpha.txt") == a_data
            assert arc.read("beta.vic") == b_data
            assert arc.read("empty.dat") == c_data

    def test_corrupt_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/DJSYSTEM")
        assert fmt is not None

        # Wrong magic
        bad_magic = tmp_path / "bad_magic.dat"
        bad_magic.write_bytes(b"NOPE\na.bin\t10\t14\nLIST-END\n1234")
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Truncated magic
        short_hdr = tmp_path / "short.dat"
        short_hdr.write_bytes(b"FILECMB")
        with BinaryReader.open_file(short_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short_hdr)

        # Zero entries
        zero_entries = tmp_path / "zero.dat"
        zero_entries.write_bytes(MAGIC + LIST_END)
        with BinaryReader.open_file(zero_entries) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, zero_entries)

        # Malformed line
        bad_line = tmp_path / "bad_line.dat"
        bad_line.write_bytes(MAGIC + b"bad line without tabs\nLIST-END\n")
        with BinaryReader.open_file(bad_line) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_line)

        # Inverted range (end < start)
        inverted = tmp_path / "inverted.dat"
        inverted.write_bytes(MAGIC + b"a.bin\t100\t50\nLIST-END\n" + b"a" * 120)
        with BinaryReader.open_file(inverted) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, inverted)

        # Offset overlaps index table
        overlap = tmp_path / "overlap.dat"
        overlap.write_bytes(MAGIC + b"a.bin\t5\t9\nLIST-END\n1234")
        with BinaryReader.open_file(overlap) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, overlap)

        # Extends beyond EOF
        oob = tmp_path / "oob.dat"
        oob.write_bytes(MAGIC + b"a.bin\t45\t500\nLIST-END\n1234")
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # read_entry out-of-bounds
        valid_path = tmp_path / "valid.dat"
        valid_path.write_bytes(_build_djsystem([("ok.bin", b"1234")]))
        with BinaryReader.open_file(valid_path) as reader:
            _, entries = fmt.list_entries(reader, valid_path)
            bad = dataclasses.replace(entries[0], size=9999)
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, bad)

            neg = dataclasses.replace(entries[0], offset=-1)
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, neg)

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/DJSYSTEM")
        assert fmt is not None

        out = tmp_path / "invalid.dat"
        with open(out, "wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, [], base_dir=tmp_path)

        with open(out, "wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, ["bad name.bin"], base_dir=tmp_path)

        with open(out, "wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, ["bad\tname.bin"], base_dir=tmp_path)

        with open(out, "wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, ["bad\x00name.bin"], base_dir=tmp_path)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        p0 = b"bridge parity raw payload"
        p1_plain = b"bridge parity encoded\nline 2"
        p1 = _encode_djcode_full(p1_plain)
        p2_plain = b"bridge no-encode\r\nline 2"
        p2 = _encode_djcode_no_crlf(p2_plain)
        arc_path = tmp_path / "parity.dat"
        arc_path.write_bytes(
            _build_djsystem(
                [
                    ("first.txt", p0),
                    ("second.txt", p1),
                    ("third.txt", p2),
                    ("voice.vic", b"VIC-PARITY"),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "DAT/DJSYSTEM"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert be.size == ne.size
                assert bridge_arc.read(be.name) == native_data[ne.name]
