"""Tests for Native IFP (Winters resource archive) format decoder and creator."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError, UnsupportedFormatError
from garex.models import Entry

IFP_MAGIC = b"IAGS_IFP_01     "
IFP_VERSION = 1
IFP_HEADER_SIZE = 0x20
IFP_ENTRY_SIZE = 0x10


def _build_ifp(
    slots: list[tuple[int, bytes, int, bytes]],
    *,
    version: int = IFP_VERSION,
) -> bytes:
    """Build a synthetic Winters IFP archive.

    Each slot tuple is ``(entry_type, payload, mask_type, mask_payload)``.
    """
    count = len(slots)
    table_field = (count + 1) * IFP_ENTRY_SIZE
    index_end = IFP_HEADER_SIZE + count * IFP_ENTRY_SIZE

    header = bytearray(IFP_HEADER_SIZE)
    header[0:16] = IFP_MAGIC
    struct.pack_into("<IIII", header, 0x10, version, 0, table_field, 0)

    index = bytearray(count * IFP_ENTRY_SIZE)
    body = bytearray()
    cur_offset = index_end

    for i, (entry_type, payload, mask_type, mask_payload) in enumerate(slots):
        entry_off = i * IFP_ENTRY_SIZE
        struct.pack_into(
            "<HHIII",
            index,
            entry_off,
            entry_type,
            mask_type,
            cur_offset,
            len(payload),
            len(mask_payload),
        )
        body += payload
        cur_offset += len(payload)
        if mask_type == 0x0B and mask_payload:
            body += mask_payload
            cur_offset += len(mask_payload)

    return bytes(header) + bytes(index) + bytes(body)


def test_ifp_registered_and_aliases() -> None:
    """Verify IFP is registered with canonical tag, write support, and WINTERS/IFP alias."""
    fmt = get_native_format("IFP")
    assert fmt is not None
    assert fmt.tag == "IFP"
    assert fmt.can_write is True
    assert ".ifp" in fmt.extensions
    assert get_native_format("WINTERS/IFP") is fmt


def test_ifp_open_list_read_all_types_and_masks(tmp_path: Path) -> None:
    """Verify type mapping (BMP/PNG/JPEG/script/other), zero-type skip, and mask entries."""
    bmp_data = b"BM" + b"\x00" * 18
    mask_data = b"BM" + b"\xFF" * 14
    png_data = b"\x89PNG\r\n\x1a\n" + b"PNGDATA"
    jpg_data = b"\xFF\xD8\xFF\xE0" + b"JPGDATA"
    script_data = b"SCRIPT_BODY_1234"
    other_data = b"OTHER_BINARY"

    arc_path = tmp_path / "sample.ifp"
    arc_path.write_bytes(
        _build_ifp(
            [
                (0x00, b"", 0x00, b""),
                (0x0B, bmp_data, 0x0B, mask_data),
                (0x0C, png_data, 0x00, b""),
                (0x0D, jpg_data, 0x00, b""),
                (0x15, script_data, 0x00, b""),
                (0x01, other_data, 0x00, b""),
            ]
        )
    )

    with garex.open_archive(arc_path, backend="native") as arc:
        assert arc.format == "IFP"
        entries = arc.entries()
        assert len(entries) == 6

        assert entries[0].name == "sample#00001.bmp"
        assert entries[0].type == "image"
        assert arc.read("sample#00001.bmp") == bmp_data

        assert entries[1].name == "sample#00001M.bmp"
        assert entries[1].type == "image"
        assert entries[1].offset == entries[0].offset + entries[0].size
        assert entries[1].size == len(mask_data)
        assert arc.read("sample#00001M.bmp") == mask_data

        assert entries[2].name == "sample#00002.png"
        assert entries[2].type == "image"
        assert arc.read("sample#00002.png") == png_data

        assert entries[3].name == "sample#00003.jpg"
        assert entries[3].type == "image"
        assert arc.read("sample#00003.jpg") == jpg_data

        assert entries[4].name == "sample#00004"
        assert entries[4].type == "script"
        assert arc.read("sample#00004") == script_data

        assert entries[5].name == "sample#00005"
        assert entries[5].type == "unknown"
        assert arc.read("sample#00005") == other_data


def test_ifp_create_and_roundtrip(tmp_path: Path) -> None:
    """Verify write-enabled IFP creation and full round-trip read."""
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    bmp_bytes = b"BM" + b"\x11" * 30
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x22" * 24
    jpg_bytes = b"\xFF\xD8\xFF\xE0" + b"\x33" * 20
    bin_bytes = bytes(range(64))

    (src_dir / "a.bmp").write_bytes(bmp_bytes)
    (src_dir / "b.png").write_bytes(png_bytes)
    (src_dir / "c.jpeg").write_bytes(jpg_bytes)
    (src_dir / "d.bin").write_bytes(bin_bytes)

    arc_path = tmp_path / "created.ifp"
    fmt = get_native_format("IFP")
    assert fmt is not None
    with open(arc_path, "wb") as f:
        fmt.create(f, ["a.bmp", "b.png", "c.jpeg", "d.bin"], base_dir=src_dir)

    expected_size = (
        IFP_HEADER_SIZE
        + 4 * IFP_ENTRY_SIZE
        + len(bmp_bytes)
        + len(png_bytes)
        + len(jpg_bytes)
        + len(bin_bytes)
    )
    assert arc_path.stat().st_size == expected_size

    with garex.open_archive(arc_path, backend="native") as arc:
        assert arc.format == "IFP"
        assert len(arc) == 4
        assert arc.read("created#00000.bmp") == bmp_bytes
        assert arc.read("created#00001.png") == png_bytes
        assert arc.read("created#00002.jpg") == jpg_bytes
        assert arc.read("created#00003") == bin_bytes


def test_ifp_create_empty_raises(tmp_path: Path) -> None:
    """Verify create() rejects an empty file list."""
    fmt = get_native_format("IFP")
    assert fmt is not None
    arc_path = tmp_path / "empty.ifp"
    with open(arc_path, "wb") as f:
        with pytest.raises(ValueError):
            fmt.create(f, [], base_dir=tmp_path)


def test_ifp_probe_rejects_invalid_headers_and_empty_index(tmp_path: Path) -> None:
    """Verify tight probe() validates magic, version, count, and active entries."""
    native = NativeBackend()
    valid_bytes = _build_ifp([(0x0B, b"BM1234", 0, b"")])

    bad_magic = tmp_path / "bad_magic.ifp"
    bad_magic.write_bytes(b"IAGS_IFP_02     " + valid_bytes[16:])
    assert native.probe(bad_magic) is None
    with pytest.raises(UnsupportedFormatError):
        garex.open_archive(bad_magic, backend="native")

    bad_ver = tmp_path / "bad_ver.ifp"
    bad_ver.write_bytes(_build_ifp([(0x0B, b"BM1234", 0, b"")], version=2))
    assert native.probe(bad_ver) is None

    too_small = tmp_path / "too_small.ifp"
    too_small.write_bytes(valid_bytes[: IFP_HEADER_SIZE - 1])
    assert native.probe(too_small) is None

    zero_count = tmp_path / "zero_count.ifp"
    hdr = bytearray(valid_bytes)
    struct.pack_into("<I", hdr, 0x18, 0x10)  # 0x10 / 0x10 - 1 == 0
    zero_count.write_bytes(bytes(hdr))
    assert native.probe(zero_count) is None

    all_zero_types = tmp_path / "empty_dir.ifp"
    all_zero_types.write_bytes(_build_ifp([(0x00, b"", 0, b"")]))
    assert native.probe(all_zero_types) is None

    truncated_index = tmp_path / "trunc_idx.ifp"
    trunc_hdr = bytearray(IFP_HEADER_SIZE + 8)
    trunc_hdr[0:16] = IFP_MAGIC
    struct.pack_into("<IIII", trunc_hdr, 0x10, 1, 0, 0x30, 0)  # count=2 -> needs 0x40 bytes
    truncated_index.write_bytes(bytes(trunc_hdr))
    assert native.probe(truncated_index) is None


def test_ifp_corrupt_bounds_overlap_and_mask_raise(tmp_path: Path) -> None:
    """Verify OOB entries, index overlap, and OOB mask entries raise CorruptArchiveError."""
    fmt = get_native_format("IFP")
    assert fmt is not None

    # Entry size out of bounds
    raw_oob = bytearray(_build_ifp([(0x0B, b"BM123456", 0, b"")]))
    struct.pack_into("<I", raw_oob, IFP_HEADER_SIZE + 8, 999_999)
    oob_path = tmp_path / "oob.ifp"
    oob_path.write_bytes(bytes(raw_oob))
    assert NativeBackend().probe(oob_path) is None
    with BinaryReader.open_file(oob_path) as reader:
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(reader, oob_path)

    # Non-empty entry overlapping index region
    raw_overlap = bytearray(_build_ifp([(0x0B, b"BM123456", 0, b"")]))
    struct.pack_into("<I", raw_overlap, IFP_HEADER_SIZE + 4, 0x10)
    overlap_path = tmp_path / "overlap.ifp"
    overlap_path.write_bytes(bytes(raw_overlap))
    assert NativeBackend().probe(overlap_path) is None
    with BinaryReader.open_file(overlap_path) as reader:
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(reader, overlap_path)

    # Mask entry out of bounds
    raw_mask_oob = bytearray(_build_ifp([(0x0B, b"BM123456", 0x0B, b"MASK")]))
    struct.pack_into("<I", raw_mask_oob, IFP_HEADER_SIZE + 12, 999_999)
    mask_oob_path = tmp_path / "mask_oob.ifp"
    mask_oob_path.write_bytes(bytes(raw_mask_oob))
    assert NativeBackend().probe(mask_oob_path) is None
    with BinaryReader.open_file(mask_oob_path) as reader:
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(reader, mask_oob_path)


def test_ifp_read_entry_negative_or_oob_raises(tmp_path: Path) -> None:
    """Verify read_entry() strictly rejects negative or out-of-bounds Entry fields."""
    fmt = get_native_format("IFP")
    assert fmt is not None
    arc_path = tmp_path / "valid.ifp"
    arc_path.write_bytes(_build_ifp([(0x0B, b"BMpayload", 0, b"")]))

    with BinaryReader.open_file(arc_path) as reader:
        with pytest.raises(CorruptArchiveError):
            fmt.read_entry(reader, Entry(name="neg", size=-1, offset=IFP_HEADER_SIZE + IFP_ENTRY_SIZE))
        with pytest.raises(CorruptArchiveError):
            fmt.read_entry(reader, Entry(name="oob", size=100, offset=IFP_HEADER_SIZE + IFP_ENTRY_SIZE))
        with pytest.raises(CorruptArchiveError):
            fmt.read_entry(reader, Entry(name="neg_off", size=4, offset=-1))


@pytest.mark.bridge
def test_ifp_bridge_differential(tmp_path: Path) -> None:
    """Optional differential parity check against GARbro BridgeBackend."""
    from garex.backends.bridge import BridgeBackend
    from tools.difftest import difftest_archive

    arc_path = tmp_path / "diff_ifp.ifp"
    arc_path.write_bytes(
        _build_ifp(
            [
                (0x0B, b"BM" + b"\x10" * 16, 0x0B, b"BM" + b"\x20" * 12),
                (0x0C, b"\x89PNG\r\n\x1a\n" + b"DIFFPNG", 0, b""),
                (0x15, b"Winters IFP script\n" * 4, 0, b""),
            ]
        )
    )

    bridge = BridgeBackend()
    b_info, _ = bridge.list_entries(arc_path)
    assert b_info.format == "IFP"
    assert difftest_archive(arc_path, format_tag="IFP") is True
