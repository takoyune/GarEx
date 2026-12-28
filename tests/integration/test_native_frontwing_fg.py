"""Integration and unit tests for pure-Python FrontWing FG (.fg) archive format."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError, UnsupportedFormatError

MAGIC = b"FWGI"
ENTRY_STRIDE = 0x1AC
NAME_FIELD_LEN = 0x104


def _make_bmp(width: int = 2, height: int = 2, bgr: tuple[int, int, int] = (0x10, 0x20, 0x30)) -> bytes:
    """Build a minimal valid 24-bit uncompressed BMP payload."""
    row_raw = bytes(bgr) * width
    pad = (4 - (len(row_raw) % 4)) % 4
    pixel_data = (row_raw + b"\x00" * pad) * height
    pixel_offset = 14 + 40
    file_size = pixel_offset + len(pixel_data)
    file_header = struct.pack("<2sIHHI", b"BM", file_size, 0, 0, pixel_offset)
    dib_header = struct.pack(
        "<IiiHHIIiiII",
        40,
        width,
        height,
        1,
        24,
        0,
        len(pixel_data),
        2835,
        2835,
        0,
        0,
    )
    return file_header + dib_header + pixel_data


def _build_fg(
    entries: list[tuple[str, bytes, int, int, int, int]],
    *,
    signature: bytes = MAGIC,
    marker_override: int | None = None,
    offset_override: int | None = None,
    size_override: int | None = None,
    trailing: bytes = b"",
) -> bytes:
    """Construct a synthetic FrontWing FG multi-layer image archive.

    Each item in ``entries`` is ``(name, payload, offset_x, offset_y, width, height)``.
    Offsets stored in the directory are relative to byte 4 (right after ``FWGI``).
    """
    dir_size = len(entries) * ENTRY_STRIDE
    data_buf = bytearray()
    dir_buf = bytearray()

    for i, (name, payload, off_x, off_y, width, height) in enumerate(entries):
        rec = bytearray(ENTRY_STRIDE)
        marker = 1 if marker_override is None or i > 0 else marker_override
        struct.pack_into("<i", rec, 0x00, marker)
        struct.pack_into("<i", rec, 0x08, off_x)
        struct.pack_into("<i", rec, 0x0C, off_y)
        struct.pack_into("<I", rec, 0x18, width)
        struct.pack_into("<I", rec, 0x1C, height)

        name_bytes = name.encode("cp932")[:NAME_FIELD_LEN]
        rec[0x20 : 0x20 + len(name_bytes)] = name_bytes

        rel_offset = dir_size + len(data_buf)
        if offset_override is not None and i == 0:
            rel_offset = offset_override
        entry_size = len(payload)
        if size_override is not None and i == 0:
            entry_size = size_override

        struct.pack_into("<II", rec, 0x124, rel_offset, entry_size)
        dir_buf.extend(rec)
        data_buf.extend(payload)

    return signature + bytes(dir_buf) + bytes(data_buf) + trailing


class TestNativeFrontWingFg:
    """Test suite for FrontWing FG native archive format."""

    def test_format_registration_and_metadata(self) -> None:
        fmt = get_native_format("FG")
        assert fmt is not None
        assert fmt.tag == "FG"
        assert fmt.description == "FrontWing multi-layer image"
        assert fmt.extensions == ("fg",)
        assert fmt.aliases == ()
        assert fmt.kind == "archive"
        assert fmt.can_write is False

    def test_probe_valid_and_invalid(self, tmp_path: Path) -> None:
        fmt = get_native_format("FG")
        assert fmt is not None

        bmp0 = _make_bmp(2, 2, (0xAA, 0xBB, 0xCC))
        valid_bytes = _build_fg([(r"C:\work\layer0.bmp", bmp0, 0, 0, 2, 2)])
        valid_path = tmp_path / "valid.fg"
        valid_path.write_bytes(valid_bytes)
        with BinaryReader.open_file(valid_path) as reader:
            assert fmt.probe(reader) is True
        with BinaryReader(valid_bytes) as reader:
            assert fmt.probe(reader) is True

        # Wrong signature
        wrong_sig = _build_fg([("layer0.bmp", bmp0, 0, 0, 2, 2)], signature=b"NOPE")
        with BinaryReader(wrong_sig) as reader:
            assert fmt.probe(reader) is False

        # Truncated file
        with BinaryReader(b"FWG") as reader:
            assert fmt.probe(reader) is False
        with BinaryReader(b"FWGI") as reader:
            assert fmt.probe(reader) is False

        # Zero marker -> no entries
        no_entries = _build_fg([("layer0.bmp", bmp0, 0, 0, 2, 2)], marker_override=0)
        with BinaryReader(no_entries) as reader:
            assert fmt.probe(reader) is False

        # Out-of-bounds entry size
        oob = _build_fg([("layer0.bmp", bmp0, 0, 0, 2, 2)], size_override=len(bmp0) + 100)
        with BinaryReader(oob) as reader:
            assert fmt.probe(reader) is False

        # Random bytes
        with BinaryReader(bytes((i * 41) % 256 for i in range(512))) as reader:
            assert fmt.probe(reader) is False

    def test_synthetic_open_list_read(self, tmp_path: Path) -> None:
        bmp0 = _make_bmp(2, 2, (0x11, 0x22, 0x33))
        bmp1 = _make_bmp(4, 2, (0x44, 0x55, 0x66))

        arc_path = tmp_path / "layers.fg"
        arc_path.write_bytes(
            _build_fg(
                [
                    (r"C:\art\bg_base.bmp", bmp0, 0, 0, 2, 2),
                    ("sub/overlay_表情.bmp", bmp1, -12, 34, 4, 2),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "FG"
            entries = arc.entries()
            assert [e.name for e in entries] == ["bg_base.bmp", "overlay_表情.bmp"]
            assert all(e.type == "image" for e in entries)
            assert all(e.packed_size is None for e in entries)
            assert entries[0].offset == 4 + 2 * ENTRY_STRIDE
            assert entries[1].offset == 4 + 2 * ENTRY_STRIDE + len(bmp0)
            assert arc.read("bg_base.bmp") == bmp0
            assert arc.read("overlay_表情.bmp") == bmp1

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = get_native_format("FG")
        assert fmt is not None
        bmp0 = _make_bmp()

        # Truncated signature
        trunc = tmp_path / "trunc.fg"
        trunc.write_bytes(b"FW")
        with BinaryReader.open_file(trunc) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc)

        # Invalid signature
        bad_sig = tmp_path / "bad_sig.fg"
        bad_sig.write_bytes(_build_fg([("a.bmp", bmp0, 0, 0, 2, 2)], signature=b"BAD!"))
        with BinaryReader.open_file(bad_sig) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_sig)

        # Marker != 1 at first entry -> zero entries
        bad_marker = tmp_path / "bad_marker.fg"
        bad_marker.write_bytes(_build_fg([("a.bmp", bmp0, 0, 0, 2, 2)], marker_override=0))
        with BinaryReader.open_file(bad_marker) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_marker)

        # Truncated entry record (marker == 1, record shorter than 0x1AC)
        trunc_rec = tmp_path / "trunc_rec.fg"
        trunc_rec.write_bytes(MAGIC + struct.pack("<i", 1) + b"\x00" * 32)
        with BinaryReader.open_file(trunc_rec) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_rec)

        # Offset beyond EOF
        bad_off = tmp_path / "bad_off.fg"
        bad_off.write_bytes(_build_fg([("a.bmp", bmp0, 0, 0, 2, 2)], offset_override=0x10000))
        with BinaryReader.open_file(bad_off) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_off)

        # Size extends beyond EOF
        bad_size = tmp_path / "bad_size.fg"
        bad_size.write_bytes(_build_fg([("a.bmp", bmp0, 0, 0, 2, 2)], size_override=len(bmp0) + 1))
        with BinaryReader.open_file(bad_size) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_size)

        # Empty entry name
        empty_name = tmp_path / "empty_name.fg"
        empty_name.write_bytes(_build_fg([("", bmp0, 0, 0, 2, 2)]))
        with BinaryReader.open_file(empty_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name)

    def test_stateless_reader_cache_isolation(self, tmp_path: Path) -> None:
        fmt = get_native_format("FG")
        assert fmt is not None
        bmp0 = _make_bmp(2, 2, (1, 2, 3))
        bmp1 = _make_bmp(3, 2, (4, 5, 6))

        p0 = tmp_path / "one.fg"
        p1 = tmp_path / "two.fg"
        p0.write_bytes(_build_fg([("first.bmp", bmp0, 5, 6, 2, 2)]))
        p1.write_bytes(_build_fg([("second.bmp", bmp1, 7, 8, 3, 2)]))

        with BinaryReader.open_file(p0) as r0, BinaryReader.open_file(p1) as r1:
            _, e0 = fmt.list_entries(r0, p0)
            _, e1 = fmt.list_entries(r1, p1)
            assert fmt.read_entry(r0, e0[0]) == bmp0
            assert fmt.read_entry(r1, e1[0]) == bmp1

    def test_read_entry_negative_or_oob_rejected(self) -> None:
        fmt = get_native_format("FG")
        assert fmt is not None
        from garex.models import Entry

        with BinaryReader(MAGIC + b"\x00" * 16) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, Entry(name="a.bmp", size=-1, offset=4))
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, Entry(name="a.bmp", size=100, offset=4))

    @pytest.mark.bridge
    def test_bridge_parity(self, tmp_path: Path) -> None:
        bmp0 = _make_bmp(2, 2, (0x10, 0x20, 0x30))
        bmp1 = _make_bmp(2, 2, (0x70, 0x80, 0x90))
        arc_path = tmp_path / "parity.fg"
        arc_path.write_bytes(
            _build_fg(
                [
                    ("layer0.bmp", bmp0, 0, 0, 2, 2),
                    ("layer1.bmp", bmp1, 10, 20, 2, 2),
                ]
            )
        )

        try:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert bridge_arc.format == "FG"
                entries = bridge_arc.entries()
                assert [e.name for e in entries] == ["layer0.bmp", "layer1.bmp"]
                assert (
                    hashlib.sha256(bridge_arc.read("layer0.bmp")).hexdigest()
                    == hashlib.sha256(bmp0).hexdigest()
                )
                assert (
                    hashlib.sha256(bridge_arc.read("layer1.bmp")).hexdigest()
                    == hashlib.sha256(bmp1).hexdigest()
                )
        except UnsupportedFormatError:
            pytest.skip("GARbro bridge does not support FG in this environment")
