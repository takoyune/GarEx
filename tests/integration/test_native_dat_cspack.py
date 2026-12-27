"""Integration and hardening tests for pure-Python CatSystem DAT/CSPACK decoder and creator."""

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

MAGIC = b"CsPack2"
HEADER_SIZE = 12
ENTRY_SIZE = 24
ALPHABET = "_0123456789abcdefghijklmnopqrstuvwxyz_"
_CHAR_TO_IDX = {ch: i for i, ch in enumerate(ALPHABET) if i > 0}


def _pack_name(name: str) -> bytes:
    """Pack a CatSystem CsPack2 filename into 20 bytes (5 x uint32 LE base-40)."""
    buf = [0] * 30
    if "." in name:
        stem, ext = name.split(".", 1)
        for i, ch in enumerate(stem):
            buf[i] = _CHAR_TO_IDX[ch]
        for i, ch in enumerate(ext):
            buf[0x10 + i] = _CHAR_TO_IDX[ch]
    else:
        for i, ch in enumerate(name):
            buf[i] = _CHAR_TO_IDX[ch]

    words: list[int] = []
    for dst in range(0, 30, 6):
        val = 0
        for i in range(6):
            val = val * 40 + buf[dst + i]
        words.append(val)
    return struct.pack("<5I", *words)


def _build_cspack(
    entries: list[tuple[str, bytes]],
    *,
    byte7: int = 0,
    index_padding: bytes = b"",
) -> bytes:
    """Build a valid synthetic DAT/CSPACK (CsPack2) archive."""
    count = len(entries)
    data_offset = HEADER_SIZE + count * ENTRY_SIZE + len(index_padding)
    header = MAGIC + bytes([byte7]) + struct.pack("<I", data_offset)

    index_buf = bytearray()
    payload_buf = bytearray()
    cursor = data_offset
    for name, payload in entries:
        packed_name = _pack_name(name)
        w0, w1 = struct.unpack_from("<2I", packed_name, 0)
        next_offset = cursor + len(payload)
        obf_next = w0 ^ w1 ^ next_offset
        index_buf += packed_name + struct.pack("<I", obf_next)
        payload_buf += payload
        cursor = next_offset

    return header + bytes(index_buf) + index_padding + bytes(payload_buf)


class TestNativeDatCsPack:
    """Test suite for CatSystem DAT/CSPACK native format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("DAT/CSPACK")
        assert fmt is not None
        assert fmt.tag == "DAT/CSPACK"
        assert fmt.extensions == ("dat",)
        assert fmt.can_write is True
        assert get_native_format("CSPACK") is fmt
        assert get_native_format("CATSYSTEM/CSPACK") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/CSPACK")
        assert fmt is not None
        backend = NativeBackend()

        # Wrong magic
        wrong_magic = tmp_path / "wrong.dat"
        wrong_magic.write_bytes(b"CsPack1\x00" + struct.pack("<I", 36) + b"\x00" * 32)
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
        tiny_file.write_bytes(b"CsPack2\x00\x24")
        with BinaryReader.open_file(tiny_file) as reader:
            assert not fmt.probe(reader)

        # data_offset < 12
        bad_off = tmp_path / "bad_off.dat"
        bad_off.write_bytes(MAGIC + b"\x00" + struct.pack("<I", 4) + b"\x00" * 32)
        with BinaryReader.open_file(bad_off) as reader:
            assert not fmt.probe(reader)

        # data_offset == 12 (zero entries)
        zero_entries = tmp_path / "zero.dat"
        zero_entries.write_bytes(MAGIC + b"\x00" + struct.pack("<I", 12))
        with BinaryReader.open_file(zero_entries) as reader:
            assert not fmt.probe(reader)

        # data_offset beyond EOF
        oob_hdr = tmp_path / "oob_hdr.dat"
        oob_hdr.write_bytes(MAGIC + b"\x00" + struct.pack("<I", 12 + 24 * 10))
        with BinaryReader.open_file(oob_hdr) as reader:
            assert not fmt.probe(reader)

        # Invalid alphabet index (38) in first base-40 digit
        bad_alpha = bytearray(_build_cspack([("a.bin", b"1234")]))
        w0 = 38 * (40**5)
        w1 = struct.unpack_from("<I", bad_alpha, 16)[0]
        next_off = 12 + 24 + 4
        struct.pack_into("<I", bad_alpha, 12, w0)
        struct.pack_into("<I", bad_alpha, 32, w0 ^ w1 ^ next_off)
        bad_alpha_path = tmp_path / "bad_alpha.dat"
        bad_alpha_path.write_bytes(bytes(bad_alpha))
        with BinaryReader.open_file(bad_alpha_path) as reader:
            assert not fmt.probe(reader)

        # Inverted next_offset (next_offset < entry.offset)
        inverted = bytearray(_build_cspack([("a.bin", b"1234")]))
        w0, w1 = struct.unpack_from("<2I", inverted, 12)
        struct.pack_into("<I", inverted, 32, w0 ^ w1 ^ 10)
        inv_path = tmp_path / "inverted.dat"
        inv_path.write_bytes(bytes(inverted))
        with BinaryReader.open_file(inv_path) as reader:
            assert not fmt.probe(reader)

        # Entry extends beyond EOF
        trunc = _build_cspack([("a.bin", b"12345678")])[:-3]
        trunc_path = tmp_path / "trunc.dat"
        trunc_path.write_bytes(trunc)
        with BinaryReader.open_file(trunc_path) as reader:
            assert not fmt.probe(reader)

    def test_synthetic_open_list_read(self, tmp_path: Path) -> None:
        img_data = b"\x89PNG\r\n\x1a\n" + b"IMG" * 8
        aud_data = b"OggS" + b"\x00\x02" * 6
        scr_data = b"scene_start 1\n"
        raw_data = b"no_extension_payload"
        us_data = b"underscore_and_digits_09"

        arc_path = tmp_path / "sample.dat"
        arc_path.write_bytes(
            _build_cspack(
                [
                    ("bg01.png", img_data),
                    ("bgm_02.ogg", aud_data),
                    ("main.txt", scr_data),
                    ("empty.bin", b""),
                    ("noext", raw_data),
                    ("a_b_9.dat", us_data),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/CSPACK"
            assert len(arc) == 6
            entries = arc.entries()

            assert [e.name for e in entries] == [
                "bg01.png",
                "bgm_02.ogg",
                "main.txt",
                "empty.bin",
                "noext",
                "a_b_9.dat",
            ]
            assert entries[0].type == "image"
            assert entries[1].type == "audio"
            assert entries[2].type == "script"
            assert entries[3].size == 0
            assert entries[4].type == "unknown"

            assert arc.read("bg01.png") == img_data
            assert arc.read("bgm_02.ogg") == aud_data
            assert arc.read("main.txt") == scr_data
            assert arc.read("empty.bin") == b""
            assert arc.read("noext") == raw_data
            assert arc.read("a_b_9.dat") == us_data

    def test_synthetic_non_zero_magic_byte7_and_padding(self, tmp_path: Path) -> None:
        arc_path = tmp_path / "padded.dat"
        arc_path.write_bytes(
            _build_cspack(
                [
                    ("one.bin", b"first"),
                    ("two.txt", b"second"),
                ],
                byte7=0x30,
                index_padding=b"\x00" * 8,
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/CSPACK"
            assert [e.name for e in arc.entries()] == ["one.bin", "two.txt"]
            assert arc.read("one.bin") == b"first"
            assert arc.read("two.txt") == b"second"

    def test_create_and_read_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir(parents=True)

        files_map = {
            "alpha.txt": b"CatSystem CsPack2 payload A",
            "bg_01.png": b"\x89PNG" + b"\x11\x22\x33\x44" * 5,
            "empty.dat": b"",
            "a" * 16: b"max stem without ext",
            "b" * 15 + ".bin": b"max stem with ext",
            "0_9_z.ogg": b"OggS-audio-bytes",
        }
        for fname, content in files_map.items():
            (src_dir / fname).write_bytes(content)

        arc_path = tmp_path / "created.dat"
        names = list(files_map.keys())
        with garex.create_archive(
            arc_path,
            names,
            base_dir=src_dir,
            format="CATSYSTEM/CSPACK",
            backend="native",
        ) as created:
            assert created.format == "DAT/CSPACK"
            assert len(created) == len(names)

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/CSPACK"
            entries = arc.entries()
            assert [e.name for e in entries] == names
            for fname, expected in files_map.items():
                assert arc.read(fname) == expected

    def test_corrupt_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/CSPACK")
        assert fmt is not None

        # Wrong magic
        bad_magic = tmp_path / "bad_magic.dat"
        bad_magic.write_bytes(b"NOPE123\x00" + struct.pack("<I", 36) + b"\x00" * 32)
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Truncated header
        short_hdr = tmp_path / "short.dat"
        short_hdr.write_bytes(b"CsPack2")
        with BinaryReader.open_file(short_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short_hdr)

        # data_offset < 12
        small_off = tmp_path / "small_off.dat"
        small_off.write_bytes(MAGIC + b"\x00" + struct.pack("<I", 8) + b"\x00" * 32)
        with BinaryReader.open_file(small_off) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, small_off)

        # Zero entries (data_offset == 12)
        zero = tmp_path / "zero.dat"
        zero.write_bytes(MAGIC + b"\x00" + struct.pack("<I", 12))
        with BinaryReader.open_file(zero) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, zero)

        # data_offset > file_size
        oob_hdr = tmp_path / "oob_hdr.dat"
        oob_hdr.write_bytes(MAGIC + b"\x00" + struct.pack("<I", 12 + 24 * 5))
        with BinaryReader.open_file(oob_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_hdr)

        # Empty decoded name (all zero words)
        empty_name = bytearray(_build_cspack([("a.bin", b"1234")]))
        struct.pack_into("<5I", empty_name, 12, 0, 0, 0, 0, 0)
        struct.pack_into("<I", empty_name, 32, 0 ^ 0 ^ (12 + 24 + 4))
        empty_name_path = tmp_path / "empty_name.dat"
        empty_name_path.write_bytes(bytes(empty_name))
        with BinaryReader.open_file(empty_name_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name_path)

        # Invalid alphabet index (39)
        bad_alpha = bytearray(_build_cspack([("a.bin", b"1234")]))
        w0 = 39 * (40**5)
        w1 = struct.unpack_from("<I", bad_alpha, 16)[0]
        struct.pack_into("<I", bad_alpha, 12, w0)
        struct.pack_into("<I", bad_alpha, 32, w0 ^ w1 ^ (12 + 24 + 4))
        bad_alpha_path = tmp_path / "bad_alpha.dat"
        bad_alpha_path.write_bytes(bytes(bad_alpha))
        with BinaryReader.open_file(bad_alpha_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_alpha_path)

        # Inverted offset (next_offset < entry.offset)
        inv = bytearray(_build_cspack([("a.bin", b"1234")]))
        w0, w1 = struct.unpack_from("<2I", inv, 12)
        struct.pack_into("<I", inv, 32, w0 ^ w1 ^ 12)
        inv_path = tmp_path / "inv.dat"
        inv_path.write_bytes(bytes(inv))
        with BinaryReader.open_file(inv_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, inv_path)

        # Entry extends beyond EOF
        oob_entry = tmp_path / "oob_entry.dat"
        oob_entry.write_bytes(_build_cspack([("a.bin", b"123456")])[:-2])
        with BinaryReader.open_file(oob_entry) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_entry)

        # read_entry out-of-bounds and negative bounds
        valid_path = tmp_path / "valid.dat"
        valid_path.write_bytes(_build_cspack([("ok.bin", b"1234")]))
        with BinaryReader.open_file(valid_path) as reader:
            _, entries = fmt.list_entries(reader, valid_path)
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, dataclasses.replace(entries[0], size=9999))
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, dataclasses.replace(entries[0], offset=-1))
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, dataclasses.replace(entries[0], size=-1))

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/CSPACK")
        assert fmt is not None

        out = tmp_path / "invalid.dat"
        invalid_names = [
            "",
            "UPPER.txt",
            "has space.bin",
            "bad-char.bin",
            "a\x00b.bin",
            "two.dots.txt",
            "trailingdot.",
            ".hidden",
            "a" * 17,
            "b" * 16 + ".txt",
            "name.toolong",
        ]

        with open(out, "wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, [], base_dir=tmp_path)

        for name in invalid_names:
            with open(out, "wb") as fh:
                with pytest.raises(ValueError):
                    fmt.create(fh, [name], base_dir=tmp_path)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        arc_path = tmp_path / "parity.dat"
        arc_path.write_bytes(
            _build_cspack(
                [
                    ("first.txt", b"bridge parity payload 1"),
                    ("bg_02.png", b"\x89PNG\r\n\x1a\nPARITY"),
                    ("voice_3.ogg", b"OggS-parity"),
                    ("noext", b"raw-bytes"),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "DAT/CSPACK"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert be.size == ne.size
                assert bridge_arc.read(be.name) == native_data[ne.name]
