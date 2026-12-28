"""Integration and unit tests for pure-Python Liar-soft LWG (.lwg) archive format."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError, UnsupportedFormatError

MAGIC = 0x0001474C  # b"LG\x01\x00"
HEADER_SIZE = 24
MAX_LWG_ENTRIES = 0x40000


def _build_lwg(
    entries: list[tuple[str, bytes, int, int, int]],
    *,
    height: int = 600,
    width: int = 800,
    signature: int = MAGIC,
    count_override: int | None = None,
    dir_size_override: int | None = None,
    data_size_override: int | None = None,
) -> bytes:
    """Construct a synthetic Liar-soft LWG archive.

    Each item in ``entries`` is ``(name, payload, pos_x, pos_y, bpp)``.
    """
    dir_buf = bytearray()
    data_buf = bytearray()

    for name, payload, pos_x, pos_y, bpp in entries:
        name_bytes = name.encode("cp932")
        rel_offset = len(data_buf)
        dir_buf.extend(struct.pack("<iiBII", pos_x, pos_y, bpp, rel_offset, len(payload)))
        dir_buf.append(len(name_bytes))
        dir_buf.extend(name_bytes)
        data_buf.extend(payload)

    count = len(entries) if count_override is None else count_override
    dir_size = len(dir_buf) if dir_size_override is None else dir_size_override
    data_size = len(data_buf) if data_size_override is None else data_size_override

    header = struct.pack("<IIIiII", signature, height, width, count, 0, dir_size)
    return header + bytes(dir_buf) + struct.pack("<I", data_size) + bytes(data_buf)


class TestNativeLiarLwg:
    """Test suite for Liar-soft LWG native archive format."""

    def test_format_registration_and_metadata(self) -> None:
        fmt = get_native_format("LWG")
        assert fmt is not None
        assert fmt.tag == "LWG"
        assert fmt.description == "Liar-soft LWG image archive"
        assert fmt.extensions == ("lwg",)
        assert fmt.aliases == ()
        assert fmt.kind == "archive"
        assert fmt.can_write is True

    def test_probe_valid_and_invalid(self, tmp_path: Path) -> None:
        fmt = get_native_format("LWG")
        assert fmt is not None

        valid_bytes = _build_lwg([("bg01", b"WCG-DATA-01", 10, 20, 32)])
        valid_path = tmp_path / "valid.lwg"
        valid_path.write_bytes(valid_bytes)
        with BinaryReader.open_file(valid_path) as reader:
            assert fmt.probe(reader) is True
        with BinaryReader(valid_bytes) as reader:
            assert fmt.probe(reader) is True

        # Wrong signature
        wrong_sig = _build_lwg([("bg01", b"abc", 0, 0, 24)], signature=0xDEADBEEF)
        with BinaryReader(wrong_sig) as reader:
            assert fmt.probe(reader) is False

        # Truncated header
        with BinaryReader(b"LG\x01\x00" + b"\x00" * 8) as reader:
            assert fmt.probe(reader) is False

        # Zero / negative / huge count
        for bad_count in (0, -1, MAX_LWG_ENTRIES):
            bad = _build_lwg([("bg01", b"abc", 0, 0, 24)], count_override=bad_count)
            with BinaryReader(bad) as reader:
                assert fmt.probe(reader) is False

        # Random bytes
        with BinaryReader(bytes((i * 37) % 256 for i in range(128))) as reader:
            assert fmt.probe(reader) is False

    def test_synthetic_open_list_read(self, tmp_path: Path) -> None:
        p0 = b"\x00WCG0" + bytes(range(16))
        p1 = b"\x00WCG1" + bytes(range(32))

        arc_path = tmp_path / "sample.lwg"
        arc_path.write_bytes(
            _build_lwg(
                [
                    ("layer_a", p0, 12, 34, 32),
                    ("empty_layer", b"", 0, 0, 24),
                    ("layer_b", p1, -5, 100, 24),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "LWG"
            entries = arc.entries()
            assert [e.name for e in entries] == ["layer_a.wcg", "layer_b.wcg"]
            assert all(e.type == "image" for e in entries)
            assert all(e.packed_size is None for e in entries)
            assert arc.read("layer_a.wcg") == p0
            assert arc.read("layer_b.wcg") == p1

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = get_native_format("LWG")
        assert fmt is not None

        # Truncated file
        trunc = tmp_path / "trunc.lwg"
        trunc.write_bytes(b"LG\x01\x00\x00\x00")
        with BinaryReader.open_file(trunc) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc)

        # Invalid signature
        bad_sig = tmp_path / "bad_sig.lwg"
        bad_sig.write_bytes(_build_lwg([("a", b"1234", 0, 0, 24)], signature=0x12345678))
        with BinaryReader.open_file(bad_sig) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_sig)

        # dir_size extends past EOF
        bad_dir = tmp_path / "bad_dir.lwg"
        bad_dir.write_bytes(_build_lwg([("a", b"1234", 0, 0, 24)], dir_size_override=0x1000))
        with BinaryReader.open_file(bad_dir) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_dir)

        # Entry name overruns dir_size
        short_dir = tmp_path / "short_dir.lwg"
        short_dir.write_bytes(_build_lwg([("long_name", b"1234", 0, 0, 24)], dir_size_override=10))
        with BinaryReader.open_file(short_dir) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short_dir)

        # data_size extends past EOF
        bad_data = tmp_path / "bad_data.lwg"
        bad_data.write_bytes(_build_lwg([("a", b"1234", 0, 0, 24)], data_size_override=0x2000))
        with BinaryReader.open_file(bad_data) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_data)

        # Only zero-sized entry -> no valid entries
        only_empty = tmp_path / "only_empty.lwg"
        only_empty.write_bytes(_build_lwg([("empty", b"", 0, 0, 24)]))
        with BinaryReader.open_file(only_empty) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, only_empty)

    def test_create_and_read_roundtrip_sha256(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        f0 = b"WCG-FRAME-0-" + bytes(range(64))
        f1 = b"WCG-FRAME-1-" + bytes((i * 19) % 256 for i in range(96))
        (src_dir / "bg.wcg").write_bytes(f0)
        (src_dir / "fg.wcg").write_bytes(f1)

        arc_path = tmp_path / "roundtrip.lwg"
        with garex.create_archive(
            arc_path,
            ["bg.wcg", "fg.wcg"],
            base_dir=src_dir,
            format="LWG",
            backend="native",
        ) as created:
            assert created.format == "LWG"
            assert len(created) == 2

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "LWG"
            entries = arc.entries()
            assert [e.name for e in entries] == ["bg.wcg", "fg.wcg"]
            assert (
                hashlib.sha256(arc.read("bg.wcg")).hexdigest()
                == hashlib.sha256(f0).hexdigest()
            )
            assert (
                hashlib.sha256(arc.read("fg.wcg")).hexdigest()
                == hashlib.sha256(f1).hexdigest()
            )

    def test_create_rejects_empty_file_list(self, tmp_path: Path) -> None:
        fmt = get_native_format("LWG")
        assert fmt is not None

        with pytest.raises(ValueError):
            with open(tmp_path / "empty.lwg", "wb") as out:
                fmt.create(out, [], base_dir=tmp_path)

    @pytest.mark.bridge
    def test_bridge_parity(self, tmp_path: Path) -> None:
        f0 = b"WCG-BRIDGE-0-" + bytes(range(32))
        f1 = b"WCG-BRIDGE-1-" + bytes((i * 13) % 256 for i in range(48))
        arc_path = tmp_path / "parity.lwg"
        arc_path.write_bytes(_build_lwg([("img0", f0, 0, 0, 32), ("img1", f1, 8, 16, 24)]))

        try:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert bridge_arc.format == "LWG"
                entries = bridge_arc.entries()
                assert [e.name for e in entries] == ["img0.wcg", "img1.wcg"]
                assert (
                    hashlib.sha256(bridge_arc.read("img0.wcg")).hexdigest()
                    == hashlib.sha256(f0).hexdigest()
                )
                assert (
                    hashlib.sha256(bridge_arc.read("img1.wcg")).hexdigest()
                    == hashlib.sha256(f1).hexdigest()
                )
        except UnsupportedFormatError:
            pytest.skip("GARbro bridge does not support LWG in this environment")
