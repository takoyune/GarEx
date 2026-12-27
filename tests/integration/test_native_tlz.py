"""Integration and unit tests for pure-Python Otemoto TLZ1 (.tlz) archive format."""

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

TLZ_MAGIC = b"TLZ1"
HEADER_SIZE = 0x10
ENTRY_HEADER_SIZE = 0x10
MAX_NAME_LENGTH = 0x100


def _lzss_compress(data: bytes) -> bytes:
    """Compress bytes using Okumura 1989 LZSS (ring=0x1000, init=0xFEE, fill=0x00)."""
    frame_size = 0x1000
    frame_mask = frame_size - 1
    frame = bytearray(frame_size)
    frame_pos = 0xFEE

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
                # Search recent window for a simple match
                for dist in range(1, min(256, frame_size)):
                    off = (frame_pos - dist) & frame_mask
                    match_len = 0
                    while match_len < max_match and frame[(off + match_len) & frame_mask] == data[i + match_len]:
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


def _build_tlz(
    entries: list[tuple[str, bytes, bool]],
    *,
    reserved: int = 0,
    index_first: bool = False,
) -> bytes:
    """Build a synthetic Otemoto TLZ1 archive.

    Each tuple is ``(name, raw_payload, compress)``.
    """
    encoded_entries: list[tuple[bytes, int, bytes]] = []
    for name, raw, compress in entries:
        name_bytes = name.encode("cp932")
        stored = _lzss_compress(raw) if compress else raw
        encoded_entries.append((name_bytes, len(raw), stored))

    if index_first:
        index_offset = HEADER_SIZE
        index_size = sum(ENTRY_HEADER_SIZE + len(nb) for nb, _, _ in encoded_entries)
        offset = index_offset + index_size
        index_buf = bytearray()
        payload_buf = bytearray()
        for name_bytes, unpacked_size, stored in encoded_entries:
            index_buf.extend(
                struct.pack("<IIII", unpacked_size, len(stored), offset, len(name_bytes))
            )
            index_buf.extend(name_bytes)
            payload_buf.extend(stored)
            offset += len(stored)
        header = struct.pack("<4sIII", TLZ_MAGIC, index_offset, reserved, len(encoded_entries))
        return header + bytes(index_buf) + bytes(payload_buf)

    payload_buf = bytearray()
    index_buf = bytearray()
    offset = HEADER_SIZE
    for name_bytes, unpacked_size, stored in encoded_entries:
        index_buf.extend(
            struct.pack("<IIII", unpacked_size, len(stored), offset, len(name_bytes))
        )
        index_buf.extend(name_bytes)
        payload_buf.extend(stored)
        offset += len(stored)

    index_offset = offset
    header = struct.pack("<4sIII", TLZ_MAGIC, index_offset, reserved, len(encoded_entries))
    return header + bytes(payload_buf) + bytes(index_buf)


class TestNativeTlz:
    """Test suite for Otemoto TLZ1 native archive format."""

    def test_format_registration_and_aliases(self) -> None:
        fmt = get_native_format("TLZ")
        assert fmt is not None
        assert fmt.tag == "TLZ"
        assert fmt.extensions == ("tlz",)
        assert fmt.aliases == ("TLZ1", "OTEMOTO/TLZ")
        assert fmt.can_write is True
        assert get_native_format("TLZ1") is fmt
        assert get_native_format("OTEMOTO/TLZ") is fmt
        assert get_native_format("otemoto/tlz") is fmt
        assert get_native_format("tlz") is fmt

    def test_probe_valid_and_invalid(self, tmp_path: Path) -> None:
        fmt = get_native_format("TLZ")
        assert fmt is not None

        valid_raw = _build_tlz([("test.bmp", b"BM" + b"\x00" * 30, False)])
        valid_packed = _build_tlz([("script.scr", b"HELLO " * 20, True)])
        valid_idx_first = _build_tlz([("a.bin", b"payload", False)], index_first=True)

        for blob in (valid_raw, valid_packed, valid_idx_first):
            with BinaryReader(blob) as reader:
                assert fmt.probe(reader) is True

        # Wrong magic
        with BinaryReader(b"NOPE" + valid_raw[4:]) as reader:
            assert fmt.probe(reader) is False

        # Truncated header
        with BinaryReader(b"TLZ1\x10\x00\x00\x00") as reader:
            assert fmt.probe(reader) is False

        # Zero count
        zero_count = struct.pack("<4sIII", TLZ_MAGIC, 0x10, 0, 0) + b"\x00" * 16
        with BinaryReader(zero_count) as reader:
            assert fmt.probe(reader) is False

        # index_offset >= file_size
        bad_idx = bytearray(valid_raw)
        struct.pack_into("<I", bad_idx, 4, len(valid_raw))
        with BinaryReader(bytes(bad_idx)) as reader:
            assert fmt.probe(reader) is False

        # index_offset < HEADER_SIZE
        low_idx = bytearray(valid_raw)
        struct.pack_into("<I", low_idx, 4, 8)
        with BinaryReader(bytes(low_idx)) as reader:
            assert fmt.probe(reader) is False

        # Random bytes
        rand_path = tmp_path / "random.tlz"
        rand_path.write_bytes(bytes((i * 53) % 256 for i in range(128)))
        with BinaryReader.open_file(rand_path) as reader:
            assert fmt.probe(reader) is False

    def test_synthetic_open_list_read_mixed_compression(self, tmp_path: Path) -> None:
        bmp_data = b"BM" + b"\x11\x22\x33\x44" * 8
        scr_data = (b"SCENE_LINE_001\r\n" * 16) + b"END"
        snr_data = b"SNR_SCRIPT_" * 10
        empty_data = b""

        arc_path = tmp_path / "data.tlz"
        arc_path.write_bytes(
            _build_tlz(
                [
                    ("bg01.bmp", bmp_data, False),
                    ("opening.scr", scr_data, True),
                    ("chapter1.snr", snr_data, True),
                    ("empty.bin", empty_data, False),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "TLZ"
            assert len(arc) == 4
            entries = arc.entries()
            assert [e.name for e in entries] == [
                "bg01.bmp",
                "opening.scr",
                "chapter1.snr",
                "empty.bin",
            ]
            assert entries[0].type == "image"
            assert entries[0].packed_size is None
            assert entries[0].size == len(bmp_data)

            assert entries[1].type == "script"
            assert entries[1].packed_size is not None
            assert entries[1].packed_size < len(scr_data)
            assert entries[1].size == len(scr_data)

            assert entries[2].type == "script"
            assert entries[2].packed_size is not None
            assert entries[2].size == len(snr_data)

            assert entries[3].packed_size is None
            assert entries[3].size == 0

            assert arc.read("bg01.bmp") == bmp_data
            assert arc.read("opening.scr") == scr_data
            assert arc.read("chapter1.snr") == snr_data
            assert arc.read("empty.bin") == empty_data

    def test_synthetic_index_first_layout(self, tmp_path: Path) -> None:
        raw = b"INDEX_FIRST_DATA_" * 10
        arc_path = tmp_path / "idx_first.tlz"
        arc_path.write_bytes(_build_tlz([("voice.bin", raw, True)], index_first=True))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "TLZ"
            assert [e.name for e in arc.entries()] == ["voice.bin"]
            assert arc.read("voice.bin") == raw

    def test_create_and_read_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        a_bytes = b"BM" + bytes(range(64))
        b_bytes = b"Dialogue line 1\r\nDialogue line 2\r\n" * 4
        c_name = "背景01.bmp"
        c_bytes = b"BM_JP_PAYLOAD"

        (src_dir / "bg.bmp").write_bytes(a_bytes)
        (src_dir / "main.scr").write_bytes(b_bytes)
        (src_dir / c_name).write_bytes(c_bytes)

        arc_path = tmp_path / "created.tlz"
        with garex.create_archive(
            arc_path,
            ["bg.bmp", "main.scr", c_name],
            base_dir=src_dir,
            format="TLZ",
            backend="native",
        ) as created:
            assert created.format == "TLZ"
            assert len(created) == 3

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "TLZ"
            assert [e.name for e in arc.entries()] == ["bg.bmp", "main.scr", c_name]
            assert arc.read("bg.bmp") == a_bytes
            assert arc.read("main.scr") == b_bytes
            assert arc.read(c_name) == c_bytes

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = get_native_format("TLZ")
        assert fmt is not None

        with pytest.raises(ValueError):
            with open(tmp_path / "empty.tlz", "wb") as out:
                fmt.create(out, [], base_dir=tmp_path)

        long_name = "a" * (MAX_NAME_LENGTH + 1) + ".bin"
        with pytest.raises(ValueError):
            with open(tmp_path / "long.tlz", "wb") as out:
                fmt.create(out, [long_name], base_dir=tmp_path)

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = get_native_format("TLZ")
        assert fmt is not None

        # Truncated header
        p1 = tmp_path / "trunc.tlz"
        p1.write_bytes(b"TLZ1\x01\x02")
        with BinaryReader.open_file(p1) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p1)

        # Bad magic
        p2 = tmp_path / "bad_magic.tlz"
        p2.write_bytes(struct.pack("<4sIII", b"BAD!", 0x10, 0, 1) + b"\x00" * 24)
        with BinaryReader.open_file(p2) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p2)

        # Invalid counts
        for label, count in (("zero", 0), ("neg", -1), ("huge", 0x40000)):
            p = tmp_path / f"{label}.tlz"
            p.write_bytes(struct.pack("<4sIIi", TLZ_MAGIC, 0x10, 0, count) + b"\x00" * 24)
            with BinaryReader.open_file(p) as reader:
                with pytest.raises(CorruptArchiveError):
                    fmt.list_entries(reader, p)

        # index_offset out of range
        for label, idx_off in (("low", 4), ("eof", 0x20), ("past", 0x99)):
            p = tmp_path / f"idx_{label}.tlz"
            p.write_bytes(struct.pack("<4sIII", TLZ_MAGIC, idx_off, 0, 1) + b"\x00" * 16)
            with BinaryReader.open_file(p) as reader:
                with pytest.raises(CorruptArchiveError):
                    fmt.list_entries(reader, p)

        # Truncated entry header in index
        p_trunc_idx = tmp_path / "trunc_idx.tlz"
        p_trunc_idx.write_bytes(struct.pack("<4sIII", TLZ_MAGIC, 0x10, 0, 1) + b"\x00" * 8)
        with BinaryReader.open_file(p_trunc_idx) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_trunc_idx)

        # name_length == 0 and > 0x100
        for label, name_len in (("zero", 0), ("toolong", MAX_NAME_LENGTH + 1)):
            p = tmp_path / f"name_{label}.tlz"
            hdr = struct.pack("<4sIII", TLZ_MAGIC, 0x10, 0, 1)
            rec = struct.pack("<IIII", 4, 4, 0x24, name_len)
            p.write_bytes(hdr + rec + b"abcd")
            with BinaryReader.open_file(p) as reader:
                with pytest.raises(CorruptArchiveError):
                    fmt.list_entries(reader, p)

        # name_length past EOF
        p_name_eof = tmp_path / "name_eof.tlz"
        p_name_eof.write_bytes(
            struct.pack("<4sIII", TLZ_MAGIC, 0x10, 0, 1)
            + struct.pack("<IIII", 4, 4, 0x10, 32)
            + b"abc"
        )
        with BinaryReader.open_file(p_name_eof) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_name_eof)

        # Empty decoded name (all NULs)
        p_empty_name = tmp_path / "empty_name.tlz"
        p_empty_name.write_bytes(
            struct.pack("<4sIII", TLZ_MAGIC, 0x10, 0, 1)
            + struct.pack("<IIII", 4, 4, 0x24, 4)
            + b"\x00\x00\x00\x00"
            + b"data"
        )
        with BinaryReader.open_file(p_empty_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_empty_name)

        # Entry extending past EOF
        p_eof = tmp_path / "entry_eof.tlz"
        p_eof.write_bytes(
            struct.pack("<4sIII", TLZ_MAGIC, 0x10, 0, 1)
            + struct.pack("<IIII", 100, 100, 0x25, 5)
            + b"a.bin"
            + b"1234"
        )
        with BinaryReader.open_file(p_eof) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_eof)

        # Truncated LZSS payload producing fewer bytes than unpacked_size
        short_lzss = _lzss_compress(b"SHORT")
        hdr = struct.pack("<4sIII", TLZ_MAGIC, 0x10 + len(short_lzss), 0, 1)
        rec = struct.pack("<IIII", 64, len(short_lzss), 0x10, 5) + b"a.scr"
        p_short = tmp_path / "short_lzss.tlz"
        p_short.write_bytes(hdr + short_lzss + rec)
        with BinaryReader.open_file(p_short) as reader:
            _, entries = fmt.list_entries(reader, p_short)
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, entries[0])

        # read_entry with out-of-bounds synthetic Entry
        valid_bytes = _build_tlz([("ok.bin", b"1234", False)])
        with BinaryReader(valid_bytes) as reader:
            bad_entry = Entry(name="ok.bin", size=999, packed_size=None, offset=0x10, type="")
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, bad_entry)

    @pytest.mark.bridge
    def test_bridge_parity_tlz(self, tmp_path: Path) -> None:
        raw_bmp = b"BM" + b"\xAA\xBB\xCC\xDD" * 16
        raw_scr = b"OTEMOTO_SCRIPT_LINE\r\n" * 10
        arc_path = tmp_path / "parity.tlz"
        arc_path.write_bytes(
            _build_tlz(
                [
                    ("bg.bmp", raw_bmp, False),
                    ("scene.scr", raw_scr, True),
                ]
            )
        )

        try:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert bridge_arc.format == "TLZ"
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
            pytest.skip("GARbro bridge does not support TLZ in this environment")
