"""Integration and differential tests for pure-Python LiveMaker DAT/vf archive decoder."""

from __future__ import annotations

import hashlib
import struct
import zlib
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

_VF_MAGIC = b"vff\x00"
_NAME_SEED = 0x75D6EE39
_SCRAMBLE_XOR = 0xF8EA


def _i32(value: int) -> int:
    value &= 0xFFFFFFFF
    return value - 0x100000000 if value & 0x80000000 else value


class _RefTpRandom:
    def __init__(self, seed: int) -> None:
        self.seed = seed & 0xFFFFFFFF
        self.current = 0

    def next_u32(self) -> int:
        self.current = (self.current + ((self.current << 2) & 0xFFFFFFFF)) & 0xFFFFFFFF
        self.current = (self.current + self.seed) & 0xFFFFFFFF
        return self.current

    def reset(self) -> None:
        self.current = 0


class _RefTpScramble:
    def __init__(self, seed: int) -> None:
        self.state = [0] * 5
        h = (seed & 0xFFFFFFFF) if (seed & 0xFFFFFFFF) != 0 else 0xFFFFFFFF
        for i in range(5):
            h = (h ^ ((h << 13) & 0xFFFFFFFF)) & 0xFFFFFFFF
            h = (h ^ (h >> 17)) & 0xFFFFFFFF
            h = (h ^ ((h << 5) & 0xFFFFFFFF)) & 0xFFFFFFFF
            self.state[i] = h
        for _ in range(19):
            self.next_u32()

    def next_u32(self) -> int:
        s = self.state
        v = (
            2111111111 * s[3]
            + 1492 * s[2]
            + 1776 * s[1]
            + 5115 * s[0]
            + s[4]
        ) & 0xFFFFFFFFFFFFFFFF
        s[3] = s[2]
        s[2] = s[1]
        s[1] = s[0]
        s[4] = (v >> 32) & 0xFFFFFFFF
        s[0] = v & 0xFFFFFFFF
        return s[0]

    def get_int32(self, first: int, last: int) -> int:
        num = float(self.next_u32()) / 0x100000000
        return first + int(num * (last - first + 1))


def _ref_random_sequence(count: int, seed: int) -> list[int]:
    tp = _RefTpScramble(seed)
    order = list(range(count))
    seq = [0] * count
    i = 0
    while len(order) > 1:
        n = tp.get_int32(0, len(order) - 2)
        seq[order[n]] = i
        del order[n]
        i += 1
    seq[order[0]] = count - 1
    return seq


def _scramble_payload(plain: bytes, chunk_size: int, raw_seed: int) -> bytes:
    """Inverse of LiveMaker ReshuffleStream for building synthetic test archives."""
    if not plain:
        return struct.pack("<iI", chunk_size, raw_seed)
    seed = (raw_seed ^ _SCRAMBLE_XOR) & 0xFFFFFFFF
    total = len(plain)
    count = (total - 1) // chunk_size + 1
    out = bytearray(total)
    dst = 0
    for src_chunk in _ref_random_sequence(count, seed):
        pos = src_chunk * chunk_size
        length = min(chunk_size, total - pos)
        out[pos : pos + length] = plain[dst : dst + length]
        dst += length
    return struct.pack("<iI", chunk_size, raw_seed) + bytes(out)


def _encode_entry_payload(plain: bytes, flags: int, chunk_size: int = 16, raw_seed: int = 0x12345678) -> bytes:
    data = plain
    if flags in (0, 3):
        data = zlib.compress(data)
    if flags in (2, 3):
        data = _scramble_payload(data, chunk_size, raw_seed)
    return data


def _build_vf_index_and_body(
    entries: list[tuple[str, bytes, int]],
    data_base_offset: int,
    *,
    chunk_size: int = 16,
    raw_seed: int = 0x12345678,
) -> tuple[bytes, bytes, list[int]]:
    """Build (index_bytes, body_bytes, flags_list) for LiveMaker DAT/vf."""
    rnd = _RefTpRandom(_NAME_SEED)
    names_part = bytearray()
    payloads: list[bytes] = []
    flags_list: list[int] = []

    for name, plain, flags in entries:
        encoded_name = bytearray(name.encode("cp932"))
        for i in range(len(encoded_name)):
            encoded_name[i] ^= rnd.next_u32() & 0xFF
        names_part.extend(struct.pack("<I", len(encoded_name)))
        names_part.extend(encoded_name)
        payloads.append(_encode_entry_payload(plain, flags, chunk_size=chunk_size, raw_seed=raw_seed))
        flags_list.append(flags)

    rnd.reset()
    offsets_part = bytearray()
    cursor = data_base_offset
    for p in payloads:
        offsets_part.extend(struct.pack("<q", cursor ^ _i32(rnd.next_u32())))
        cursor += len(p)
    offsets_part.extend(struct.pack("<q", cursor ^ _i32(rnd.next_u32())))

    header = _VF_MAGIC + struct.pack("<Hi", 0x0064, len(entries))
    index_bytes = header + bytes(names_part) + bytes(offsets_part) + bytes(flags_list)
    body_bytes = b"".join(payloads)
    return index_bytes, body_bytes, flags_list


def _build_vf_archive(
    entries: list[tuple[str, bytes, int]],
    *,
    chunk_size: int = 16,
    raw_seed: int = 0x12345678,
) -> bytes:
    """Build a self-contained single-file LiveMaker .dat archive."""
    dummy_index, _, _ = _build_vf_index_and_body(entries, 0, chunk_size=chunk_size, raw_seed=raw_seed)
    index_bytes, body_bytes, _ = _build_vf_index_and_body(
        entries,
        len(dummy_index),
        chunk_size=chunk_size,
        raw_seed=raw_seed,
    )
    return index_bytes + body_bytes


def _build_vf_split_ext(
    entries: list[tuple[str, bytes, int]],
    *,
    chunk_size: int = 16,
    raw_seed: int = 0x12345678,
) -> tuple[bytes, bytes]:
    """Build a companion (.ext index, .dat body) archive pair."""
    index_bytes, body_bytes, _ = _build_vf_index_and_body(
        entries,
        0,
        chunk_size=chunk_size,
        raw_seed=raw_seed,
    )
    return index_bytes, body_bytes


class TestNativeLiveMakerVf:
    """Test suite for LiveMaker DAT/vf native format decoder."""

    def test_format_registration_and_aliases(self):
        fmt_primary = get_native_format("DAT/vf")
        assert fmt_primary is not None
        assert fmt_primary.tag == "DAT/vf"
        assert "dat" in fmt_primary.extensions
        assert "exe" in fmt_primary.extensions
        assert fmt_primary.can_write is False

        for alias in ("VF", "LIVEMAKER", "LIVEMAKER/VF"):
            assert get_native_format(alias) is fmt_primary

    def test_probe_rejects_invalid_and_truncated(self, tmp_path: Path):
        fmt = get_native_format("DAT/vf")
        assert fmt is not None

        random_file = tmp_path / "random.dat"
        random_file.write_bytes(b"\x13\x37\xCA\xFE" + b"\x00" * 64)
        with BinaryReader.open_file(random_file) as reader:
            assert fmt.probe(reader) is False

        wrong_ext = tmp_path / "sample.bin"
        wrong_ext.write_bytes(_build_vf_archive([("a.txt", b"hello", 1)]))
        with BinaryReader.open_file(wrong_ext) as reader:
            assert fmt.probe(reader) is False

        truncated = tmp_path / "truncated.dat"
        truncated.write_bytes(b"vff\x00\x64\x00")
        with BinaryReader.open_file(truncated) as reader:
            assert fmt.probe(reader) is False

        bad_count = tmp_path / "bad_count.dat"
        bad_count.write_bytes(_VF_MAGIC + struct.pack("<Hi", 0x0064, 0) + b"\x00" * 32)
        with BinaryReader.open_file(bad_count) as reader:
            assert fmt.probe(reader) is False

        huge_count = tmp_path / "huge_count.dat"
        huge_count.write_bytes(_VF_MAGIC + struct.pack("<Hi", 0x0064, 0x1000000) + b"\x00" * 32)
        with BinaryReader.open_file(huge_count) as reader:
            assert fmt.probe(reader) is False

    def test_corrupt_bounds_and_streams_raise(self, tmp_path: Path):
        fmt = get_native_format("DAT/vf")
        assert fmt is not None

        # Invalid name_length = 0
        bad_name_len = tmp_path / "bad_name_len.dat"
        bad_name_len.write_bytes(_VF_MAGIC + struct.pack("<HiI", 0x0064, 1, 0) + b"\x00" * 32)
        with BinaryReader.open_file(bad_name_len) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_name_len)

        # Out-of-bounds offset table
        oob_offset = tmp_path / "oob_offset.dat"
        rnd = _RefTpRandom(_NAME_SEED)
        enc_name = bytearray(b"a.bin")
        for i in range(len(enc_name)):
            enc_name[i] ^= rnd.next_u32() & 0xFF
        rnd.reset()
        header = _VF_MAGIC + struct.pack("<Hi", 0x0064, 1)
        offsets = struct.pack(
            "<qq",
            0 ^ _i32(rnd.next_u32()),
            99999 ^ _i32(rnd.next_u32()),
        )
        oob_offset.write_bytes(header + struct.pack("<I", len(enc_name)) + bytes(enc_name) + offsets + b"\x01")
        with BinaryReader.open_file(oob_offset) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_offset)

        # Corrupt zlib payload (flag = 0)
        bad_zlib_arc = tmp_path / "bad_zlib.dat"
        rnd = _RefTpRandom(_NAME_SEED)
        enc_name = bytearray(b"bad.bin")
        for i in range(len(enc_name)):
            enc_name[i] ^= rnd.next_u32() & 0xFF
        rnd.reset()
        garbage_payload = b"not valid zlib data at all!"
        prefix_len = 10 + 4 + len(enc_name) + 16 + 1
        offsets = struct.pack(
            "<qq",
            prefix_len ^ _i32(rnd.next_u32()),
            (prefix_len + len(garbage_payload)) ^ _i32(rnd.next_u32()),
        )
        bad_zlib_arc.write_bytes(
            _VF_MAGIC + struct.pack("<Hi", 0x0064, 1) + struct.pack("<I", len(enc_name)) + bytes(enc_name) + offsets + b"\x00" + garbage_payload
        )
        with BinaryReader.open_file(bad_zlib_arc) as reader:
            _, entries = fmt.list_entries(reader, bad_zlib_arc)
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, entries[0])

        # Scrambled entry with chunk_size <= 0 (flag = 2)
        bad_chunk_arc = tmp_path / "bad_chunk.dat"
        rnd = _RefTpRandom(_NAME_SEED)
        enc_name = bytearray(b"badchunk.bin")
        for i in range(len(enc_name)):
            enc_name[i] ^= rnd.next_u32() & 0xFF
        rnd.reset()
        bad_scrambled = struct.pack("<iI", 0, 0x11223344) + b"0123456789ABCDEF"
        prefix_len = 10 + 4 + len(enc_name) + 16 + 1
        offsets = struct.pack(
            "<qq",
            prefix_len ^ _i32(rnd.next_u32()),
            (prefix_len + len(bad_scrambled)) ^ _i32(rnd.next_u32()),
        )
        bad_chunk_arc.write_bytes(
            _VF_MAGIC + struct.pack("<Hi", 0x0064, 1) + struct.pack("<I", len(enc_name)) + bytes(enc_name) + offsets + b"\x02" + bad_scrambled
        )
        with BinaryReader.open_file(bad_chunk_arc) as reader:
            _, entries = fmt.list_entries(reader, bad_chunk_arc)
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, entries[0])

    def test_synthetic_all_flag_modes(self, tmp_path: Path):
        sample_entries = [
            ("script\\packed.lsb", b"Packed LiveMaker script! " * 8, 0),
            ("audio\\raw.wav", b"RIFF\x24\x00\x00\x00WAVEfmt " + bytes(range(48)), 1),
            ("data\\scrambled.bin", b"Scrambled payload without compression! " * 5, 2),
            ("image\\both.gal", b"Scrambled AND zlib-compressed image data! " * 10, 3),
        ]
        arc_path = tmp_path / "game.dat"
        arc_path.write_bytes(_build_vf_archive(sample_entries, chunk_size=13, raw_seed=0x89ABCDEF))

        arc = garex.open_archive(arc_path, backend="native")
        assert arc.info.format == "DAT/vf"
        assert arc.info.backend == "native"
        assert arc.info.count == len(sample_entries)

        entries = arc.entries()
        assert [e.name for e in entries] == [name for name, _, _ in sample_entries]

        out_dir = tmp_path / "extracted"
        arc.extract_all(out_dir)

        for name, expected, _ in sample_entries:
            out_path = out_dir / name.replace("\\", "/")
            assert out_path.read_bytes() == expected

    def test_companion_ext_index_mode(self, tmp_path: Path):
        sample_entries = [
            ("a.txt", b"Hello from companion .ext index!", 1),
            ("sub\\b.lsb", b"Compressed with companion index. " * 6, 0),
            ("sub\\c.bin", b"Scrambled+packed with companion .ext! " * 6, 3),
        ]
        ext_bytes, dat_bytes = _build_vf_split_ext(sample_entries, chunk_size=11, raw_seed=0xCAFEBABE)

        dat_path = tmp_path / "archive.dat"
        ext_path = tmp_path / "archive.ext"
        dat_path.write_bytes(dat_bytes)
        ext_path.write_bytes(ext_bytes)

        arc = garex.open_archive(dat_path, backend="native")
        assert arc.info.format == "DAT/vf"
        assert arc.info.count == len(sample_entries)

        out_dir = tmp_path / "extracted_ext"
        arc.extract_all(out_dir)

        for name, expected, _ in sample_entries:
            out_path = out_dir / name.replace("\\", "/")
            assert out_path.read_bytes() == expected

    def test_scrambled_short_entry_returns_empty(self, tmp_path: Path):
        fmt = get_native_format("DAT/vf")
        assert fmt is not None

        rnd = _RefTpRandom(_NAME_SEED)
        enc_name = bytearray(b"tiny.bin")
        for i in range(len(enc_name)):
            enc_name[i] ^= rnd.next_u32() & 0xFF
        rnd.reset()
        tiny_payload = b"12345678"
        prefix_len = 10 + 4 + len(enc_name) + 16 + 1
        offsets = struct.pack(
            "<qq",
            prefix_len ^ _i32(rnd.next_u32()),
            (prefix_len + len(tiny_payload)) ^ _i32(rnd.next_u32()),
        )
        arc_path = tmp_path / "tiny.dat"
        arc_path.write_bytes(
            _VF_MAGIC + struct.pack("<Hi", 0x0064, 1) + struct.pack("<I", len(enc_name)) + bytes(enc_name) + offsets + b"\x03" + tiny_payload
        )
        with BinaryReader.open_file(arc_path) as reader:
            _, entries = fmt.list_entries(reader, arc_path)
            assert fmt.read_entry(reader, entries[0]) == b""

    @pytest.mark.bridge
    def test_bridge_differential_parity(self, tmp_path: Path):
        sample_entries = [
            ("packed.txt", b"Packed LiveMaker entry! " * 12, 0),
            ("raw.bin", bytes(range(128)), 1),
            ("scrambled.bin", b"Scrambled LiveMaker data block! " * 7, 2),
            ("both.bin", b"Both scrambled and packed LiveMaker payload! " * 9, 3),
        ]
        arc_path = tmp_path / "diff.dat"
        arc_path.write_bytes(_build_vf_archive(sample_entries, chunk_size=17, raw_seed=0xDEADBEEF))

        try:
            arc_bridge = garex.open_archive(arc_path, backend="bridge")
        except Exception:
            pytest.skip("GARbro bridge backend not available in this environment.")

        arc_native = garex.open_archive(arc_path, backend="native")
        native_entries = arc_native.entries()
        bridge_entries = arc_bridge.entries()
        assert [e.name for e in native_entries] == [e.name for e in bridge_entries]

        out_native = tmp_path / "out_native"
        out_bridge = tmp_path / "out_bridge"
        arc_native.extract_all(out_native)
        arc_bridge.extract_all(out_bridge)

        for name, _, _ in sample_entries:
            h_native = hashlib.sha256((out_native / name).read_bytes()).hexdigest()
            h_bridge = hashlib.sha256((out_bridge / name).read_bytes()).hexdigest()
            assert h_native == h_bridge
