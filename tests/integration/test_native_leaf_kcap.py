"""Tests for Native PAK/KCAP (Leaf resource archive) format decoder."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError, UnsupportedFormatError


def _lzss_encode(data: bytes) -> bytes:
    """Encode bytes using Okumura 1989 LZSS (ring=4096, init=0xFEE, fill=0x00).

    Produces a valid stream with both literal bytes and backreferences for
    thorough decoder testing.
    """
    frame_size = 0x1000
    frame_mask = frame_size - 1
    frame = bytearray(frame_size)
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

            # Try to find a match of length >= 3 (up to 18) in the ring buffer
            best_len = 0
            best_off = 0
            max_len = min(18, n - pos)
            if max_len >= 3:
                # Search recent window for simplicity and determinism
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


def _pack_kcap_entry(payload: bytes, *, unpacked_size_override: int | None = None) -> bytes:
    """Wrap LZSS-compressed data in KCAP's 8-byte packed entry header."""
    unpacked_size = len(payload) if unpacked_size_override is None else unpacked_size_override
    compressed = _lzss_encode(payload)
    return struct.pack("<II", 0, unpacked_size) + compressed


def _encode_name24(name: str) -> bytes:
    raw = name.encode("cp932")
    assert len(raw) < 0x18, f"Entry name too long for 24-byte field: {name!r}"
    return raw + b"\x00" * (0x18 - len(raw))


def _build_kcap_v0(entries: list[tuple[str, bytes]]) -> bytes:
    """Build a synthetic KCAP v0 archive (all entries LZSS-packed)."""
    count = len(entries)
    index_offset = 0x08
    entry_size = 0x20
    data_offset = index_offset + count * entry_size

    header = b"KCAP" + struct.pack("<i", count)
    index = bytearray()
    body = bytearray()

    for name, raw_payload in entries:
        stored = _pack_kcap_entry(raw_payload) if raw_payload else b""
        offset = data_offset + len(body)
        index += _encode_name24(name) + struct.pack("<II", offset, len(stored))
        body += stored

    return header + bytes(index) + bytes(body)


def _build_kcap_v1(
    entries: list[tuple[str, bytes, bool]],
    *,
    extended_header: bool = False,
) -> bytes:
    """Build a synthetic KCAP v1 archive (index_offset 0x08 or 0x0C)."""
    count = len(entries)
    if extended_header:
        index_offset = 0x0C
        header = b"KCAP" + struct.pack("<ii", 0, count)
    else:
        index_offset = 0x08
        header = b"KCAP" + struct.pack("<i", count)

    entry_size = 0x24
    data_offset = index_offset + count * entry_size

    index = bytearray()
    body = bytearray()

    for name, raw_payload, is_packed in entries:
        if not raw_payload:
            stored = b""
        elif is_packed:
            stored = _pack_kcap_entry(raw_payload)
        else:
            stored = raw_payload
        offset = data_offset + len(body)
        index += struct.pack("<i", 1 if is_packed else 0)
        index += _encode_name24(name)
        index += struct.pack("<II", offset, len(stored))
        body += stored

    return header + bytes(index) + bytes(body)


def _build_kcap_v2(entries: list[tuple[str, bytes, bool]]) -> bytes:
    """Build a synthetic KCAP v2 archive (index_offset 0x10, includes crc & unpacked_size)."""
    count = len(entries)
    index_offset = 0x10
    entry_size = 0x2C
    data_offset = index_offset + count * entry_size

    header = b"KCAP" + struct.pack("<iii", 0, 0, count)
    index = bytearray()
    body = bytearray()

    for name, raw_payload, is_packed in entries:
        if not raw_payload:
            stored = b""
        elif is_packed:
            stored = _pack_kcap_entry(raw_payload)
        else:
            stored = raw_payload
        offset = data_offset + len(body)
        index += struct.pack("<i", 1 if is_packed else 0)
        index += _encode_name24(name)
        index += struct.pack("<IIII", 0, len(raw_payload), offset, len(stored))
        body += stored

    return header + bytes(index) + bytes(body)


def test_leaf_kcap_registered_and_aliases() -> None:
    """Verify PAK/KCAP is registered with canonical tag and aliases."""
    fmt = get_native_format("PAK/KCAP")
    assert fmt is not None
    assert fmt.tag == "PAK/KCAP"
    assert "pak" in fmt.extensions
    assert get_native_format("KCAP") is fmt
    assert get_native_format("LEAF/KCAP") is fmt


def test_leaf_kcap_v0_open_list_read(tmp_path: Path) -> None:
    """Verify synthetic KCAP v0 archive opens, lists, and LZSS-decompresses entries."""
    script = b"Leaf KCAP v0 script text! " * 12
    image = b"\x00\x00\x02\x00" + b"ABCD" * 20
    arc_path = tmp_path / "sample_v0.pak"
    arc_path.write_bytes(_build_kcap_v0([("scene01.sdt", script), ("empty.dat", b""), ("bg.tga", image)]))

    with garex.open_archive(arc_path, backend="native") as arc:
        assert arc.format == "PAK/KCAP"
        assert len(arc) == 2
        entries = arc.entries()
        assert [e.name for e in entries] == ["scene01.sdt", "bg.tga"]
        assert all(e.is_packed for e in entries)
        assert arc.read("scene01.sdt") == script
        assert arc.read("bg.tga") == image


def test_leaf_kcap_v1_open_list_read(tmp_path: Path) -> None:
    """Verify synthetic KCAP v1 archives (both 0x08 and 0x0C index offsets)."""
    plain = b"OggS\x00\x02" + b"AUDIO" * 8
    packed = b"Leaf KCAP v1 packed payload! " * 15

    for idx, ext_hdr in enumerate((False, True)):
        arc_path = tmp_path / f"sample_v1_{idx}.pak"
        arc_path.write_bytes(
            _build_kcap_v1(
                [("bgm.ogg", plain, False), ("script.scr", packed, True)],
                extended_header=ext_hdr,
            )
        )
        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "PAK/KCAP"
            assert len(arc) == 2
            e_plain, e_packed = arc.entries()
            assert not e_plain.is_packed
            assert e_packed.is_packed
            assert arc.read("bgm.ogg") == plain
            assert arc.read("script.scr") == packed


def test_leaf_kcap_v2_open_list_read(tmp_path: Path) -> None:
    """Verify synthetic KCAP v2 archive with stored unpacked_size."""
    plain = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 32
    packed = b"Repeated V2 text line for LZSS compression.\n" * 20
    arc_path = tmp_path / "sample_v2.pak"
    arc_path.write_bytes(_build_kcap_v2([("se.wav", plain, False), ("main.sdt", packed, True)]))

    with garex.open_archive(arc_path, backend="native") as arc:
        assert arc.format == "PAK/KCAP"
        assert len(arc) == 2
        e_plain, e_packed = arc.entries()
        assert e_plain.size == len(plain)
        assert not e_plain.is_packed
        assert e_packed.size == len(packed)
        assert e_packed.is_packed
        assert arc.read("se.wav") == plain
        assert arc.read("main.sdt") == packed


def test_leaf_kcap_invalid_signature_rejected(tmp_path: Path) -> None:
    """Verify invalid magic, truncated headers, and mismatched offsets are rejected."""
    native = NativeBackend()

    bad_magic = tmp_path / "bad_magic.pak"
    bad_magic.write_bytes(b"NOPE" + b"\x00" * 64)
    assert native.probe(bad_magic) is None
    with pytest.raises(UnsupportedFormatError):
        garex.open_archive(bad_magic, backend="native")

    too_short = tmp_path / "short.pak"
    too_short.write_bytes(b"KCAP" + b"\x00" * 8)
    assert native.probe(too_short) is None

    bad_first_offset = bytearray(_build_kcap_v0([("a.bin", b"hello world" * 4)]))
    struct.pack_into("<I", bad_first_offset, 0x20, 0xDEAD)
    p_bad_off = tmp_path / "bad_offset.pak"
    p_bad_off.write_bytes(bytes(bad_first_offset))
    assert native.probe(p_bad_off) is None


def test_leaf_kcap_corrupt_bounds_raises(tmp_path: Path) -> None:
    """Verify out-of-bounds entry offset/size raises CorruptArchiveError."""
    raw = bytearray(_build_kcap_v1([("ok.bin", b"hello" * 4, False), ("bad.bin", b"world" * 4, False)]))
    # Corrupt second entry's size past EOF
    second_entry_size_off = 0x08 + 0x24 + 0x20
    struct.pack_into("<I", raw, second_entry_size_off, 999_999)
    arc_path = tmp_path / "bad_bounds.pak"
    arc_path.write_bytes(bytes(raw))

    with pytest.raises(CorruptArchiveError):
        garex.open_archive(arc_path, backend="native")


def test_leaf_kcap_packed_entry_too_short_raises(tmp_path: Path) -> None:
    """Verify packed entry shorter than its 8-byte header raises CorruptArchiveError."""
    count = 1
    index_offset = 0x08
    data_offset = index_offset + count * 0x20
    header = b"KCAP" + struct.pack("<i", count)
    index = _encode_name24("tiny.bin") + struct.pack("<II", data_offset, 4)
    arc_path = tmp_path / "tiny_packed.pak"
    arc_path.write_bytes(header + index + b"\x01\x02\x03\x04")

    fmt = get_native_format("PAK/KCAP")
    assert fmt is not None
    with BinaryReader.open_file(arc_path) as reader:
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(reader, arc_path)


def test_leaf_kcap_corrupt_unpacked_size_bomb_raises(tmp_path: Path) -> None:
    """Verify excessive unpacked_size inside packed header raises CorruptArchiveError."""
    count = 1
    index_offset = 0x08
    data_offset = index_offset + count * 0x20
    packed = _pack_kcap_entry(b"abc" * 8, unpacked_size_override=0x7FFF_FFFF)
    header = b"KCAP" + struct.pack("<i", count)
    index = _encode_name24("bomb.bin") + struct.pack("<II", data_offset, len(packed))
    arc_path = tmp_path / "bomb.pak"
    arc_path.write_bytes(header + index + packed)

    with pytest.raises(CorruptArchiveError):
        garex.open_archive(arc_path, backend="native")


@pytest.mark.bridge
def test_leaf_kcap_bridge_differential(tmp_path: Path) -> None:
    """Optional differential parity check against GARbro BridgeBackend."""
    from garex.backends.bridge import BridgeBackend
    from tools.difftest import difftest_archive

    arc_path = tmp_path / "diff_kcap.pak"
    arc_path.write_bytes(
        _build_kcap_v1(
            [
                ("plain.txt", b"Plain KCAP entry\n" * 4, False),
                ("packed.sdt", b"Packed KCAP LZSS entry!\n" * 16, True),
            ]
        )
    )

    bridge = BridgeBackend()
    b_info, _ = bridge.list_entries(arc_path)
    assert b_info.format == "PAK/KCAP"
    assert difftest_archive(arc_path, format_tag="PAK/KCAP") is True
