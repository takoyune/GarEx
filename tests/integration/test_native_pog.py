"""Integration and unit tests for pure-Python 060/POG (ads engine audio archive) codec."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError, UnsupportedFormatError

POG_MAGIC = b"POG\x00"


def _build_pog(
    entries: list[tuple[str, bytes]],
    *,
    names_header: int | None = None,
    index_order: list[int] | None = None,
) -> bytes:
    """Construct a synthetic 060/POG archive matching ArcPOG.cs layout."""
    count = len(entries)
    offsets_pos = 0x10
    data_start = offsets_pos + (count + 1) * 4

    offsets: list[int] = []
    payload = bytearray()
    cursor = data_start
    for _name, data in entries:
        offsets.append(cursor)
        payload.extend(data)
        cursor += len(data)
    offsets.append(cursor)
    names_offset = cursor

    header = struct.pack("<4sIiI", POG_MAGIC, names_offset, count, 0)
    offset_table = struct.pack(f"<{count + 1}I", *offsets)

    names_body = bytearray()
    order = index_order if index_order is not None else list(range(count))
    for idx in order:
        raw_name = entries[idx][0].encode("cp932") + b"\x00"
        length = 4 + len(raw_name)
        names_body.extend(struct.pack("<ii", length, idx))
        names_body.extend(raw_name)

    header_val = count if names_header is None else names_header
    names_section = struct.pack("<i", header_val) + bytes(names_body)
    return header + offset_table + bytes(payload) + names_section


class TestNativePog:
    """Test suite for ads engine 060/POG archive decoder and creator."""

    def test_format_registration_and_aliases(self) -> None:
        fmt = get_native_format("060/POG")
        assert fmt is not None
        assert fmt.tag == "060/POG"
        assert fmt.can_write is True
        assert get_native_format("POG") is fmt
        assert get_native_format("ADS/POG") is fmt

    def test_probe_accepts_valid_and_rejects_invalid(self, tmp_path: Path) -> None:
        fmt = get_native_format("060/POG")
        assert fmt is not None

        valid = _build_pog([("bgm/title.ogg", b"OggS\x00\x02title")])
        with BinaryReader(valid) as reader:
            assert fmt.probe(reader) is True

        # Wrong magic
        bad_magic = tmp_path / "bad_magic.pog"
        bad_magic.write_bytes(b"NOPE" + valid[4:])
        with BinaryReader.open_file(bad_magic) as reader:
            assert fmt.probe(reader) is False

        # Truncated header (< 16 bytes)
        with BinaryReader(POG_MAGIC + b"\x00" * 8) as reader:
            assert fmt.probe(reader) is False

        # Zero count
        zero_count = struct.pack("<4sIiI", POG_MAGIC, 20, 0, 0) + b"\x00" * 16
        with BinaryReader(zero_count) as reader:
            assert fmt.probe(reader) is False

        # Excessive count
        huge_count = struct.pack("<4sIiI", POG_MAGIC, 20, 0x50000, 0) + b"\x00" * 16
        with BinaryReader(huge_count) as reader:
            assert fmt.probe(reader) is False

        # names_offset out of bounds
        bad_names_off = struct.pack("<4sIiI", POG_MAGIC, 9999, 1, 0) + struct.pack("<II", 24, 28) + b"abcd"
        with BinaryReader(bad_names_off) as reader:
            assert fmt.probe(reader) is False

        # names_offset inside offset table
        overlapping_names = struct.pack("<4sIiI", POG_MAGIC, 16, 1, 0) + struct.pack("<II", 24, 28) + b"abcd\x00\x00\x00\x00"
        with BinaryReader(overlapping_names) as reader:
            assert fmt.probe(reader) is False

        # Empty file
        with BinaryReader(b"") as reader:
            assert fmt.probe(reader) is False

    def test_synthetic_open_list_read(self, tmp_path: Path) -> None:
        clip1 = b"OggS\x00\x02first-bgm-stream"
        clip2 = b"RIFF\x10\x00\x00\x00WAVEfmt-voice"
        clip3 = b"OggS\x00\x02third-effect"
        entries_in = [
            ("bgm/op.ogg", clip1),
            ("voice/001.wav", clip2),
            ("se/click.ogg", clip3),
        ]
        # Reversed name table order ensures index mapping is respected
        arc_path = tmp_path / "audio.pog"
        arc_path.write_bytes(_build_pog(entries_in, index_order=[2, 0, 1]))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "060/POG"
            assert len(arc) == 3
            entries = arc.entries()
            assert [e.name for e in entries] == [n for n, _ in entries_in]
            assert all(e.type == "audio" for e in entries)
            assert all(e.packed_size is None for e in entries)
            for name, payload in entries_in:
                assert arc.read(name) == payload

    def test_roundtrip_create_and_read(self, tmp_path: Path) -> None:
        fmt = get_native_format("060/POG")
        assert fmt is not None

        src_dir = tmp_path / "src"
        (src_dir / "bgm").mkdir(parents=True)
        (src_dir / "voice").mkdir(parents=True)

        files_data = {
            "bgm/theme.ogg": b"OggS\x00\x02theme-music-bytes",
            "voice/line_01.wav": b"RIFF\x24\x00\x00\x00WAVEline-one-data",
            "empty.ogg": b"",
        }
        for rel, data in files_data.items():
            (src_dir / rel).write_bytes(data)

        arc_path = tmp_path / "packed.pog"
        with open(arc_path, "wb") as out:
            fmt.create(out, list(files_data.keys()), base_dir=src_dir)

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "060/POG"
            assert len(arc) == len(files_data)
            assert [e.name for e in arc.entries()] == list(files_data.keys())
            for rel, expected in files_data.items():
                actual = arc.read(rel)
                assert hashlib.sha256(actual).hexdigest() == hashlib.sha256(expected).hexdigest()

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = get_native_format("060/POG")
        assert fmt is not None

        src_dir = tmp_path / "src"
        src_dir.mkdir()
        out_path = tmp_path / "invalid.pog"

        # Empty file list
        with open(out_path, "wb") as out:
            with pytest.raises(ValueError):
                fmt.create(out, [], base_dir=src_dir)

        # Path traversal attempt
        with open(out_path, "wb") as out:
            with pytest.raises(ValueError):
                fmt.create(out, ["../secret.ogg"], base_dir=src_dir)

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = get_native_format("060/POG")
        assert fmt is not None

        # Negative / reversed offsets (next_offset < offset)
        rev_off = (
            struct.pack("<4sIiI", POG_MAGIC, 32, 1, 0)
            + struct.pack("<II", 28, 24)
            + b"12345678"
            + struct.pack("<i", 0)
        )
        p1 = tmp_path / "rev_off.pog"
        p1.write_bytes(rev_off)
        with BinaryReader.open_file(p1) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p1)

        # Offset pointing into offset table
        bad_off = (
            struct.pack("<4sIiI", POG_MAGIC, 32, 1, 0)
            + struct.pack("<II", 8, 28)
            + b"12345678"
            + struct.pack("<i", 0)
        )
        p2 = tmp_path / "bad_off.pog"
        p2.write_bytes(bad_off)
        with BinaryReader.open_file(p2) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p2)

        # Offset extending past EOF
        past_eof = (
            struct.pack("<4sIiI", POG_MAGIC, 32, 1, 0)
            + struct.pack("<II", 24, 9999)
            + b"12345678"
            + struct.pack("<i", 0)
        )
        p3 = tmp_path / "past_eof.pog"
        p3.write_bytes(past_eof)
        with BinaryReader.open_file(p3) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p3)

        # Name index out of range
        bad_idx = (
            struct.pack("<4sIiI", POG_MAGIC, 28, 1, 0)
            + struct.pack("<II", 24, 28)
            + b"abcd"
            + struct.pack("<iii", 1, 4 + 6, 5)
            + b"a.ogg\x00"
        )
        p4 = tmp_path / "bad_idx.pog"
        p4.write_bytes(bad_idx)
        with BinaryReader.open_file(p4) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p4)

        # Name record length < 4
        bad_len = (
            struct.pack("<4sIiI", POG_MAGIC, 28, 1, 0)
            + struct.pack("<II", 24, 28)
            + b"abcd"
            + struct.pack("<iii", 1, 2, 0)
        )
        p5 = tmp_path / "bad_len.pog"
        p5.write_bytes(bad_len)
        with BinaryReader.open_file(p5) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p5)

        # Truncated name record string
        trunc_name = (
            struct.pack("<4sIiI", POG_MAGIC, 28, 1, 0)
            + struct.pack("<II", 24, 28)
            + b"abcd"
            + struct.pack("<iii", 1, 20, 0)
            + b"short\x00"
        )
        p6 = tmp_path / "trunc_name.pog"
        p6.write_bytes(trunc_name)
        with BinaryReader.open_file(p6) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p6)

        # Negative count
        neg_count = struct.pack("<4sIiI", POG_MAGIC, 20, -1, 0) + b"\x00" * 16
        p7 = tmp_path / "neg_count.pog"
        p7.write_bytes(neg_count)
        with BinaryReader.open_file(p7) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p7)

    @pytest.mark.bridge
    def test_bridge_parity(self, tmp_path: Path) -> None:
        clip1 = b"OggS\x00\x02bridge-parity-clip-1"
        clip2 = b"RIFF\x14\x00\x00\x00WAVEbridge-clip-2"
        entries_in = [("bgm/p1.ogg", clip1), ("voice/p2.wav", clip2)]
        arc_path = tmp_path / "parity.pog"
        arc_path.write_bytes(_build_pog(entries_in))

        try:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert bridge_arc.format == "060/POG"
                with garex.open_archive(arc_path, backend="native") as native_arc:
                    assert [e.name for e in native_arc.entries()] == [e.name for e in bridge_arc.entries()]
                    for name, _ in entries_in:
                        assert (
                            hashlib.sha256(native_arc.read(name)).hexdigest()
                            == hashlib.sha256(bridge_arc.read(name)).hexdigest()
                        )
        except UnsupportedFormatError:
            pytest.skip("GARbro bridge does not recognize 060/POG in this environment")
