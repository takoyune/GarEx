"""Integration and unit tests for pure-Python GPK2 archive decoder & creator."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.gpk2 import Gpk2Format
from garex.errors import CorruptArchiveError


def _build_gpk2(entries: list[tuple[str, bytes]], encoding: str = "cp932") -> bytes:
    """Helper to construct a synthetic GPK2 archive."""
    buf = bytearray(8)
    records: list[tuple[int, int, bytes]] = []

    for name, data in entries:
        offset = len(buf)
        buf.extend(data)
        encoded = name.encode(encoding)
        assert len(encoded) <= 0x80
        name_field = encoded + b"\x00" * (0x80 - len(encoded))
        records.append((offset, len(data), name_field))

    index_offset = len(buf)
    buf.extend(struct.pack("<i", len(records)))
    for offset, size, name_field in records:
        buf.extend(struct.pack("<II", offset, size))
        buf.extend(name_field)

    struct.pack_into("<4sI", buf, 0, b"GPK2", index_offset)
    return bytes(buf)


class TestNativeGpk2:
    """Test suite for GPK2 native format decoder and creator."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("GPK2")
        assert fmt is not None
        assert isinstance(fmt, Gpk2Format)
        assert fmt.tag == "GPK2"
        assert fmt.can_write is True
        assert get_native_format("GPK2/ARC") is fmt

    def test_probe_valid_and_invalid(self, tmp_path: Path) -> None:
        fmt = Gpk2Format()

        # Valid synthetic archive
        good = tmp_path / "valid.gpk2"
        good.write_bytes(_build_gpk2([("test.txt", b"hello")]))
        with BinaryReader.open_file(good) as reader:
            assert fmt.probe(reader) is True

        # Too short
        assert fmt.probe(BinaryReader(b"GPK2")) is False

        # Bad magic
        assert fmt.probe(BinaryReader(b"NOPE" + struct.pack("<I", 8) + b"\x00" * 160)) is False

        # index_offset overlaps header
        assert fmt.probe(BinaryReader(b"GPK2" + struct.pack("<I", 4) + b"\x00" * 160)) is False

        # index_offset past EOF
        assert fmt.probe(BinaryReader(b"GPK2" + struct.pack("<I", 9999))) is False

        # Zero / negative / oversized count
        assert fmt.probe(BinaryReader(b"GPK2" + struct.pack("<Ii", 8, 0))) is False
        assert fmt.probe(BinaryReader(b"GPK2" + struct.pack("<Ii", 8, -1))) is False
        assert fmt.probe(BinaryReader(b"GPK2" + struct.pack("<Ii", 8, 0x40000))) is False

        # Truncated index table
        assert fmt.probe(BinaryReader(b"GPK2" + struct.pack("<Ii", 8, 2) + b"\x00" * 0x88)) is False

    def test_read_synthetic_cp932_and_empty_entry(self, tmp_path: Path) -> None:
        payload = b"GPK2 payload bytes\r\n"
        arc_path = tmp_path / "sample.gpk2"
        arc_path.write_bytes(
            _build_gpk2(
                [
                    ("スクリプト.txt", payload),
                    ("empty.bin", b""),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "GPK2"
            entries = arc.entries()
            assert len(entries) == 2
            assert entries[0].name == "スクリプト.txt"
            assert entries[0].size == len(payload)
            assert entries[0].type == "script"
            assert entries[1].name == "empty.bin"
            assert entries[1].size == 0
            assert arc.read("スクリプト.txt") == payload
            assert arc.read("empty.bin") == b""

    def test_create_and_read_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        txt_data = b"Hello from GarEx GPK2 writer!\n"
        bin_data = bytes(range(256))
        (src_dir / "readme.txt").write_bytes(txt_data)
        (src_dir / "title.png").write_bytes(bin_data)

        arc_path = tmp_path / "created.gpk2"
        with garex.create_archive(
            arc_path,
            ["readme.txt", "title.png"],
            base_dir=src_dir,
            format="GPK2",
            backend="native",
        ) as created:
            assert created.format == "GPK2"
            assert len(created) == 2

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "GPK2"
            assert len(arc) == 2
            assert arc.read("readme.txt") == txt_data
            assert (
                hashlib.sha256(arc.read("title.png")).hexdigest()
                == hashlib.sha256(bin_data).hexdigest()
            )

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        long_name = "a" * 0x81 + ".txt"
        (src_dir / long_name).write_bytes(b"data")

        fmt = Gpk2Format()
        with pytest.raises(ValueError):
            with open(tmp_path / "empty.gpk2", "wb") as out:
                fmt.create(out, [], base_dir=src_dir)

        with pytest.raises(ValueError):
            with open(tmp_path / "long.gpk2", "wb") as out:
                fmt.create(out, [long_name], base_dir=src_dir)

    def test_corrupt_archives_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = Gpk2Format()
        dummy = tmp_path / "dummy.gpk2"

        # Truncated header
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(BinaryReader(b"GPK2"), dummy)

        # Bad magic
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(BinaryReader(b"XXXX" + struct.pack("<I", 8)), dummy)

        # index_offset out of bounds
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(BinaryReader(b"GPK2" + struct.pack("<I", 1024)), dummy)

        # index_offset overlaps header
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(BinaryReader(b"GPK2" + struct.pack("<I", 4) + b"\x00" * 16), dummy)

        # Invalid count
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(BinaryReader(b"GPK2" + struct.pack("<Ii", 8, 0)), dummy)

        # Truncated index table
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(BinaryReader(b"GPK2" + struct.pack("<Ii", 8, 2) + b"\x00" * 0x88), dummy)

        # Entry payload out of bounds
        bad_entry = b"GPK2" + struct.pack("<Ii", 8, 1) + struct.pack("<II", 200, 50) + b"a" + b"\x00" * 0x7F
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(BinaryReader(bad_entry), dummy)

        # Entry payload overlaps header
        overlap_entry = b"GPK2" + struct.pack("<Ii", 8, 1) + struct.pack("<II", 2, 4) + b"a" + b"\x00" * 0x7F
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(BinaryReader(overlap_entry), dummy)

    @pytest.mark.bridge
    def test_bridge_parity(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        data = b"GPK2 bridge parity payload\r\n" + bytes(range(64))
        (src_dir / "voice.wav").write_bytes(data)

        arc_path = tmp_path / "parity.gpk2"
        with garex.create_archive(
            arc_path,
            ["voice.wav"],
            base_dir=src_dir,
            format="GPK2",
            backend="native",
        ):
            pass

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "GPK2"
            assert len(bridge_arc) == 1
            assert bridge_arc.read("voice.wav") == data
