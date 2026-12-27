"""Integration and hardening tests for pure-Python Taskforce DAT/TASKFORCE decoder and creator."""

from __future__ import annotations

import dataclasses
import os
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE, BinaryReader
from garex.errors import CorruptArchiveError

TSKF_MAGIC = b"tskf"
ORCE_SUBMAGIC = b"orce"
HEADER_SIZE = 0x0C
NAME_FIELD_SIZE = 0x100
ENTRY_RECORD_SIZE = 0x10C


def _lzss_encode_literals(data: bytes) -> bytes:
    """Encode bytes as a valid Okumura 1989 LZSS stream using literal flags only."""
    out = bytearray()
    for i in range(0, len(data), 8):
        chunk = data[i : i + 8]
        flag = (1 << len(chunk)) - 1
        out.append(flag)
        out.extend(chunk)
    return bytes(out)


def _lzss_encode_repeated_abc(repeats: int) -> bytes:
    """Encode b'ABCD' * repeats using an LZSS ring-buffer backreference.

    Uses standard Okumura 1989 defaults: frame_size=0x1000, frame_init_pos=0xFEE, frame_fill=0.
    The first 4 bytes ('ABCD') are written as literals at frame indices 0xFEE..0xFF1.
    Remaining bytes copy from offset 0xFEE with lengths up to 18 bytes.
    """
    if repeats <= 1:
        return _lzss_encode_literals(b"ABCD" * repeats)

    out = bytearray()
    # Control byte: bits 0..3 are literals ('A','B','C','D'); remaining bits are backreferences.
    remaining = (repeats - 1) * 4
    tokens: list[tuple[bool, bytes]] = [(True, bytes([b])) for b in b"ABCD"]
    src_pos = 0
    while remaining > 0:
        count = min(18, remaining)
        if count < 3:
            for j in range(count):
                tokens.append((True, bytes([b"ABCD"[(src_pos + j) & 3]])))
            src_pos += count
            remaining -= count
        else:
            offset = (0xFEE + (src_pos & 3)) & 0xFFF
            lo = offset & 0xFF
            hi = ((offset >> 4) & 0xF0) | ((count - 3) & 0x0F)
            tokens.append((False, bytes([lo, hi])))
            src_pos += count
            remaining -= count

    for i in range(0, len(tokens), 8):
        group = tokens[i : i + 8]
        ctl = 0
        payload = bytearray()
        for bit_idx, (is_lit, tok) in enumerate(group):
            if is_lit:
                ctl |= 1 << bit_idx
            payload.extend(tok)
        out.append(ctl)
        out.extend(payload)
    return bytes(out)


def _build_tskf(
    entries: list[tuple[str, bytes, int]],
    *,
    encoding: str = "cp932",
) -> bytes:
    """Build a valid synthetic DAT/TASKFORCE archive.

    Each tuple is ``(name, stored_payload, unpacked_size)``.
    """
    count = len(entries)
    data_start = HEADER_SIZE + count * ENTRY_RECORD_SIZE
    header = struct.pack("<4s4si", TSKF_MAGIC, ORCE_SUBMAGIC, count)

    index = bytearray()
    payloads = bytearray()
    cursor = data_start
    for name, stored_data, unpacked_size in entries:
        raw_name = name.encode(encoding).ljust(NAME_FIELD_SIZE, b"\x00")
        index += struct.pack("<256sIII", raw_name, cursor, unpacked_size, len(stored_data))
        payloads += stored_data
        cursor += len(stored_data)

    return header + bytes(index) + bytes(payloads)


def _build_raw_tskf(
    count: int,
    records: list[tuple[bytes, int, int, int]],
    payload: bytes = b"",
    *,
    magic: bytes = TSKF_MAGIC,
    sub_magic: bytes = ORCE_SUBMAGIC,
) -> bytes:
    """Build a DAT/TASKFORCE archive with arbitrary (possibly corrupt) fields."""
    header = struct.pack("<4s4si", magic, sub_magic, count)
    index = bytearray()
    for raw_name, offset, unpacked_size, packed_size in records:
        padded = raw_name.ljust(NAME_FIELD_SIZE, b"\x00")[:NAME_FIELD_SIZE]
        index += struct.pack("<256sIII", padded, offset, unpacked_size, packed_size)
    return header + bytes(index) + payload


class TestNativeDatTaskforce:
    """Test suite for Taskforce DAT/TASKFORCE native format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("DAT/TASKFORCE")
        assert fmt is not None
        assert fmt.tag == "DAT/TASKFORCE"
        assert fmt.extensions == ("dat",)
        assert fmt.can_write is True
        assert get_native_format("TASKFORCE") is fmt
        assert get_native_format("TSKF") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/TASKFORCE")
        assert fmt is not None
        backend = NativeBackend()
        data_start = HEADER_SIZE + ENTRY_RECORD_SIZE

        # Wrong primary magic
        wrong_magic = tmp_path / "wrong_magic.dat"
        wrong_magic.write_bytes(
            _build_raw_tskf(1, [(b"a.bin", data_start, 4, 4)], b"1234", magic=b"NOPE")
        )
        with BinaryReader.open_file(wrong_magic) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(wrong_magic) is None

        # Wrong sub-magic
        wrong_sub = tmp_path / "wrong_sub.dat"
        wrong_sub.write_bytes(
            _build_raw_tskf(1, [(b"a.bin", data_start, 4, 4)], b"1234", sub_magic=b"XXXX")
        )
        with BinaryReader.open_file(wrong_sub) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(wrong_sub) is None

        # Random bytes
        rand_file = tmp_path / "random.dat"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)

        # Truncated header (< 0x0C bytes)
        tiny_file = tmp_path / "tiny.dat"
        tiny_file.write_bytes(b"tskforce")
        with BinaryReader.open_file(tiny_file) as reader:
            assert not fmt.probe(reader)

        # Zero count
        zero_count = tmp_path / "zero.dat"
        zero_count.write_bytes(_build_raw_tskf(0, []))
        with BinaryReader.open_file(zero_count) as reader:
            assert not fmt.probe(reader)

        # Negative count
        neg_count = tmp_path / "neg.dat"
        neg_count.write_bytes(_build_raw_tskf(-1, []))
        with BinaryReader.open_file(neg_count) as reader:
            assert not fmt.probe(reader)

        # Insane count (>= 0x40000)
        huge_count = tmp_path / "huge.dat"
        huge_count.write_bytes(_build_raw_tskf(0x40000, []))
        with BinaryReader.open_file(huge_count) as reader:
            assert not fmt.probe(reader)

        # Index table truncated past EOF
        trunc_idx = tmp_path / "trunc_idx.dat"
        trunc_idx.write_bytes(_build_raw_tskf(4, [(b"a.bin", data_start, 4, 4)], b"1234"))
        with BinaryReader.open_file(trunc_idx) as reader:
            assert not fmt.probe(reader)

        # First entry out of bounds
        bad_entry = tmp_path / "bad_entry.dat"
        bad_entry.write_bytes(_build_raw_tskf(1, [(b"a.bin", data_start, 999, 999)], b"1234"))
        with BinaryReader.open_file(bad_entry) as reader:
            assert not fmt.probe(reader)

        # First entry overlaps index table
        overlap_entry = tmp_path / "overlap_entry.dat"
        overlap_entry.write_bytes(_build_raw_tskf(1, [(b"a.bin", 0x10, 4, 4)], b"1234"))
        with BinaryReader.open_file(overlap_entry) as reader:
            assert not fmt.probe(reader)

        # Empty first entry name
        empty_name = tmp_path / "empty_name.dat"
        empty_name.write_bytes(_build_raw_tskf(1, [(b"\x00", data_start, 4, 4)], b"1234"))
        with BinaryReader.open_file(empty_name) as reader:
            assert not fmt.probe(reader)

    def test_synthetic_open_list_read_unpacked_and_lzss(self, tmp_path: Path) -> None:
        raw_text = b"Hello Taskforce archive!\n"
        lit_plain = b"Simple literal LZSS stream 0123456789"
        lit_packed = _lzss_encode_literals(lit_plain)
        # Ensure packed size differs from unpacked size so IsPacked is True.
        assert len(lit_packed) != len(lit_plain)

        rep_plain = b"ABCD" * 20  # 80 bytes
        rep_packed = _lzss_encode_repeated_abc(20)
        assert len(rep_packed) < len(rep_plain)

        jp_name = "音声/テスト.ogg"
        jp_data = b"OggS" + b"\x00\x01\x02\x03" * 4

        arc_path = tmp_path / "sample.dat"
        arc_path.write_bytes(
            _build_tskf(
                [
                    ("scripts\\intro.txt", raw_text, len(raw_text)),
                    ("data/literal.bin", lit_packed, len(lit_plain)),
                    ("gfx/pattern.bmp", rep_packed, len(rep_plain)),
                    ("empty.bin", b"", 0),
                    (jp_name, jp_data, len(jp_data)),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/TASKFORCE"
            assert len(arc) == 5
            entries = arc.entries()

            assert [e.name for e in entries] == [
                "scripts/intro.txt",
                "data/literal.bin",
                "gfx/pattern.bmp",
                "empty.bin",
                jp_name,
            ]
            assert entries[0].type == "script"
            assert entries[0].packed_size is None
            assert entries[1].packed_size == len(lit_packed)
            assert entries[1].size == len(lit_plain)
            assert entries[2].type == "image"
            assert entries[2].packed_size == len(rep_packed)
            assert entries[2].size == len(rep_plain)
            assert entries[3].size == 0
            assert entries[4].type == "audio"

            assert arc.read("scripts/intro.txt") == raw_text
            assert arc.read("data/literal.bin") == lit_plain
            assert arc.read("gfx/pattern.bmp") == rep_plain
            assert arc.read("empty.bin") == b""
            assert arc.read(jp_name) == jp_data

    def test_create_and_read_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        (src_dir / "sub").mkdir(parents=True)

        a_data = b"Taskforce stored payload A"
        b_data = b"\x89PNG\r\n\x1a\n" + b"taskforce-img" * 3
        c_data = b""
        (src_dir / "alpha.txt").write_bytes(a_data)
        (src_dir / "sub" / "beta.png").write_bytes(b_data)
        (src_dir / "empty.dat").write_bytes(c_data)

        arc_path = tmp_path / "created.dat"
        with garex.create_archive(
            arc_path,
            ["alpha.txt", "sub/beta.png", "empty.dat"],
            base_dir=src_dir,
            format="TSKF",
            backend="native",
        ) as created:
            assert created.format == "DAT/TASKFORCE"
            assert len(created) == 3

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/TASKFORCE"
            entries = arc.entries()
            assert [e.name for e in entries] == ["alpha.txt", "sub/beta.png", "empty.dat"]
            assert all(e.packed_size is None for e in entries)
            assert arc.read("alpha.txt") == a_data
            assert arc.read("sub/beta.png") == b_data
            assert arc.read("empty.dat") == c_data
            assert entries[1].type == "image"

    def test_corrupt_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/TASKFORCE")
        assert fmt is not None
        data_start = HEADER_SIZE + ENTRY_RECORD_SIZE

        # Wrong primary magic
        bad_magic = tmp_path / "bad_magic.dat"
        bad_magic.write_bytes(
            _build_raw_tskf(1, [(b"a.bin", data_start, 4, 4)], b"abcd", magic=b"XXXX")
        )
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Wrong sub-magic
        bad_sub = tmp_path / "bad_sub.dat"
        bad_sub.write_bytes(
            _build_raw_tskf(1, [(b"a.bin", data_start, 4, 4)], b"abcd", sub_magic=b"NOPE")
        )
        with BinaryReader.open_file(bad_sub) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_sub)

        # Truncated header
        short_hdr = tmp_path / "short.dat"
        short_hdr.write_bytes(b"tskf")
        with BinaryReader.open_file(short_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short_hdr)

        # Insane count
        insane_cnt = tmp_path / "insane.dat"
        insane_cnt.write_bytes(_build_raw_tskf(0x50000, []))
        with BinaryReader.open_file(insane_cnt) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, insane_cnt)

        # Truncated index table
        trunc_idx = tmp_path / "trunc_idx.dat"
        trunc_idx.write_bytes(_build_raw_tskf(3, [(b"a.bin", data_start, 4, 4)], b"1234"))
        with BinaryReader.open_file(trunc_idx) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_idx)

        # Offset overlaps index table
        overlap = tmp_path / "overlap.dat"
        overlap.write_bytes(_build_raw_tskf(1, [(b"a.bin", HEADER_SIZE, 4, 4)], b"1234"))
        with BinaryReader.open_file(overlap) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, overlap)

        # Offset + packed_size extends beyond EOF
        oob = tmp_path / "oob.dat"
        oob.write_bytes(_build_raw_tskf(1, [(b"a.bin", data_start, 100, 100)], b"short"))
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # Empty entry name
        empty_name = tmp_path / "empty_name.dat"
        empty_name.write_bytes(_build_raw_tskf(1, [(b"\x00", data_start, 4, 4)], b"1234"))
        with BinaryReader.open_file(empty_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name)

        # read_entry out-of-bounds
        valid_path = tmp_path / "valid.dat"
        valid_path.write_bytes(_build_tskf([("ok.bin", b"1234", 4)]))
        with BinaryReader.open_file(valid_path) as reader:
            _, entries = fmt.list_entries(reader, valid_path)
            bad = dataclasses.replace(entries[0], size=9999)
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, bad)

        # read_entry oversized unpacked_size on packed entry
        packed_path = tmp_path / "packed.dat"
        packed_path.write_bytes(_build_tskf([("p.bin", _lzss_encode_literals(b"abc"), 3)]))
        with BinaryReader.open_file(packed_path) as reader:
            _, entries = fmt.list_entries(reader, packed_path)
            huge = dataclasses.replace(entries[0], size=DEFAULT_MAX_DECOMPRESS_SIZE + 1)
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, huge)

        # Truncated LZSS stream producing fewer bytes than unpacked_size
        trunc_lzss = tmp_path / "trunc_lzss.dat"
        trunc_lzss.write_bytes(_build_tskf([("short.bin", _lzss_encode_literals(b"ab"), 10)]))
        with BinaryReader.open_file(trunc_lzss) as reader:
            _, entries = fmt.list_entries(reader, trunc_lzss)
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, entries[0])

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/TASKFORCE")
        assert fmt is not None

        out = tmp_path / "invalid.dat"
        with open(out, "wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, [], base_dir=tmp_path)

        too_long = "a" * (NAME_FIELD_SIZE + 1) + ".bin"
        with open(out, "wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, [too_long], base_dir=tmp_path)

        with open(out, "wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, ["bad\x00name.bin"], base_dir=tmp_path)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        p0 = b"bridge parity stored payload"
        p1 = b"ABCD" * 16
        p1_packed = _lzss_encode_repeated_abc(16)
        arc_path = tmp_path / "parity.dat"
        arc_path.write_bytes(
            _build_tskf(
                [
                    ("first.txt", p0, len(p0)),
                    ("sub/second.bin", p1_packed, len(p1)),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "DAT/TASKFORCE"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert be.size == ne.size
                assert bridge_arc.read(be.name) == native_data[ne.name]
