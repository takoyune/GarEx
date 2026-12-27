"""Integration and unit tests for pure-Python F&C Co. MRG/mrg0 (.mrg) archive format."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError, UnsupportedFormatError

HEADER_SIZE = 0x10
ENTRY_SIZE = 0x4C
NAME_SIZE = 0x40
MAGIC = b"mrg0"


def _build_mrg0(
    entries: list[tuple[str, bytes]],
    *,
    encoding: str = "cp932",
    extra_gap: int = 0,
) -> bytes:
    """Construct a synthetic F&C Co. MRG/mrg0 archive."""
    count = len(entries)
    data_offset = HEADER_SIZE + count * ENTRY_SIZE + extra_gap

    header = bytearray(data_offset)
    struct.pack_into("<4siII", header, 0, MAGIC, count, data_offset, 0)

    payload = bytearray()
    index_pos = HEADER_SIZE
    for name, data in entries:
        raw_name = name.encode(encoding)
        if len(raw_name) > NAME_SIZE:
            raise ValueError(f"Name {name!r} exceeds {NAME_SIZE} bytes in {encoding}")
        header[index_pos : index_pos + len(raw_name)] = raw_name
        struct.pack_into("<I", header, index_pos + NAME_SIZE, len(data))
        payload.extend(data)
        index_pos += ENTRY_SIZE

    return bytes(header + payload)


class TestNativeMrg0:
    """Test suite for F&C Co. MRG/mrg0 native archive format."""

    def test_format_registration_and_aliases(self) -> None:
        fmt = get_native_format("MRG/mrg0")
        assert fmt is not None
        assert fmt.tag == "MRG/mrg0"
        assert fmt.extensions == ("mrg",)
        assert fmt.can_write is True
        assert get_native_format("MRG0") is fmt
        assert get_native_format("mrg0") is fmt

    def test_probe_valid_and_invalid(self, tmp_path: Path) -> None:
        fmt = get_native_format("MRG/mrg0")
        assert fmt is not None

        valid_bytes = _build_mrg0([("hello.txt", b"hello world")])
        valid_path = tmp_path / "valid.mrg"
        valid_path.write_bytes(valid_bytes)
        with BinaryReader.open_file(valid_path) as reader:
            assert fmt.probe(reader) is True
        with BinaryReader(valid_bytes) as reader:
            assert fmt.probe(reader) is True

        # Wrong magic
        wrong_magic = tmp_path / "wrong.mrg"
        wrong_magic.write_bytes(b"NOPE" + valid_bytes[4:])
        with BinaryReader.open_file(wrong_magic) as reader:
            assert fmt.probe(reader) is False

        # Random bytes
        rand = tmp_path / "random.mrg"
        rand.write_bytes(bytes((i * 37) % 256 for i in range(256)))
        with BinaryReader.open_file(rand) as reader:
            assert fmt.probe(reader) is False

        # Truncated header
        tiny = tmp_path / "tiny.mrg"
        tiny.write_bytes(MAGIC + b"\x01\x00\x00\x00")
        with BinaryReader.open_file(tiny) as reader:
            assert fmt.probe(reader) is False

        # Zero count
        zero = tmp_path / "zero.mrg"
        zero.write_bytes(struct.pack("<4siII", MAGIC, 0, HEADER_SIZE, 0) + b"\x00" * 16)
        with BinaryReader.open_file(zero) as reader:
            assert fmt.probe(reader) is False

        # Negative count
        neg = tmp_path / "neg.mrg"
        neg.write_bytes(struct.pack("<4siII", MAGIC, -1, HEADER_SIZE, 0) + b"\x00" * 16)
        with BinaryReader.open_file(neg) as reader:
            assert fmt.probe(reader) is False

        # Oversized count
        huge = tmp_path / "huge.mrg"
        huge.write_bytes(struct.pack("<4siII", MAGIC, 0x40000, HEADER_SIZE, 0) + b"\x00" * 16)
        with BinaryReader.open_file(huge) as reader:
            assert fmt.probe(reader) is False

        # data_offset overlapping index table
        overlap = bytearray(HEADER_SIZE + ENTRY_SIZE + 8)
        struct.pack_into("<4siII", overlap, 0, MAGIC, 1, HEADER_SIZE + 4, 0)
        overlap[HEADER_SIZE : HEADER_SIZE + 5] = b"a.bin"
        struct.pack_into("<I", overlap, HEADER_SIZE + NAME_SIZE, 4)
        overlap_path = tmp_path / "overlap.mrg"
        overlap_path.write_bytes(bytes(overlap))
        with BinaryReader.open_file(overlap_path) as reader:
            assert fmt.probe(reader) is False

        # Entry extending past EOF
        past_eof = bytearray(HEADER_SIZE + ENTRY_SIZE + 4)
        struct.pack_into("<4siII", past_eof, 0, MAGIC, 1, HEADER_SIZE + ENTRY_SIZE, 0)
        past_eof[HEADER_SIZE : HEADER_SIZE + 5] = b"a.bin"
        struct.pack_into("<I", past_eof, HEADER_SIZE + NAME_SIZE, 16)
        past_eof_path = tmp_path / "past_eof.mrg"
        past_eof_path.write_bytes(bytes(past_eof))
        with BinaryReader.open_file(past_eof_path) as reader:
            assert fmt.probe(reader) is False

    def test_synthetic_open_list_read(self, tmp_path: Path) -> None:
        script_data = b"scene script payload\r\n"
        img_data = b"\x89PNG\r\n\x1a\n" + bytes(range(32))
        audio_data = b"OggS\x00\x02audio-sample"
        empty_data = b""

        arc_path = tmp_path / "data.mrg"
        arc_path.write_bytes(
            _build_mrg0(
                [
                    ("scene01.txt", script_data),
                    ("背景.png", img_data),
                    ("voice01.ogg", audio_data),
                    ("empty.bin", empty_data),
                ],
                extra_gap=16,
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "MRG/mrg0"
            assert len(arc) == 4
            entries = arc.entries()
            assert [e.name for e in entries] == [
                "scene01.txt",
                "背景.png",
                "voice01.ogg",
                "empty.bin",
            ]
            assert entries[0].type == "script"
            assert entries[1].type == "image"
            assert entries[2].type == "audio"
            assert entries[3].type == "unknown"
            assert all(e.packed_size is None for e in entries)

            expected_base = HEADER_SIZE + 4 * ENTRY_SIZE + 16
            assert entries[0].offset == expected_base
            assert entries[1].offset == expected_base + len(script_data)
            assert entries[2].offset == expected_base + len(script_data) + len(img_data)
            assert entries[3].offset == expected_base + len(script_data) + len(img_data) + len(audio_data)

            assert arc.read("scene01.txt") == script_data
            assert arc.read("背景.png") == img_data
            assert arc.read("voice01.ogg") == audio_data
            assert arc.read("empty.bin") == empty_data

    def test_create_and_read_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        (src_dir / "sub").mkdir()

        a_bytes = b"MRG0 archive text entry\r\n"
        b_bytes = bytes((i * 13) % 256 for i in range(128))
        c_bytes = b""
        (src_dir / "intro.txt").write_bytes(a_bytes)
        (src_dir / "sub" / "cg01.bmp").write_bytes(b_bytes)
        (src_dir / "zero.dat").write_bytes(c_bytes)

        arc_path = tmp_path / "created.mrg"
        with garex.create_archive(
            arc_path,
            ["intro.txt", "sub/cg01.bmp", "zero.dat"],
            base_dir=src_dir,
            format="MRG/mrg0",
            backend="native",
        ) as created:
            assert created.format == "MRG/mrg0"
            assert len(created) == 3

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "MRG/mrg0"
            assert [e.name for e in arc.entries()] == ["intro.txt", "cg01.bmp", "zero.dat"]
            assert arc.read("intro.txt") == a_bytes
            assert arc.read("cg01.bmp") == b_bytes
            assert arc.read("zero.dat") == c_bytes

    def test_create_rejects_empty_and_overlong_name(self, tmp_path: Path) -> None:
        fmt = get_native_format("MRG/mrg0")
        assert fmt is not None

        with pytest.raises(ValueError):
            with open(tmp_path / "empty.mrg", "wb") as out:
                fmt.create(out, [], base_dir=tmp_path)

        long_name = "a" * (NAME_SIZE + 1) + ".bin"
        src = tmp_path / long_name
        src.write_bytes(b"data")
        with pytest.raises(ValueError):
            with open(tmp_path / "long.mrg", "wb") as out:
                fmt.create(out, [long_name], base_dir=tmp_path)

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = get_native_format("MRG/mrg0")
        assert fmt is not None

        cases: dict[str, bytes] = {
            "truncated_header.mrg": b"mrg0\x01\x00",
            "bad_magic.mrg": struct.pack("<4siII", b"BAD!", 1, HEADER_SIZE + ENTRY_SIZE, 0) + b"\x00" * ENTRY_SIZE,
            "zero_count.mrg": struct.pack("<4siII", MAGIC, 0, HEADER_SIZE, 0),
            "neg_count.mrg": struct.pack("<4siII", MAGIC, -5, HEADER_SIZE, 0),
            "huge_count.mrg": struct.pack("<4siII", MAGIC, 0x50000, HEADER_SIZE, 0),
            "overlap_data.mrg": struct.pack("<4siII", MAGIC, 1, HEADER_SIZE + 16, 0) + b"\x00" * ENTRY_SIZE,
            "data_past_eof.mrg": struct.pack("<4siII", MAGIC, 1, 9999, 0) + b"\x00" * ENTRY_SIZE,
            "empty_name.mrg": struct.pack("<4siII", MAGIC, 1, HEADER_SIZE + ENTRY_SIZE, 0)
            + b"\x00" * ENTRY_SIZE
            + b"data",
        }

        for filename, content in cases.items():
            path = tmp_path / filename
            path.write_bytes(content)
            with BinaryReader.open_file(path) as reader:
                with pytest.raises(CorruptArchiveError):
                    fmt.list_entries(reader, path)

        # Entry extends beyond EOF
        overflow = bytearray(HEADER_SIZE + ENTRY_SIZE + 4)
        struct.pack_into("<4siII", overflow, 0, MAGIC, 1, HEADER_SIZE + ENTRY_SIZE, 0)
        overflow[HEADER_SIZE : HEADER_SIZE + 5] = b"x.bin"
        struct.pack_into("<I", overflow, HEADER_SIZE + NAME_SIZE, 100)
        overflow_path = tmp_path / "overflow.mrg"
        overflow_path.write_bytes(bytes(overflow))
        with BinaryReader.open_file(overflow_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, overflow_path)

    @pytest.mark.bridge
    def test_bridge_parity(self, tmp_path: Path) -> None:
        clip1 = b"MRG0 bridge parity text\r\n"
        clip2 = bytes((i * 19) % 256 for i in range(64))
        arc_path = tmp_path / "parity.mrg"
        arc_path.write_bytes(_build_mrg0([("hello.txt", clip1), ("data.bin", clip2)]))

        try:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert bridge_arc.format == "MRG/mrg0"
                assert [e.name for e in bridge_arc.entries()] == ["hello.txt", "data.bin"]
                assert (
                    hashlib.sha256(bridge_arc.read("hello.txt")).hexdigest()
                    == hashlib.sha256(clip1).hexdigest()
                )
                assert (
                    hashlib.sha256(bridge_arc.read("data.bin")).hexdigest()
                    == hashlib.sha256(clip2).hexdigest()
                )
        except UnsupportedFormatError:
            pytest.skip("GARbro bridge does not support MRG/mrg0 in this environment")
