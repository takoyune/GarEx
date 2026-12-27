"""Integration and unit tests for pure-Python Morning TTD (.FRC) archive format."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError, UnsupportedFormatError
from garex.models import Entry

TTD_MAGIC = b".FRC"
DSFF_MAGIC = b"DSFF"
HEADER_SIZE = 0x14
ENTRY_SIZE = 0x2C
MAX_NAME_BYTES = 0x20


def _lzss_compress(data: bytes, *, frame_init_pos: int = 0xFF0) -> bytes:
    """Compress bytes using Okumura 1989 LZSS (ring=0x1000, fill=0x00)."""
    frame_size = 0x1000
    frame_mask = frame_size - 1
    frame = bytearray(frame_size)
    frame_pos = frame_init_pos & frame_mask

    out = bytearray()
    i = 0
    n = len(data)

    while i < n:
        ctl_pos = len(out)
        out.append(0)
        ctl = 0

        for bit in range(8):
            if i >= n:
                break

            best_len = 0
            best_off = 0
            max_match = min(18, n - i)

            if max_match >= 3:
                for dist in range(1, min(256, frame_size)):
                    off = (frame_pos - dist) & frame_mask
                    match_len = 0
                    while (
                        match_len < max_match
                        and frame[(off + match_len) & frame_mask] == data[i + match_len]
                    ):
                        match_len += 1
                    if match_len >= 3 and match_len > best_len:
                        best_len = match_len
                        best_off = off
                        if best_len == max_match:
                            break

            if best_len >= 3:
                lo = best_off & 0xFF
                hi = ((best_off >> 4) & 0xF0) | (best_len - 3)
                out.append(lo)
                out.append(hi)
                for _ in range(best_len):
                    b = data[i]
                    i += 1
                    frame[frame_pos] = b
                    frame_pos = (frame_pos + 1) & frame_mask
            else:
                b = data[i]
                i += 1
                ctl |= 1 << bit
                out.append(b)
                frame[frame_pos] = b
                frame_pos = (frame_pos + 1) & frame_mask

        out[ctl_pos] = ctl

    return bytes(out)


def _xor_u32_le(data: bytes, key: int) -> bytes:
    """XOR every 4-byte little-endian uint32 word in ``data`` with ``key``."""
    buf = bytearray(data)
    key_u32 = key & 0xFFFFFFFF
    for off in range(0, len(buf) - (len(buf) % 4), 4):
        word = struct.unpack_from("<I", buf, off)[0] ^ key_u32
        struct.pack_into("<I", buf, off, word)
    return bytes(buf)


def _build_ttd(
    entries: list[tuple[str, bytes, bool]],
    *,
    key: int = 0x12345678,
    reserved1: int = 0,
    reserved2: int = 0,
) -> bytes:
    """Build a synthetic Morning TTD (.FRC) archive.

    Each entry tuple is ``(name, raw_payload, use_dsff)``.
    """
    index_buf = bytearray()
    payload_buf = bytearray()
    offset = HEADER_SIZE + len(entries) * ENTRY_SIZE

    for name, raw, use_dsff in entries:
        name_bytes = name.encode("cp932")
        assert len(name_bytes) <= MAX_NAME_BYTES
        name_field = name_bytes.ljust(MAX_NAME_BYTES, b"\x00")
        if use_dsff:
            stored = DSFF_MAGIC + struct.pack("<I", len(raw)) + _lzss_compress(raw, frame_init_pos=0xFF0)
        else:
            stored = raw
        index_buf.extend(struct.pack("<III", len(stored), offset, 0))
        index_buf.extend(name_field)
        payload_buf.extend(stored)
        offset += len(stored)

    header = struct.pack("<4sIIiI", TTD_MAGIC, key & 0xFFFFFFFF, reserved1, len(entries), reserved2)
    encrypted_index = _xor_u32_le(bytes(index_buf), key)
    return header + encrypted_index + bytes(payload_buf)


class TestNativeTtd:
    """Test suite for Morning TTD (.FRC) native archive format."""

    def test_format_registration_and_aliases(self) -> None:
        fmt = get_native_format("TTD")
        assert fmt is not None
        assert fmt.tag == "TTD"
        assert fmt.extensions == ("ttd",)
        assert fmt.aliases == ("MORNING/TTD",)
        assert fmt.can_write is True
        assert get_native_format("MORNING/TTD") is fmt
        assert get_native_format("morning/ttd") is fmt
        assert get_native_format("ttd") is fmt

    def test_probe_valid_and_invalid(self, tmp_path: Path) -> None:
        fmt = get_native_format("TTD")
        assert fmt is not None

        valid_raw = _build_ttd([("test.bin", b"HELLO_TTD", False)], key=0)
        valid_xor = _build_ttd([("bg01.bmp", b"BM" + b"\x00" * 30, False)], key=0xA55A1234)
        valid_dsff = _build_ttd([("script.scr", b"MORNING_" * 20, True)], key=0xDEADBEEF)

        for blob in (valid_raw, valid_xor, valid_dsff):
            with BinaryReader(blob) as reader:
                assert fmt.probe(reader) is True

        # Wrong magic
        with BinaryReader(b"NOPE" + valid_raw[4:]) as reader:
            assert fmt.probe(reader) is False

        # Truncated header
        with BinaryReader(b".FRC\x00\x00\x00\x00") as reader:
            assert fmt.probe(reader) is False

        # Zero count
        zero_count = struct.pack("<4sIIiI", TTD_MAGIC, 0, 0, 0, 0) + b"\x00" * 0x2C
        with BinaryReader(zero_count) as reader:
            assert fmt.probe(reader) is False

        # Random bytes
        rand_path = tmp_path / "random.ttd"
        rand_path.write_bytes(bytes((i * 37) % 256 for i in range(128)))
        with BinaryReader.open_file(rand_path) as reader:
            assert fmt.probe(reader) is False

    def test_synthetic_open_list_read_mixed_raw_and_dsff(self, tmp_path: Path) -> None:
        bmp_data = b"BM" + b"\x11\x22\x33\x44" * 8
        scr_data = (b"MORNING_SCENE_001\r\n" * 16) + b"END"
        tiny_dsff = b"DSFF1234"  # size == 8 <= 8 -> returned raw
        empty_data = b""

        arc_path = tmp_path / "data.ttd"
        arc_path.write_bytes(
            _build_ttd(
                [
                    ("bg01.bmp", bmp_data, False),
                    ("opening.scr", scr_data, True),
                    ("tiny.dat", tiny_dsff, False),
                    ("empty.bin", empty_data, False),
                ],
                key=0xCAFEBABE,
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "TTD"
            assert len(arc) == 4
            entries = arc.entries()
            assert [e.name for e in entries] == [
                "bg01.bmp",
                "opening.scr",
                "tiny.dat",
                "empty.bin",
            ]
            assert arc.read("bg01.bmp") == bmp_data
            assert arc.read("opening.scr") == scr_data
            assert arc.read("tiny.dat") == tiny_dsff
            assert arc.read("empty.bin") == empty_data

    def test_create_and_read_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        a_bytes = b"BM" + bytes(range(64))
        b_bytes = b"Morning script line 1\r\nMorning script line 2\r\n" * 4
        c_name = "背景01.bmp"
        c_bytes = b"BM_JP_TTD_PAYLOAD"

        (src_dir / "bg.bmp").write_bytes(a_bytes)
        (src_dir / "main.scr").write_bytes(b_bytes)
        (src_dir / c_name).write_bytes(c_bytes)

        arc_path = tmp_path / "created.ttd"
        with garex.create_archive(
            arc_path,
            ["bg.bmp", "main.scr", c_name],
            base_dir=src_dir,
            format="TTD",
            backend="native",
        ) as created:
            assert created.format == "TTD"
            assert len(created) == 3

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "TTD"
            assert [e.name for e in arc.entries()] == ["bg.bmp", "main.scr", c_name]
            assert arc.read("bg.bmp") == a_bytes
            assert arc.read("main.scr") == b_bytes
            assert arc.read(c_name) == c_bytes

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = get_native_format("TTD")
        assert fmt is not None

        with pytest.raises(ValueError):
            with open(tmp_path / "empty.ttd", "wb") as out:
                fmt.create(out, [], base_dir=tmp_path)

        long_name = "a" * (MAX_NAME_BYTES + 1)
        with pytest.raises(ValueError):
            with open(tmp_path / "long.ttd", "wb") as out:
                fmt.create(out, [long_name], base_dir=tmp_path)

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = get_native_format("TTD")
        assert fmt is not None

        # Truncated header
        p1 = tmp_path / "trunc.ttd"
        p1.write_bytes(b".FRC\x01\x02")
        with BinaryReader.open_file(p1) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p1)

        # Bad magic
        p2 = tmp_path / "bad_magic.ttd"
        p2.write_bytes(struct.pack("<4sIIiI", b"BAD!", 0, 0, 1, 0) + b"\x00" * ENTRY_SIZE)
        with BinaryReader.open_file(p2) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p2)

        # Invalid counts
        for label, count in (("zero", 0), ("neg", -1), ("huge", 0x40000)):
            p = tmp_path / f"{label}.ttd"
            p.write_bytes(struct.pack("<4sIIiI", TTD_MAGIC, 0, 0, count, 0) + b"\x00" * ENTRY_SIZE)
            with BinaryReader.open_file(p) as reader:
                with pytest.raises(CorruptArchiveError):
                    fmt.list_entries(reader, p)

        # Truncated index table
        p_trunc_idx = tmp_path / "trunc_idx.ttd"
        p_trunc_idx.write_bytes(struct.pack("<4sIIiI", TTD_MAGIC, 0, 0, 1, 0) + b"\x00" * 12)
        with BinaryReader.open_file(p_trunc_idx) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_trunc_idx)

        # Blank / NUL name
        for label, raw_name in (("nul", b"\x00" * MAX_NAME_BYTES), ("ws", b"   \x00".ljust(MAX_NAME_BYTES, b"\x00"))):
            p = tmp_path / f"name_{label}.ttd"
            hdr = struct.pack("<4sIIiI", TTD_MAGIC, 0, 0, 1, 0)
            rec = struct.pack("<III", 4, HEADER_SIZE + ENTRY_SIZE, 0) + raw_name
            p.write_bytes(hdr + rec + b"abcd")
            with BinaryReader.open_file(p) as reader:
                with pytest.raises(CorruptArchiveError):
                    fmt.list_entries(reader, p)

        # Entry overlapping header
        p_overlap = tmp_path / "overlap.ttd"
        hdr = struct.pack("<4sIIiI", TTD_MAGIC, 0, 0, 1, 0)
        rec = struct.pack("<III", 4, 4, 0) + b"a.bin".ljust(MAX_NAME_BYTES, b"\x00")
        p_overlap.write_bytes(hdr + rec + b"abcd")
        with BinaryReader.open_file(p_overlap) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_overlap)

        # Entry extending past EOF
        p_eof = tmp_path / "entry_eof.ttd"
        hdr = struct.pack("<4sIIiI", TTD_MAGIC, 0, 0, 1, 0)
        rec = struct.pack("<III", 100, HEADER_SIZE + ENTRY_SIZE, 0) + b"a.bin".ljust(MAX_NAME_BYTES, b"\x00")
        p_eof.write_bytes(hdr + rec + b"1234")
        with BinaryReader.open_file(p_eof) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_eof)

        # read_entry with out-of-bounds synthetic Entry
        valid_bytes = _build_ttd([("ok.bin", b"1234", False)], key=0)
        with BinaryReader(valid_bytes) as reader:
            bad_entry = Entry(name="ok.bin", size=999, packed_size=None, offset=HEADER_SIZE + ENTRY_SIZE, type="")
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, bad_entry)

    @pytest.mark.bridge
    def test_bridge_parity_ttd(self, tmp_path: Path) -> None:
        raw_bmp = b"BM" + b"\xAA\xBB\xCC\xDD" * 16
        raw_scr = b"MORNING_TTD_PARITY_LINE\r\n" * 10
        arc_path = tmp_path / "parity.ttd"
        arc_path.write_bytes(
            _build_ttd(
                [
                    ("bg.bmp", raw_bmp, False),
                    ("scene.scr", raw_scr, True),
                ],
                key=0x13579BDF,
            )
        )

        try:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert bridge_arc.format == "TTD"
                assert [e.name for e in bridge_arc.entries()] == ["bg.bmp", "scene.scr"]
                assert (
                    hashlib.sha256(bridge_arc.read("bg.bmp")).hexdigest()
                    == hashlib.sha256(raw_bmp).hexdigest()
                )
                assert (
                    hashlib.sha256(bridge_arc.read("scene.scr")).hexdigest()
                    == hashlib.sha256(raw_scr).hexdigest()
                )
        except UnsupportedFormatError:
            pytest.skip("GARbro bridge does not support TTD in this environment")
