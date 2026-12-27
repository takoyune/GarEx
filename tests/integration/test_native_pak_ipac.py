"""Tests for Native PAK/IPAC (IPAC resource archive) format decoder."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError, UnsupportedFormatError

MAGIC = b"IPAC"
HEADER_SIZE = 8
ENTRY_SIZE = 0x2C


def _lzss_compress_okumura(
    data: bytes,
    *,
    frame_size: int = 0x1000,
    frame_init_pos: int = 0xFEE,
    frame_fill: int = 0,
) -> bytes:
    """Minimal Okumura 1989 LZSS encoder for synthetic test payloads."""
    frame = bytearray([frame_fill & 0xFF]) * frame_size
    mask = frame_size - 1
    pos = frame_init_pos & mask
    out = bytearray()
    i = 0
    n = len(data)

    while i < n:
        ctl_idx = len(out)
        out.append(0)
        ctl = 0
        for bit_idx in range(8):
            if i >= n:
                break
            best_len = 0
            best_off = 0
            # Search sliding window for a match of length 3..18
            max_match = min(18, n - i)
            if max_match >= 3:
                for cand in range(frame_size):
                    if frame[cand] != data[i]:
                        continue
                    length = 1
                    while length < max_match and frame[(cand + length) & mask] == data[i + length]:
                        length += 1
                    if length > best_len:
                        best_len = length
                        best_off = cand
                        if best_len == max_match:
                            break
            if best_len >= 3:
                lo = best_off & 0xFF
                hi = ((best_off >> 4) & 0xF0) | ((best_len - 3) & 0x0F)
                out.append(lo)
                out.append(hi)
                for _ in range(best_len):
                    b = data[i]
                    frame[pos] = b
                    pos = (pos + 1) & mask
                    i += 1
            else:
                ctl |= 1 << bit_idx
                b = data[i]
                out.append(b)
                frame[pos] = b
                pos = (pos + 1) & mask
                i += 1
        out[ctl_idx] = ctl
    return bytes(out)


def _pack_iel1(data: bytes) -> bytes:
    """Wrap LZSS-compressed bytes in an IEL1 header."""
    compressed = _lzss_compress_okumura(data)
    return b"IEL1" + struct.pack("<I", len(data)) + compressed


def _build_ipac(
    entries: list[tuple[str, bytes]],
    *,
    magic: bytes = MAGIC,
    count_override: int | None = None,
    offset_overrides: dict[str, tuple[int, int]] | None = None,
) -> bytes:
    """Build a synthetic PAK/IPAC archive in memory."""
    count = count_override if count_override is not None else len(entries)
    index_end = HEADER_SIZE + len(entries) * ENTRY_SIZE

    header = bytearray(HEADER_SIZE)
    header[0:4] = magic
    struct.pack_into("<hH", header, 4, count, 0)

    index = bytearray()
    payload = bytearray()
    cur_offset = index_end

    for name, data in entries:
        name_bytes = name.encode("cp932")
        assert len(name_bytes) <= 0x20
        name_field = name_bytes.ljust(0x20, b"\x00")
        if offset_overrides and name in offset_overrides:
            off, sz = offset_overrides[name]
        else:
            off, sz = cur_offset, len(data)
        index += name_field
        index += struct.pack("<III", 0, off, sz)
        payload += data
        cur_offset += len(data)

    return bytes(header) + bytes(index) + bytes(payload)


def test_pak_ipac_registered_and_alias() -> None:
    """Verify PAK/IPAC is registered with canonical tag and IPAC alias."""
    fmt = get_native_format("PAK/IPAC")
    alias_fmt = get_native_format("IPAC")
    assert fmt is not None
    assert alias_fmt is fmt
    assert fmt.tag == "PAK/IPAC"
    assert "pak" in fmt.extensions


def test_pak_ipac_open_list_read_mixed(tmp_path: Path) -> None:
    """Verify reading both raw and IEL1 LZSS-compressed entries."""
    plain = b"Hello IPAC uncompressed payload!"
    original_packed = b"IPAC LZSS repeated block! " * 25
    packed_blob = _pack_iel1(original_packed)
    empty = b""

    arc_bytes = _build_ipac(
        [
            ("readme.txt", plain),
            ("script.bin", packed_blob),
            ("empty.dat", empty),
        ]
    )
    arc_path = tmp_path / "sample.pak"
    arc_path.write_bytes(arc_bytes)

    with garex.open_archive(arc_path, backend="native") as arc:
        assert arc.format == "PAK/IPAC"
        assert len(arc) == 3
        entries = arc.entries()

        assert entries[0].name == "readme.txt"
        assert entries[0].size == len(plain)
        assert not entries[0].is_packed

        assert entries[1].name == "script.bin"
        assert entries[1].size == len(original_packed)
        assert entries[1].packed_size == len(packed_blob)
        assert entries[1].is_packed

        assert entries[2].name == "empty.dat"
        assert entries[2].size == 0
        assert not entries[2].is_packed

        assert arc.read("readme.txt") == plain
        assert arc.read("script.bin") == original_packed
        assert arc.read("empty.dat") == empty


def test_pak_ipac_shift_jis_entry_name(tmp_path: Path) -> None:
    """Verify CP932/Shift-JIS entry names are decoded cleanly."""
    jp_name = "背景_01.bin"
    payload = b"SJIS_IPAC" * 4
    arc_path = tmp_path / "sjis.pak"
    arc_path.write_bytes(_build_ipac([(jp_name, payload)]))

    with garex.open_archive(arc_path, backend="native") as arc:
        assert [e.name for e in arc.entries()] == [jp_name]
        assert arc.read(jp_name) == payload


def test_pak_ipac_probe_rejects_invalid(tmp_path: Path) -> None:
    """Verify tight probe rejects bad magic, invalid counts, truncation, and bad offsets."""
    native = NativeBackend()

    bad_magic = tmp_path / "bad_magic.pak"
    bad_magic.write_bytes(_build_ipac([("a.bin", b"1234")], magic=b"NOPE"))
    assert native.probe(bad_magic) is None
    with pytest.raises(UnsupportedFormatError):
        garex.open_archive(bad_magic, backend="native")

    zero_count = tmp_path / "zero.pak"
    zero_count.write_bytes(b"IPAC" + struct.pack("<hH", 0, 0))
    assert native.probe(zero_count) is None

    neg_count = tmp_path / "neg.pak"
    neg_count.write_bytes(b"IPAC" + struct.pack("<hH", -1, 0))
    assert native.probe(neg_count) is None

    short_hdr = tmp_path / "short.pak"
    short_hdr.write_bytes(b"IPAC\x01")
    assert native.probe(short_hdr) is None

    truncated_index = tmp_path / "trunc_idx.pak"
    truncated_index.write_bytes(b"IPAC" + struct.pack("<hH", 2, 0) + b"\x00" * ENTRY_SIZE)
    assert native.probe(truncated_index) is None

    bad_offset_before_index = tmp_path / "bad_off_low.pak"
    bad_offset_before_index.write_bytes(
        _build_ipac([("a.bin", b"1234")], offset_overrides={"a.bin": (4, 4)})
    )
    assert native.probe(bad_offset_before_index) is None

    bad_offset_eof = tmp_path / "bad_off_eof.pak"
    bad_offset_eof.write_bytes(
        _build_ipac([("a.bin", b"1234")], offset_overrides={"a.bin": (HEADER_SIZE + ENTRY_SIZE, 999)})
    )
    assert native.probe(bad_offset_eof) is None


def test_pak_ipac_corrupt_header_and_bounds_raise(tmp_path: Path) -> None:
    """Verify list_entries raises CorruptArchiveError on malformed structure."""
    fmt = get_native_format("PAK/IPAC")
    assert fmt is not None

    bad_file = tmp_path / "corrupt_bounds.pak"
    bad_file.write_bytes(
        _build_ipac([("escape.bin", b"tiny")], offset_overrides={"escape.bin": (HEADER_SIZE + ENTRY_SIZE, 9999)})
    )
    with BinaryReader.open_file(bad_file) as reader:
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(reader, bad_file)

    bad_count_file = tmp_path / "corrupt_count.pak"
    bad_count_file.write_bytes(_build_ipac([("a.bin", b"1234")], count_override=0))
    with BinaryReader.open_file(bad_count_file) as reader:
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(reader, bad_count_file)


def test_pak_ipac_truncated_iel1_header_raises(tmp_path: Path) -> None:
    """Verify truncated IEL1 header (4..7 bytes) raises CorruptArchiveError."""
    arc_path = tmp_path / "trunc_iel1.pak"
    arc_path.write_bytes(_build_ipac([("bad.bin", b"IEL1\x10\x00")]))

    with pytest.raises(CorruptArchiveError):
        garex.open_archive(arc_path, backend="native")


@pytest.mark.bridge
def test_pak_ipac_bridge_differential(tmp_path: Path) -> None:
    """Optional differential parity check against GARbro BridgeBackend."""
    import sys

    root_dir = Path(__file__).resolve().parents[2]
    if str(root_dir) not in sys.path:
        sys.path.insert(0, str(root_dir))
    from garex.backends.bridge import BridgeBackend
    from tools.difftest import difftest_archive

    plain = b"Plain IPAC entry\n" * 3
    packed = _pack_iel1(b"Compressed IPAC LZSS payload!" * 20)
    arc_path = tmp_path / "diff.pak"
    arc_path.write_bytes(_build_ipac([("a.txt", plain), ("b.bin", packed)]))

    bridge = BridgeBackend()
    b_info, _ = bridge.list_entries(arc_path)
    assert b_info.format == "PAK/IPAC"
    assert difftest_archive(arc_path, format_tag="PAK/IPAC") is True
