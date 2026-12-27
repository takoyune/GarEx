"""Integration and hardening tests for pure-Python C's ware DAT/ARC2 decoder and creator."""

from __future__ import annotations

import dataclasses
import os
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

ARC2_MAGIC = b"arc2"
HEADER_SIZE = 0x0C
ENTRY_SIZE = 0x20


def _encrypt_arc2(data: bytes, key1: int, key2: int) -> bytes:
    """Encrypt bytes with the C's ware ARC2 Fibonacci additive uint32 stream."""
    if (key1 | key2) == 0:
        return data
    orig_len = len(data)
    padded_len = (orig_len + 3) & ~3
    buf = bytearray(data)
    if padded_len > orig_len:
        buf.extend(b"\x00" * (padded_len - orig_len))
    k1 = key1 & 0xFFFFFFFF
    k2 = key2 & 0xFFFFFFFF
    for pos in range(0, padded_len, 4):
        key_sum = (k1 + k2) & 0xFFFFFFFF
        word = struct.unpack_from("<I", buf, pos)[0]
        struct.pack_into("<I", buf, pos, (word + key_sum) & 0xFFFFFFFF)
        k1 = k2
        k2 = key_sum
    return bytes(buf[:orig_len])


def _build_arc2(
    entries: list[tuple[str, bytes, int, int]],
    *,
    index_at_end: bool = False,
    encoding: str = "cp932",
) -> bytes:
    """Build a valid synthetic DAT/ARC2 archive.

    Each entry is ``(name, plain_payload, key1, key2)``.
    """
    count = len(entries)
    index = bytearray()
    payloads = bytearray()

    if index_at_end:
        cursor = HEADER_SIZE
        for name, plain, key1, key2 in entries:
            raw_name = name.encode(encoding).ljust(0x10, b"\x00")
            enc = _encrypt_arc2(plain, key1, key2)
            index += struct.pack("<16sIIII", raw_name, cursor, len(plain), key1, key2)
            payloads += enc
            cursor += len(enc)
        index_offset = cursor
        header = struct.pack("<4siI", ARC2_MAGIC, count, index_offset)
        return header + bytes(payloads) + bytes(index)

    index_offset = HEADER_SIZE
    cursor = HEADER_SIZE + count * ENTRY_SIZE
    for name, plain, key1, key2 in entries:
        raw_name = name.encode(encoding).ljust(0x10, b"\x00")
        enc = _encrypt_arc2(plain, key1, key2)
        index += struct.pack("<16sIIII", raw_name, cursor, len(plain), key1, key2)
        payloads += enc
        cursor += len(enc)
    header = struct.pack("<4siI", ARC2_MAGIC, count, index_offset)
    return header + bytes(index) + bytes(payloads)


def _build_raw_arc2(
    count: int,
    index_offset: int,
    records: list[tuple[bytes, int, int, int, int]],
    payload: bytes = b"",
    *,
    magic: bytes = ARC2_MAGIC,
) -> bytes:
    """Build an ARC2 archive with arbitrary (possibly corrupt) fields."""
    header = struct.pack("<4siI", magic, count, index_offset)
    index = bytearray()
    for name, offset, size, key1, key2 in records:
        index += struct.pack("<16sIIII", name.ljust(0x10, b"\x00")[:0x10], offset, size, key1, key2)
    return header + bytes(index) + payload


class TestNativeDatArc2:
    """Test suite for C's ware DAT/ARC2 native format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("DAT/ARC2")
        assert fmt is not None
        assert fmt.tag == "DAT/ARC2"
        assert fmt.can_write is True
        assert get_native_format("CSWARE/ARC2") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/ARC2")
        assert fmt is not None
        backend = NativeBackend()

        # Wrong magic
        wrong_magic = tmp_path / "wrong.dat"
        wrong_magic.write_bytes(
            _build_raw_arc2(1, HEADER_SIZE, [(b"a.bin", HEADER_SIZE + ENTRY_SIZE, 4, 0, 0)], b"1234", magic=b"NOPE")
        )
        with BinaryReader.open_file(wrong_magic) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(wrong_magic) is None

        # Random bytes
        rand_file = tmp_path / "random.dat"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)

        # Truncated header (< 12 bytes)
        tiny_file = tmp_path / "tiny.dat"
        tiny_file.write_bytes(b"arc2\x01\x00\x00\x00")
        with BinaryReader.open_file(tiny_file) as reader:
            assert not fmt.probe(reader)

        # Zero count
        zero_count = tmp_path / "zero.dat"
        zero_count.write_bytes(_build_raw_arc2(0, HEADER_SIZE, []))
        with BinaryReader.open_file(zero_count) as reader:
            assert not fmt.probe(reader)

        # Negative count
        neg_count = tmp_path / "neg.dat"
        neg_count.write_bytes(_build_raw_arc2(-1, HEADER_SIZE, []))
        with BinaryReader.open_file(neg_count) as reader:
            assert not fmt.probe(reader)

        # Insane count (>= 0x40000)
        huge_count = tmp_path / "huge.dat"
        huge_count.write_bytes(_build_raw_arc2(0x40000, HEADER_SIZE, []))
        with BinaryReader.open_file(huge_count) as reader:
            assert not fmt.probe(reader)

        # index_offset inside header
        bad_idx_low = tmp_path / "idx_low.dat"
        bad_idx_low.write_bytes(
            _build_raw_arc2(1, 4, [(b"a.bin", HEADER_SIZE + ENTRY_SIZE, 4, 0, 0)], b"1234")
        )
        with BinaryReader.open_file(bad_idx_low) as reader:
            assert not fmt.probe(reader)

        # index_offset past EOF
        bad_idx_eof = tmp_path / "idx_eof.dat"
        bad_idx_eof.write_bytes(_build_raw_arc2(1, 9999, [], b""))
        with BinaryReader.open_file(bad_idx_eof) as reader:
            assert not fmt.probe(reader)

        # Truncated index table
        trunc_idx = tmp_path / "trunc_idx.dat"
        trunc_idx.write_bytes(
            _build_raw_arc2(4, HEADER_SIZE, [(b"a.bin", HEADER_SIZE + ENTRY_SIZE * 4, 4, 0, 0)], b"1234")
        )
        with BinaryReader.open_file(trunc_idx) as reader:
            assert not fmt.probe(reader)

        # First entry out of bounds
        bad_entry = tmp_path / "bad_entry.dat"
        bad_entry.write_bytes(
            _build_raw_arc2(1, HEADER_SIZE, [(b"a.bin", HEADER_SIZE + ENTRY_SIZE, 999, 0, 0)], b"1234")
        )
        with BinaryReader.open_file(bad_entry) as reader:
            assert not fmt.probe(reader)

        # Empty first entry name
        empty_name = tmp_path / "empty_name.dat"
        empty_name.write_bytes(
            _build_raw_arc2(1, HEADER_SIZE, [(b"", HEADER_SIZE + ENTRY_SIZE, 4, 0, 0)], b"1234")
        )
        with BinaryReader.open_file(empty_name) as reader:
            assert not fmt.probe(reader)

    def test_synthetic_open_list_read_encrypted_and_plain(self, tmp_path: Path) -> None:
        png_data = b"\x89PNG\r\n\x1a\n" + b"image-payload-abc"
        ogg_data = b"OggS" + b"\x01\x02\x03\x04\x05" * 3  # non-multiple of 4
        plain_data = b"BM" + b"\x00" * 10
        empty_data = b""

        arc_path = tmp_path / "sample.dat"
        arc_path.write_bytes(
            _build_arc2(
                [
                    ("title.png", png_data, 0x12345678, 0x9ABCDEF0),
                    ("bgm.ogg", ogg_data, 0x13579BDF, 0x2468ACE0),
                    ("raw.bmp", plain_data, 0, 0),
                    ("empty.bin", empty_data, 0x11111111, 0x22222222),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/ARC2"
            assert len(arc) == 4
            entries = arc.entries()
            assert [e.name for e in entries] == ["title.png", "bgm.ogg", "raw.bmp", "empty.bin"]
            assert entries[0].type == "image"
            assert entries[1].type == "audio"
            assert entries[2].type == "image"

            assert arc.read("title.png") == png_data
            assert arc.read("bgm.ogg") == ogg_data
            assert arc.read("raw.bmp") == plain_data
            assert arc.read("empty.bin") == empty_data

    def test_synthetic_index_at_end_and_dedup(self, tmp_path: Path) -> None:
        first_payload = b"first entry wins!"
        dup_payload = b"duplicate ignored"
        arc_path = tmp_path / "tail_idx.arc"
        arc_path.write_bytes(
            _build_arc2(
                [
                    ("dup.bin", first_payload, 0x10203040, 0x05060708),
                    ("dup.bin", dup_payload, 0x11111111, 0x22222222),
                    ("other.txt", b"hello arc2", 0, 0),
                ],
                index_at_end=True,
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/ARC2"
            entries = arc.entries()
            assert [e.name for e in entries] == ["dup.bin", "other.txt"]
            assert arc.read("dup.bin") == first_payload
            assert arc.read("other.txt") == b"hello arc2"

    def test_read_entry_without_prior_list(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/ARC2")
        assert fmt is not None
        payload = b"standalone decrypt test 123"
        arc_path = tmp_path / "standalone.dat"
        arc_path.write_bytes(_build_arc2([("enc.bin", payload, 0xDEADBEEF, 0xCAFEBABE)]))

        with BinaryReader.open_file(arc_path) as reader:
            _, entries = fmt.list_entries(reader, arc_path)
            reader.cache.clear()
            assert fmt.read_entry(reader, entries[0]) == payload

    def test_create_and_read_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        a_data = b"Alpha ARC2 payload 12345"
        b_data = b"Beta binary \x00\x01\x02\x03\xfe\xff"
        c_data = b""
        (src_dir / "alpha.txt").write_bytes(a_data)
        (src_dir / "beta.bin").write_bytes(b_data)
        (src_dir / "empty.dat").write_bytes(c_data)

        arc_path = tmp_path / "created.dat"
        with garex.create_archive(
            arc_path,
            ["alpha.txt", "beta.bin", "empty.dat"],
            base_dir=src_dir,
            format="CSWARE/ARC2",
            backend="native",
        ) as created:
            assert created.format == "DAT/ARC2"
            assert len(created) == 3

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/ARC2"
            assert [e.name for e in arc.entries()] == ["alpha.txt", "beta.bin", "empty.dat"]
            assert arc.read("alpha.txt") == a_data
            assert arc.read("beta.bin") == b_data
            assert arc.read("empty.dat") == c_data

    def test_corrupt_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/ARC2")
        assert fmt is not None

        # Wrong magic
        bad_magic = tmp_path / "bad_magic.dat"
        bad_magic.write_bytes(
            _build_raw_arc2(1, HEADER_SIZE, [(b"a.bin", HEADER_SIZE + ENTRY_SIZE, 4, 0, 0)], b"abcd", magic=b"XXXX")
        )
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Truncated header
        short_hdr = tmp_path / "short.dat"
        short_hdr.write_bytes(b"arc2\x01")
        with BinaryReader.open_file(short_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short_hdr)

        # Insane count
        insane_cnt = tmp_path / "insane.dat"
        insane_cnt.write_bytes(_build_raw_arc2(0x50000, HEADER_SIZE, []))
        with BinaryReader.open_file(insane_cnt) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, insane_cnt)

        # Entry overlaps index table
        overlap = tmp_path / "overlap.dat"
        overlap.write_bytes(
            _build_raw_arc2(1, HEADER_SIZE, [(b"a.bin", HEADER_SIZE, 8, 0, 0)], b"12345678")
        )
        with BinaryReader.open_file(overlap) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, overlap)

        # Entry offset + size past EOF
        oob = tmp_path / "oob.dat"
        oob.write_bytes(
            _build_raw_arc2(1, HEADER_SIZE, [(b"a.bin", HEADER_SIZE + ENTRY_SIZE, 100, 0, 0)], b"short")
        )
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # Empty name
        empty_name = tmp_path / "empty_name.dat"
        empty_name.write_bytes(
            _build_raw_arc2(1, HEADER_SIZE, [(b"\x00abc", HEADER_SIZE + ENTRY_SIZE, 4, 0, 0)], b"1234")
        )
        with BinaryReader.open_file(empty_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name)

        # read_entry out-of-bounds
        valid_path = tmp_path / "valid.dat"
        valid_path.write_bytes(_build_arc2([("ok.bin", b"1234", 0, 0)]))
        with BinaryReader.open_file(valid_path) as reader:
            _, entries = fmt.list_entries(reader, valid_path)
            bad = dataclasses.replace(entries[0], size=9999)
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, bad)

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/ARC2")
        assert fmt is not None

        out = tmp_path / "invalid.dat"
        with open(out, "wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, [], base_dir=tmp_path)

        long_name = "a" * 17 + ".bin"
        (tmp_path / long_name).write_bytes(b"x")
        with open(out, "wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, [long_name], base_dir=tmp_path)

        (tmp_path / "dup.bin").write_bytes(b"x")
        with open(out, "wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, ["dup.bin", "dup.bin"], base_dir=tmp_path)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        p0 = b"bridge parity payload A"
        p1 = b"bridge parity payload B" * 4
        arc_path = tmp_path / "parity.dat"
        arc_path.write_bytes(
            _build_arc2(
                [
                    ("first.txt", p0, 0x12345678, 0x87654321),
                    ("second.bin", p1, 0, 0),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "DAT/ARC2"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert be.size == ne.size
                assert bridge_arc.read(be.name) == native_data[ne.name]
