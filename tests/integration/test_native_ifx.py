"""Tests for Native IFX (Winters resource archive) format decoder and creator."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError, UnsupportedFormatError

IFX_SIGNATURE = 0x00000065
IFX_INDEX_OFFSET = 0x20
IFX_INDEX_END = 0x10000
IFX_ENTRY_SIZE = 0x10
IFX_MAX_ENTRIES = (IFX_INDEX_END - IFX_INDEX_OFFSET) // IFX_ENTRY_SIZE


def _build_ifx(slots: list[tuple[int, bytes]]) -> bytes:
    """Build a synthetic Winters IFX archive with explicit slot indices."""
    header = bytearray(IFX_INDEX_END)
    struct.pack_into("<I", header, 0, IFX_SIGNATURE)
    body = bytearray()
    cur_offset = IFX_INDEX_END

    for slot_index, payload in slots:
        assert 0 <= slot_index < IFX_MAX_ENTRIES
        entry_off = IFX_INDEX_OFFSET + slot_index * IFX_ENTRY_SIZE
        entry_id = slot_index + 1
        struct.pack_into("<HHIII", header, entry_off, entry_id, 0, cur_offset, len(payload), 0)
        body += payload
        cur_offset += len(payload)

    return bytes(header) + bytes(body)


def test_ifx_registered_and_aliases() -> None:
    """Verify IFX is registered with canonical tag, write support, and WINTERS/IFX alias."""
    fmt = get_native_format("IFX")
    assert fmt is not None
    assert fmt.tag == "IFX"
    assert fmt.can_write is True
    assert ".ifx" in fmt.extensions
    assert get_native_format("WINTERS/IFX") is fmt


def test_ifx_open_list_read_sparse_slots(tmp_path: Path) -> None:
    """Verify sparse index slots skip zero-ID entries and preserve slot numbering."""
    payload_a = b"ALPHA_DATA" * 10
    payload_b = b"BETA_PAYLOAD_1234" * 8
    payload_c = b""

    arc_path = tmp_path / "sample.ifx"
    arc_path.write_bytes(_build_ifx([(0, payload_a), (3, payload_b), (12, payload_c)]))

    with garex.open_archive(arc_path, backend="native") as arc:
        assert arc.format == "IFX"
        assert len(arc) == 3
        e0, e1, e2 = arc.entries()

        assert e0.name == "sample#00000"
        assert e0.offset == IFX_INDEX_END
        assert e0.size == len(payload_a)
        assert arc.read("sample#00000") == payload_a

        assert e1.name == "sample#00003"
        assert e1.size == len(payload_b)
        assert arc.read("sample#00003") == payload_b

        assert e2.name == "sample#00012"
        assert e2.size == 0
        assert arc.read("sample#00012") == b""


def test_ifx_create_and_roundtrip(tmp_path: Path) -> None:
    """Verify write-enabled IFX creation and full round-trip read."""
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    data1 = b"Winters IFX payload one\n" * 16
    data2 = bytes(range(256))
    data3 = b"\x00\x01\x02\x03" * 32

    (src_dir / "a.bin").write_bytes(data1)
    (src_dir / "b.bin").write_bytes(data2)
    (src_dir / "c.bin").write_bytes(data3)

    arc_path = tmp_path / "created.ifx"
    fmt = get_native_format("IFX")
    assert fmt is not None
    with open(arc_path, "wb") as f:
        fmt.create(f, ["a.bin", "b.bin", "c.bin"], base_dir=src_dir)

    assert arc_path.stat().st_size == IFX_INDEX_END + len(data1) + len(data2) + len(data3)

    with garex.open_archive(arc_path, backend="native") as arc:
        assert arc.format == "IFX"
        assert len(arc) == 3
        assert arc.read("created#00000") == data1
        assert arc.read("created#00001") == data2
        assert arc.read("created#00002") == data3


def test_ifx_create_invalid_counts_raise(tmp_path: Path) -> None:
    """Verify create() rejects empty file list or > 4094 entries."""
    fmt = get_native_format("IFX")
    assert fmt is not None
    arc_path = tmp_path / "invalid.ifx"

    with open(arc_path, "wb") as f:
        with pytest.raises(ValueError):
            fmt.create(f, [], base_dir=tmp_path)

    with open(arc_path, "wb") as f:
        with pytest.raises(ValueError):
            fmt.create(f, [f"f{i}.bin" for i in range(IFX_MAX_ENTRIES + 1)], base_dir=tmp_path)


def test_ifx_probe_rejects_bad_ext_magic_size_and_empty_index(tmp_path: Path) -> None:
    """Verify tight probe() checks .ifx extension, magic 0x65, size > 0x10000, and entries."""
    native = NativeBackend()
    valid_bytes = _build_ifx([(0, b"hello")])

    wrong_ext = tmp_path / "sample.bin"
    wrong_ext.write_bytes(valid_bytes)
    assert native.probe(wrong_ext) is None

    bad_magic = tmp_path / "bad_magic.ifx"
    raw_bad = bytearray(valid_bytes)
    struct.pack_into("<I", raw_bad, 0, 0x00000066)
    bad_magic.write_bytes(bytes(raw_bad))
    assert native.probe(bad_magic) is None
    with pytest.raises(UnsupportedFormatError):
        garex.open_archive(bad_magic, backend="native")

    exact_min = tmp_path / "too_small.ifx"
    exact_min.write_bytes(valid_bytes[:IFX_INDEX_END])
    assert native.probe(exact_min) is None

    empty_index = tmp_path / "empty_index.ifx"
    header_only = bytearray(IFX_INDEX_END + 64)
    struct.pack_into("<I", header_only, 0, IFX_SIGNATURE)
    empty_index.write_bytes(bytes(header_only))
    assert native.probe(empty_index) is None

    random_bytes = tmp_path / "random.ifx"
    random_bytes.write_bytes(bytes((i * 73 + 19) & 0xFF for i in range(IFX_INDEX_END + 128)))
    assert native.probe(random_bytes) is None


def test_ifx_corrupt_bounds_and_overlap_raise(tmp_path: Path) -> None:
    """Verify out-of-bounds offset/size and header-overlapping entries raise CorruptArchiveError."""
    fmt = get_native_format("IFX")
    assert fmt is not None

    # Out-of-bounds size
    raw_oob = bytearray(_build_ifx([(0, b"ok" * 8)]))
    struct.pack_into("<I", raw_oob, IFX_INDEX_OFFSET + 8, 999_999)
    oob_path = tmp_path / "oob.ifx"
    oob_path.write_bytes(bytes(raw_oob))
    assert NativeBackend().probe(oob_path) is None
    with BinaryReader.open_file(oob_path) as reader:
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(reader, oob_path)

    # Non-empty entry overlapping index region
    raw_overlap = bytearray(_build_ifx([(0, b"ok" * 8)]))
    struct.pack_into("<I", raw_overlap, IFX_INDEX_OFFSET + 4, 0x100)
    overlap_path = tmp_path / "overlap.ifx"
    overlap_path.write_bytes(bytes(raw_overlap))
    assert NativeBackend().probe(overlap_path) is None
    with BinaryReader.open_file(overlap_path) as reader:
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(reader, overlap_path)


def test_ifx_read_entry_negative_or_oob_raises(tmp_path: Path) -> None:
    """Verify read_entry() strictly rejects negative or out-of-bounds Entry fields."""
    from garex.models import Entry

    fmt = get_native_format("IFX")
    assert fmt is not None
    arc_path = tmp_path / "valid.ifx"
    arc_path.write_bytes(_build_ifx([(0, b"payload")]))

    with BinaryReader.open_file(arc_path) as reader:
        with pytest.raises(CorruptArchiveError):
            fmt.read_entry(reader, Entry(name="neg", size=-1, offset=IFX_INDEX_END))
        with pytest.raises(CorruptArchiveError):
            fmt.read_entry(reader, Entry(name="oob", size=100, offset=IFX_INDEX_END))


@pytest.mark.bridge
def test_ifx_bridge_differential(tmp_path: Path) -> None:
    """Optional differential parity check against GARbro BridgeBackend."""
    from garex.backends.bridge import BridgeBackend
    from tools.difftest import difftest_archive

    arc_path = tmp_path / "diff_ifx.ifx"
    arc_path.write_bytes(
        _build_ifx(
            [
                (0, b"Winters IFX differential payload 1\n" * 4),
                (2, b"Winters IFX differential payload 2\n" * 6),
            ]
        )
    )

    bridge = BridgeBackend()
    b_info, _ = bridge.list_entries(arc_path)
    assert b_info.format == "IFX"
    assert difftest_archive(arc_path, format_tag="IFX") is True
