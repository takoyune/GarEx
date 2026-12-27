"""Integration and unit tests for pure-Python Artemis engine MJA (.mja) archive format."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError, UnsupportedFormatError

MAGIC = b"MJA0"
HEADER_SIZE = 8
MAX_MJA_ENTRIES = 0x40000


def _build_mja(frames: list[bytes], *, count: int | None = None) -> bytes:
    """Construct a synthetic Artemis engine MJA0 archive."""
    header_count = len(frames) if count is None else count
    out = bytearray(struct.pack("<4si", MAGIC, header_count))
    for frame in frames:
        out.extend(struct.pack("<I", len(frame)))
        out.extend(frame)
    return bytes(out)


class TestNativeMja:
    """Test suite for Artemis engine MJA native archive format."""

    def test_format_registration_and_aliases(self) -> None:
        fmt = get_native_format("MJA")
        assert fmt is not None
        assert fmt.tag == "MJA"
        assert fmt.description == "Artemis engine animation"
        assert fmt.extensions == ("mja",)
        assert fmt.can_write is True
        assert get_native_format("ARTEMIS/MJA") is fmt
        assert get_native_format("artemis/mja") is fmt
        assert get_native_format("MJA0") is fmt
        assert get_native_format("mja0") is fmt

    def test_probe_valid_and_invalid(self, tmp_path: Path) -> None:
        fmt = get_native_format("MJA")
        assert fmt is not None

        valid_bytes = _build_mja([b"\x89PNG\r\n\x1a\nframe0", b"\x89PNG\r\n\x1a\nframe1"])
        valid_path = tmp_path / "valid.mja"
        valid_path.write_bytes(valid_bytes)
        with BinaryReader.open_file(valid_path) as reader:
            assert fmt.probe(reader) is True
        with BinaryReader(valid_bytes) as reader:
            assert fmt.probe(reader) is True

        # Wrong magic
        wrong = tmp_path / "wrong.mja"
        wrong.write_bytes(b"NOPE" + valid_bytes[4:])
        with BinaryReader.open_file(wrong) as reader:
            assert fmt.probe(reader) is False

        # Truncated header
        tiny = tmp_path / "tiny.mja"
        tiny.write_bytes(MAGIC + b"\x01\x00")
        with BinaryReader.open_file(tiny) as reader:
            assert fmt.probe(reader) is False

        # Header only (no frame data)
        header_only = tmp_path / "header_only.mja"
        header_only.write_bytes(struct.pack("<4si", MAGIC, 1))
        with BinaryReader.open_file(header_only) as reader:
            assert fmt.probe(reader) is False

        # Zero count
        zero = tmp_path / "zero.mja"
        zero.write_bytes(struct.pack("<4si", MAGIC, 0) + struct.pack("<I", 4) + b"abcd")
        with BinaryReader.open_file(zero) as reader:
            assert fmt.probe(reader) is False

        # Negative count
        neg = tmp_path / "neg.mja"
        neg.write_bytes(struct.pack("<4si", MAGIC, -1) + struct.pack("<I", 4) + b"abcd")
        with BinaryReader.open_file(neg) as reader:
            assert fmt.probe(reader) is False

        # Oversized count
        huge = tmp_path / "huge.mja"
        huge.write_bytes(struct.pack("<4si", MAGIC, MAX_MJA_ENTRIES) + struct.pack("<I", 4) + b"abcd")
        with BinaryReader.open_file(huge) as reader:
            assert fmt.probe(reader) is False

        # Truncated chunk size header
        trunc_size = tmp_path / "trunc_size.mja"
        trunc_size.write_bytes(struct.pack("<4si", MAGIC, 1) + b"\x04\x00")
        with BinaryReader.open_file(trunc_size) as reader:
            assert fmt.probe(reader) is False

        # Chunk extends beyond EOF
        past_eof = tmp_path / "past_eof.mja"
        past_eof.write_bytes(struct.pack("<4si", MAGIC, 1) + struct.pack("<I", 64) + b"short")
        with BinaryReader.open_file(past_eof) as reader:
            assert fmt.probe(reader) is False

        # Random bytes
        rand = tmp_path / "random.mja"
        rand.write_bytes(bytes((i * 41) % 256 for i in range(128)))
        with BinaryReader.open_file(rand) as reader:
            assert fmt.probe(reader) is False

    def test_synthetic_open_list_read(self, tmp_path: Path) -> None:
        png_frame = b"\x89PNG\r\n\x1a\n" + bytes(range(24))
        jpg_frame = b"\xff\xd8\xff\xe0" + b"JFIF-data"
        raw_frame = b"RAW!" + bytes(range(10))
        empty_frame = b""

        arc_path = tmp_path / "anim.mja"
        arc_path.write_bytes(_build_mja([png_frame, jpg_frame, raw_frame, empty_frame]))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "MJA"
            assert len(arc) == 4
            entries = arc.entries()

            assert [e.name for e in entries] == [
                "anim#0000.png",
                "anim#0001.jpg",
                "anim#0002",
                "anim#0003",
            ]
            assert entries[0].type == "image"
            assert entries[1].type == "image"
            assert entries[2].type == "unknown"
            assert entries[3].type == "unknown"
            assert all(e.packed_size is None for e in entries)

            expected_off0 = HEADER_SIZE + 4
            expected_off1 = expected_off0 + len(png_frame) + 4
            expected_off2 = expected_off1 + len(jpg_frame) + 4
            expected_off3 = expected_off2 + len(raw_frame) + 4
            assert [e.offset for e in entries] == [
                expected_off0,
                expected_off1,
                expected_off2,
                expected_off3,
            ]

            assert arc.read("anim#0000.png") == png_frame
            assert arc.read("anim#0001.jpg") == jpg_frame
            assert arc.read("anim#0002") == raw_frame
            assert arc.read("anim#0003") == empty_frame

    def test_create_and_read_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        f0 = b"\x89PNG\r\n\x1a\nframe-zero"
        f1 = b"RIFF\x0c\x00\x00\x00WEBPvp8x"
        f2 = bytes((i * 17) % 256 for i in range(64))
        (src_dir / "f0.png").write_bytes(f0)
        (src_dir / "f1.webp").write_bytes(f1)
        (src_dir / "f2.bin").write_bytes(f2)

        arc_path = tmp_path / "created.mja"
        with garex.create_archive(
            arc_path,
            ["f0.png", "f1.webp", "f2.bin"],
            base_dir=src_dir,
            format="MJA",
            backend="native",
        ) as created:
            assert created.format == "MJA"
            assert len(created) == 3

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "MJA"
            assert [e.name for e in arc.entries()] == [
                "created#0000.png",
                "created#0001.webp",
                "created#0002",
            ]
            assert arc.read("created#0000.png") == f0
            assert arc.read("created#0001.webp") == f1
            assert arc.read("created#0002") == f2

    def test_create_rejects_empty_file_list(self, tmp_path: Path) -> None:
        fmt = get_native_format("MJA")
        assert fmt is not None

        with pytest.raises(ValueError):
            with open(tmp_path / "empty.mja", "wb") as out:
                fmt.create(out, [], base_dir=tmp_path)

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = get_native_format("MJA")
        assert fmt is not None

        cases: dict[str, bytes] = {
            "truncated_header.mja": b"MJA0\x01",
            "bad_magic.mja": struct.pack("<4si", b"BAD!", 1) + struct.pack("<I", 4) + b"abcd",
            "zero_count.mja": struct.pack("<4si", MAGIC, 0) + struct.pack("<I", 4) + b"abcd",
            "neg_count.mja": struct.pack("<4si", MAGIC, -3) + struct.pack("<I", 4) + b"abcd",
            "huge_count.mja": struct.pack("<4si", MAGIC, 0x50000) + struct.pack("<I", 4) + b"abcd",
            "no_chunks.mja": struct.pack("<4si", MAGIC, 1),
            "truncated_size_hdr.mja": struct.pack("<4si", MAGIC, 1) + b"\x04\x00\x00",
            "payload_past_eof.mja": struct.pack("<4si", MAGIC, 1) + struct.pack("<I", 100) + b"abc",
        }

        for filename, content in cases.items():
            path = tmp_path / filename
            path.write_bytes(content)
            with BinaryReader.open_file(path) as reader:
                with pytest.raises(CorruptArchiveError):
                    fmt.list_entries(reader, path)

    @pytest.mark.bridge
    def test_bridge_parity(self, tmp_path: Path) -> None:
        f0 = b"\x89PNG\r\n\x1a\nbridge-parity-0"
        f1 = bytes((i * 23) % 256 for i in range(48))
        arc_path = tmp_path / "parity.mja"
        arc_path.write_bytes(_build_mja([f0, f1]))

        try:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert bridge_arc.format == "MJA"
                entries = bridge_arc.entries()
                assert len(entries) == 2
                assert (
                    hashlib.sha256(bridge_arc.read(entries[0].name)).hexdigest()
                    == hashlib.sha256(f0).hexdigest()
                )
                assert (
                    hashlib.sha256(bridge_arc.read(entries[1].name)).hexdigest()
                    == hashlib.sha256(f1).hexdigest()
                )
        except UnsupportedFormatError:
            pytest.skip("GARbro bridge does not support MJA in this environment")
