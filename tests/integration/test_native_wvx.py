"""Integration and hardening tests for pure-Python Tanaka WVX (.wvx/.wrc) decoder and creator."""

from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

WVX_MAGIC = b"WVX0"
HEADER_SIZE = 0x10
ENTRY_SIZE = 0x20
NAME_SIZE = 0x1C


def _build_wvx(
    entries: list[tuple[str, bytes]],
    *,
    total_size_override: int | None = None,
    count_override: int | None = None,
    reserved: int = 0,
    encoding: str = "cp932",
) -> bytes:
    """Build a synthetic WVX0 archive for testing."""
    count = len(entries) if count_override is None else count_override
    data_start = HEADER_SIZE + len(entries) * ENTRY_SIZE

    index = bytearray()
    payload = bytearray()
    cursor = data_start
    for name, data in entries:
        raw_name = name.encode(encoding).ljust(NAME_SIZE, b"\x00")
        index += struct.pack("<28sI", raw_name, cursor)
        payload += data
        cursor += len(data)

    total_size = cursor if total_size_override is None else total_size_override
    header = struct.pack("<4sIiI", WVX_MAGIC, total_size, count, reserved)
    return header + bytes(index) + bytes(payload)


def _build_raw_wvx(
    total_size: int,
    count: int,
    records: list[tuple[bytes, int]],
    payload: bytes = b"",
    *,
    magic: bytes = WVX_MAGIC,
    reserved: int = 0,
) -> bytes:
    """Build a WVX0 archive with arbitrary (possibly corrupt) header/index values."""
    out = bytearray(struct.pack("<4sIiI", magic, total_size, count, reserved))
    for raw_name, offset in records:
        out += struct.pack("<28sI", raw_name.ljust(NAME_SIZE, b"\x00")[:NAME_SIZE], offset)
    out += payload
    return bytes(out)


class TestNativeWvx:
    """Test suite for Tanaka Tatsuhiro's WVX/WRC native format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("WVX")
        assert fmt is not None
        assert fmt.tag == "WVX"
        assert fmt.extensions == ("wvx", "wrc")
        assert fmt.kind == "archive"
        assert fmt.can_write is True
        assert get_native_format("WRC") is fmt
        assert get_native_format("TANAKA/WVX") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("WVX")
        assert fmt is not None
        backend = NativeBackend()

        # Wrong magic
        wrong_magic = tmp_path / "wrong.wvx"
        raw = _build_raw_wvx(HEADER_SIZE + ENTRY_SIZE + 4, 1, [(b"a.wav", HEADER_SIZE + ENTRY_SIZE)], b"1234", magic=b"NOPE")
        wrong_magic.write_bytes(raw)
        with BinaryReader.open_file(wrong_magic) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(wrong_magic) is None

        # Random bytes
        rand_file = tmp_path / "random.wrc"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)

        # Truncated header (< 16 bytes)
        tiny_file = tmp_path / "tiny.wvx"
        tiny_file.write_bytes(b"WVX0\x10\x00\x00\x00")
        with BinaryReader.open_file(tiny_file) as reader:
            assert not fmt.probe(reader)

        # Mismatched total_size
        bad_size = tmp_path / "bad_size.wvx"
        bad_size.write_bytes(_build_wvx([("test.wav", b"abcd")], total_size_override=999))
        with BinaryReader.open_file(bad_size) as reader:
            assert not fmt.probe(reader)

        # Zero count
        zero_count = tmp_path / "zero.wvx"
        zero_count.write_bytes(_build_raw_wvx(HEADER_SIZE, 0, []))
        with BinaryReader.open_file(zero_count) as reader:
            assert not fmt.probe(reader)

        # Negative count
        neg_count = tmp_path / "neg.wvx"
        neg_count.write_bytes(_build_raw_wvx(HEADER_SIZE, -2, []))
        with BinaryReader.open_file(neg_count) as reader:
            assert not fmt.probe(reader)

        # Insane count (>= 0x40000)
        huge_count = tmp_path / "huge.wvx"
        huge_count.write_bytes(_build_raw_wvx(HEADER_SIZE, 0x40000, []))
        with BinaryReader.open_file(huge_count) as reader:
            assert not fmt.probe(reader)

        # Index table truncated past EOF
        trunc_idx = tmp_path / "trunc_idx.wvx"
        trunc_data = _build_raw_wvx(HEADER_SIZE + ENTRY_SIZE, 2, [(b"a.wav", HEADER_SIZE + ENTRY_SIZE)])
        trunc_idx.write_bytes(trunc_data)
        with BinaryReader.open_file(trunc_idx) as reader:
            assert not fmt.probe(reader)

        # Empty name in index
        empty_name = tmp_path / "empty_name.wvx"
        empty_name.write_bytes(_build_wvx([("", b"abcd")]))
        with BinaryReader.open_file(empty_name) as reader:
            assert not fmt.probe(reader)

        # Inverted offsets (next_offset < current_offset)
        inverted = tmp_path / "inverted.wvx"
        inv_start = HEADER_SIZE + 2 * ENTRY_SIZE
        inv_payload = b"12345678"
        inverted.write_bytes(
            _build_raw_wvx(
                inv_start + len(inv_payload),
                2,
                [(b"a.wav", inv_start + 6), (b"b.wav", inv_start + 2)],
                inv_payload,
            )
        )
        with BinaryReader.open_file(inverted) as reader:
            assert not fmt.probe(reader)

    @pytest.mark.parametrize("ext", [".wvx", ".wrc"])
    def test_synthetic_open_list_read(self, tmp_path: Path, ext: str) -> None:
        p0 = b"RIFF\x10\x00\x00\x00WAVEfmt "
        p1 = b"custom-audio-blob"
        p2 = b"OggS\x00\x02" + b"x" * 20
        arc_path = tmp_path / f"voice{ext}"
        arc_path.write_bytes(_build_wvx([("se01.wav", p0), ("voice_a.raw", p1), ("bgm.ogg", p2)]))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "WVX"
            entries = arc.entries()
            assert len(entries) == 3

            data_start = HEADER_SIZE + 3 * ENTRY_SIZE
            assert entries[0].name == "se01.wav"
            assert entries[0].offset == data_start
            assert entries[0].size == len(p0)
            assert entries[0].type == "audio"

            assert entries[1].name == "voice_a.raw"
            assert entries[1].offset == data_start + len(p0)
            assert entries[1].size == len(p1)
            assert entries[1].type == "audio"

            assert entries[2].name == "bgm.ogg"
            assert entries[2].offset == data_start + len(p0) + len(p1)
            assert entries[2].size == len(p2)
            assert entries[2].type == "audio"

            assert arc.read("se01.wav") == p0
            assert arc.read("voice_a.raw") == p1
            assert arc.read("bgm.ogg") == p2

    def test_cp932_entry_name_and_empty_payload(self, tmp_path: Path) -> None:
        p0 = b""
        p1 = b"cp932-data"
        arc_path = tmp_path / "jp.wvx"
        arc_path.write_bytes(_build_wvx([("音.wav", p0), ("効果音.ogg", p1)]))

        with garex.open_archive(arc_path, backend="native") as arc:
            entries = arc.entries()
            assert [e.name for e in entries] == ["音.wav", "効果音.ogg"]
            assert arc.read("音.wav") == p0
            assert arc.read("効果音.ogg") == p1

    def test_create_roundtrip(self, tmp_path: Path) -> None:
        fmt = get_native_format("WVX")
        assert fmt is not None

        src_dir = tmp_path / "src"
        src_dir.mkdir()
        files = {
            "alpha.wav": b"WAVE-payload-1",
            "beta.ogg": b"OggS-payload-2" * 5,
            "empty.bin": b"",
            "音1.wav": b"japanese-name-payload",
        }
        for name, data in files.items():
            (src_dir / name).write_bytes(data)

        out_path = tmp_path / "rebuilt.wvx"
        with out_path.open("wb") as fh:
            fmt.create(fh, list(files.keys()), base_dir=src_dir)

        with garex.open_archive(out_path, backend="native") as arc:
            assert arc.format == "WVX"
            entries = arc.entries()
            assert [e.name for e in entries] == list(files.keys())
            for name, expected in files.items():
                assert arc.read(name) == expected

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = get_native_format("WVX")
        assert fmt is not None

        out_path = tmp_path / "invalid.wvx"

        # Empty file list
        with out_path.open("wb") as fh:
            with pytest.raises(ValueError, match="entry count"):
                fmt.create(fh, [], base_dir=tmp_path)

        # Filename too long (> 28 bytes in CP932)
        long_name = "a" * (NAME_SIZE + 1) + ".wav"
        (tmp_path / long_name).write_bytes(b"data")
        with out_path.open("wb") as fh:
            with pytest.raises(ValueError, match="28 CP932 bytes"):
                fmt.create(fh, [long_name], base_dir=tmp_path)

    def test_corrupt_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("WVX")
        assert fmt is not None

        # Wrong magic
        bad_magic = tmp_path / "bad_magic.wvx"
        bad_magic.write_bytes(
            _build_raw_wvx(HEADER_SIZE + ENTRY_SIZE + 4, 1, [(b"a.wav", HEADER_SIZE + ENTRY_SIZE)], b"abcd", magic=b"XXXX")
        )
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Truncated header
        short_hdr = tmp_path / "short.wvx"
        short_hdr.write_bytes(b"WVX0")
        with BinaryReader.open_file(short_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short_hdr)

        # Mismatched total_size
        bad_total = tmp_path / "bad_total.wvx"
        bad_total.write_bytes(_build_wvx([("a.wav", b"1234")], total_size_override=0x100))
        with BinaryReader.open_file(bad_total) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_total)

        # Insane count
        insane = tmp_path / "insane.wvx"
        insane.write_bytes(_build_raw_wvx(HEADER_SIZE, 0x50000, []))
        with BinaryReader.open_file(insane) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, insane)

        # Empty entry name
        empty_name = tmp_path / "empty.wvx"
        empty_name.write_bytes(_build_wvx([("", b"1234")]))
        with BinaryReader.open_file(empty_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name)

        # Offset overlaps index table
        overlap = tmp_path / "overlap.wvx"
        overlap.write_bytes(_build_raw_wvx(HEADER_SIZE + ENTRY_SIZE + 4, 1, [(b"a.wav", HEADER_SIZE)], b"1234"))
        with BinaryReader.open_file(overlap) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, overlap)

        # Offset exceeds EOF
        oob = tmp_path / "oob.wvx"
        oob.write_bytes(_build_raw_wvx(HEADER_SIZE + ENTRY_SIZE + 4, 1, [(b"a.wav", HEADER_SIZE + ENTRY_SIZE + 99)], b"1234"))
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # Inverted offsets
        inv = tmp_path / "inv.wvx"
        start = HEADER_SIZE + 2 * ENTRY_SIZE
        inv.write_bytes(
            _build_raw_wvx(
                start + 8,
                2,
                [(b"a.wav", start + 6), (b"b.wav", start + 2)],
                b"12345678",
            )
        )
        with BinaryReader.open_file(inv) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, inv)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        p0 = b"bridge parity payload A"
        p1 = b"bridge parity payload B" * 4
        arc_path = tmp_path / "parity.wvx"
        arc_path.write_bytes(_build_wvx([("voice01.wav", p0), ("voice02.ogg", p1)]))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "WVX"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert be.size == ne.size
                assert be.offset == ne.offset
                assert bridge_arc.read(be.name) == native_data[ne.name]
