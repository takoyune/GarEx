"""Tests for Native IFL (Silky's engine resource archive) format decoder."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError, UnsupportedFormatError


def _lzss_encode(data: bytes, *, frame_fill: int = 0x20) -> bytes:
    """Encode bytes using Okumura 1989 LZSS (ring=4096, init=0xFEE, fill=0x20)."""
    frame_size = 0x1000
    frame_mask = frame_size - 1
    frame = bytearray([frame_fill & 0xFF]) * frame_size
    frame_pos = 0xFEE

    out = bytearray()
    pos = 0
    n = len(data)

    while pos < n:
        flag_pos = len(out)
        out.append(0)
        flags = 0

        for bit in range(8):
            if pos >= n:
                break

            best_len = 0
            best_off = 0
            max_len = min(18, n - pos)
            if max_len >= 3:
                for back in range(1, min(frame_size, 256)):
                    off = (frame_pos - back) & frame_mask
                    match_len = 0
                    while match_len < max_len:
                        if frame[(off + match_len) & frame_mask] == data[pos + match_len]:
                            match_len += 1
                        else:
                            break
                    if match_len > best_len:
                        best_len = match_len
                        best_off = off
                        if best_len == max_len:
                            break

            if best_len >= 3:
                lo = best_off & 0xFF
                hi = ((best_off >> 4) & 0xF0) | ((best_len - 3) & 0x0F)
                out.append(lo)
                out.append(hi)
                for _ in range(best_len):
                    b = data[pos]
                    frame[frame_pos] = b
                    frame_pos = (frame_pos + 1) & frame_mask
                    pos += 1
            else:
                flags |= 1 << bit
                b = data[pos]
                out.append(b)
                frame[frame_pos] = b
                frame_pos = (frame_pos + 1) & frame_mask
                pos += 1

        out[flag_pos] = flags

    return bytes(out)


def _pack_cmp_entry(payload: bytes, *, unpacked_size_override: int | None = None) -> bytes:
    """Wrap LZSS-compressed data (frame_fill=0x20) in IFL's 12-byte CMP_ header."""
    unpacked_size = len(payload) if unpacked_size_override is None else unpacked_size_override
    compressed = _lzss_encode(payload, frame_fill=0x20)
    return b"CMP_" + struct.pack("<II", unpacked_size, len(compressed)) + compressed


def _encode_name16(name: str) -> bytes:
    raw = name.encode("cp932")
    assert len(raw) <= 0x10, f"Entry name too long for 16-byte field: {name!r}"
    return raw + b"\x00" * (0x10 - len(raw))


def _build_ifl(entries: list[tuple[str, bytes]]) -> bytes:
    """Build a synthetic Silky's IFLS archive."""
    count = len(entries)
    index_offset = 12
    entry_size = 0x18
    data_offset = index_offset + count * entry_size

    header = b"IFLS" + struct.pack("<Ii", data_offset, count)
    index = bytearray()
    body = bytearray()

    for name, payload in entries:
        offset = data_offset + len(body)
        index += _encode_name16(name) + struct.pack("<II", offset, len(payload))
        body += payload

    return header + bytes(index) + bytes(body)


def test_silky_ifl_registered_and_aliases() -> None:
    """Verify IFL is registered with canonical tag and SILKY/IFL alias."""
    fmt = get_native_format("IFL")
    assert fmt is not None
    assert fmt.tag == "IFL"
    assert "ifl" in fmt.extensions
    assert get_native_format("SILKY/IFL") is fmt


def test_silky_ifl_open_list_read_raw_and_cmp(tmp_path: Path) -> None:
    """Verify synthetic .ifl with raw, CMP_ LZSS (frame_fill=0x20), and .grd entries."""
    raw_audio = b"OggS\x00\x02" + b"AUDIO" * 8
    # Leading spaces exercise frame_fill=0x20 backreference behavior in Okumura LZSS
    packed_script = b"                " + b"Silky IFL CMP_ LZSS script text!\n" * 16
    grd_like = b"CMP_" + struct.pack("<II", 64, 16) + b"\x01\x02\x03\x04" * 4

    arc_path = tmp_path / "sample.ifl"
    arc_path.write_bytes(
        _build_ifl(
            [
                ("bgm01.ogg", raw_audio),
                ("scene01.mes", _pack_cmp_entry(packed_script)),
                ("title.grd", grd_like),
            ]
        )
    )

    with garex.open_archive(arc_path, backend="native") as arc:
        assert arc.format == "IFL"
        assert len(arc) == 3
        e_raw, e_packed, e_grd = arc.entries()

        assert e_raw.name == "bgm01.ogg"
        assert not e_raw.is_packed
        assert e_raw.size == len(raw_audio)
        assert arc.read("bgm01.ogg") == raw_audio

        assert e_packed.name == "scene01.mes"
        assert e_packed.is_packed
        assert e_packed.size == len(packed_script)
        assert arc.read("scene01.mes") == packed_script

        # .grd files are left untouched so downstream image decoders handle them
        assert e_grd.name == "title.grd"
        assert not e_grd.is_packed
        assert e_grd.size == len(grd_like)
        assert arc.read("title.grd") == grd_like


def test_silky_ifl_invalid_and_random_bytes_rejected(tmp_path: Path) -> None:
    """Verify invalid magic, random bytes, truncated headers, and bad counts are rejected."""
    native = NativeBackend()

    bad_magic = tmp_path / "bad_magic.ifl"
    bad_magic.write_bytes(b"NOPE" + b"\x00" * 64)
    assert native.probe(bad_magic) is None
    with pytest.raises(UnsupportedFormatError):
        garex.open_archive(bad_magic, backend="native")

    random_bytes = tmp_path / "random.ifl"
    random_bytes.write_bytes(bytes((i * 37 + 13) & 0xFF for i in range(128)))
    assert native.probe(random_bytes) is None

    too_short = tmp_path / "short.ifl"
    too_short.write_bytes(b"IFLS" + b"\x00" * 4)
    assert native.probe(too_short) is None

    bad_data_offset = tmp_path / "bad_offset.ifl"
    bad_data_offset.write_bytes(b"IFLS" + struct.pack("<Ii", 12, 1) + b"\x00" * 64)
    assert native.probe(bad_data_offset) is None

    bad_count = tmp_path / "bad_count.ifl"
    bad_count.write_bytes(b"IFLS" + struct.pack("<Ii", 36, 0) + b"\x00" * 64)
    assert native.probe(bad_count) is None

    huge_count = tmp_path / "huge_count.ifl"
    huge_count.write_bytes(b"IFLS" + struct.pack("<Ii", 36, 0x100000) + b"\x00" * 64)
    assert native.probe(huge_count) is None


def test_silky_ifl_corrupt_bounds_raises(tmp_path: Path) -> None:
    """Verify out-of-bounds entry offset/size raises CorruptArchiveError."""
    raw = bytearray(_build_ifl([("ok.bin", b"hello" * 4), ("bad.bin", b"world" * 4)]))
    second_entry_size_off = 12 + 0x18 + 0x14
    struct.pack_into("<I", raw, second_entry_size_off, 999_999)
    arc_path = tmp_path / "bad_bounds.ifl"
    arc_path.write_bytes(bytes(raw))

    with pytest.raises(CorruptArchiveError):
        garex.open_archive(arc_path, backend="native")


def test_silky_ifl_empty_name_raises(tmp_path: Path) -> None:
    """Verify empty filename in directory raises CorruptArchiveError."""
    raw = bytearray(_build_ifl([("ok.bin", b"hello" * 4)]))
    raw[12:12 + 0x10] = b"\x00" * 0x10
    arc_path = tmp_path / "empty_name.ifl"
    arc_path.write_bytes(bytes(raw))

    fmt = get_native_format("IFL")
    assert fmt is not None
    with BinaryReader.open_file(arc_path) as reader:
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(reader, arc_path)


def test_silky_ifl_unpacked_size_bomb_raises(tmp_path: Path) -> None:
    """Verify excessive unpacked_size inside CMP_ header raises CorruptArchiveError."""
    packed = _pack_cmp_entry(b"abc" * 8, unpacked_size_override=0x7FFF_FFFF)
    arc_path = tmp_path / "bomb.ifl"
    arc_path.write_bytes(_build_ifl([("bomb.mes", packed)]))

    with pytest.raises(CorruptArchiveError):
        garex.open_archive(arc_path, backend="native")


@pytest.mark.bridge
def test_silky_ifl_bridge_differential(tmp_path: Path) -> None:
    """Optional differential parity check against GARbro BridgeBackend."""
    from garex.backends.bridge import BridgeBackend
    from tools.difftest import difftest_archive

    arc_path = tmp_path / "diff_silky.ifl"
    arc_path.write_bytes(
        _build_ifl(
            [
                ("plain.txt", b"Plain IFL entry\n" * 4),
                ("packed.mes", _pack_cmp_entry(b"        Packed IFL LZSS entry!\n" * 16)),
            ]
        )
    )

    bridge = BridgeBackend()
    b_info, _ = bridge.list_entries(arc_path)
    assert b_info.format == "IFL"
    assert difftest_archive(arc_path, format_tag="IFL") is True
