"""Integration and hardening tests for pure-Python Hexenhaus BIN/ODIO archive format."""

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

ODIO_MAGIC = b"ODIO"
ODIO_MARKER = 0xCCAE01FF
HEADER_SIZE = 0x12
INDEX_ENTRY_SIZE = 6
ONCE_HEADER_SIZE = 0x2C


def _ror4(data: bytes) -> bytes:
    """Rotate each byte right by 4 bits (nibble swap)."""
    table = bytes(((b >> 4) | ((b << 4) & 0xF0)) for b in range(256))
    return data.translate(table)


def _build_odio(payloads: list[bytes]) -> bytes:
    """Build a valid synthetic BIN/ODIO archive."""
    count = len(payloads)
    first_offset = HEADER_SIZE + count * INDEX_ENTRY_SIZE
    header = struct.pack("<4sIHII", ODIO_MAGIC, 0, 0, ODIO_MARKER, 0)
    index = bytearray()
    cursor = first_offset
    for payload in payloads:
        index += struct.pack("<IH", cursor, 0)
        cursor += len(payload)
    return header + bytes(index) + b"".join(payloads)


def _build_raw_odio(
    *,
    magic: bytes = ODIO_MAGIC,
    reserved0: int = 0,
    marker: int = ODIO_MARKER,
    offsets: list[int],
    payload: bytes = b"",
    trailing_pad: bytes = b"",
) -> bytes:
    """Build a BIN/ODIO byte buffer with arbitrary header/index values."""
    header = struct.pack("<4sIHII", magic, reserved0, 0, marker, 0)
    index = bytearray()
    for off in offsets:
        index += struct.pack("<IH", off, 0)
    return header + bytes(index) + trailing_pad + payload


def _wrap_once(payload: bytes) -> bytes:
    """Wrap raw audio bytes in a 0x2C-byte ONCE header with ROR4-encoded body."""
    once_header = b"ONCE" + b"\x00" * (ONCE_HEADER_SIZE - 4)
    return once_header + _ror4(payload)


class TestNativeBinOdio:
    """Test suite for Hexenhaus BIN/ODIO native format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("BIN/ODIO")
        assert fmt is not None
        assert fmt.tag == "BIN/ODIO"
        assert fmt.extensions == ("bin",)
        assert fmt.can_write is True
        assert get_native_format("ODIO") is fmt
        assert get_native_format("HEXENHAUS/ODIO") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("BIN/ODIO")
        assert fmt is not None
        backend = NativeBackend()

        # Wrong magic
        wrong_magic = tmp_path / "wrong.bin"
        wrong_magic.write_bytes(_build_raw_odio(magic=b"NOPE", offsets=[0x18], payload=b"abcd"))
        with BinaryReader.open_file(wrong_magic) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(wrong_magic) is None

        # Non-zero reserved dword at offset 0x04
        bad_reserved = tmp_path / "reserved.bin"
        bad_reserved.write_bytes(_build_raw_odio(reserved0=1, offsets=[0x18], payload=b"abcd"))
        with BinaryReader.open_file(bad_reserved) as reader:
            assert not fmt.probe(reader)

        # Wrong marker at offset 0x0A
        bad_marker = tmp_path / "marker.bin"
        bad_marker.write_bytes(_build_raw_odio(marker=0x12345678, offsets=[0x18], payload=b"abcd"))
        with BinaryReader.open_file(bad_marker) as reader:
            assert not fmt.probe(reader)

        # Random data
        rand_file = tmp_path / "random.bin"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)

        # Truncated header (< 0x18 bytes)
        tiny_file = tmp_path / "tiny.bin"
        tiny_file.write_bytes(b"ODIO\x00\x00\x00\x00\x00\x00\xff\x01\xae\xcc")
        with BinaryReader.open_file(tiny_file) as reader:
            assert not fmt.probe(reader)

        # first_offset smaller than header + 1 index entry
        small_first = tmp_path / "small_first.bin"
        small_first.write_bytes(_build_raw_odio(offsets=[0x12], payload=b"abcd"))
        with BinaryReader.open_file(small_first) as reader:
            assert not fmt.probe(reader)

        # first_offset not aligned to 6-byte index records
        unaligned_first = tmp_path / "unaligned.bin"
        unaligned_first.write_bytes(_build_raw_odio(offsets=[0x1A], payload=b"abcd"))
        with BinaryReader.open_file(unaligned_first) as reader:
            assert not fmt.probe(reader)

        # first_offset past EOF
        past_eof = tmp_path / "past_eof.bin"
        past_eof.write_bytes(_build_raw_odio(offsets=[0x100], payload=b"abcd"))
        with BinaryReader.open_file(past_eof) as reader:
            assert not fmt.probe(reader)

        # Non-monotonic offsets
        bad_order = tmp_path / "bad_order.bin"
        bad_order.write_bytes(_build_raw_odio(offsets=[0x1E, 0x18], payload=b"0123456789"))
        with BinaryReader.open_file(bad_order) as reader:
            assert not fmt.probe(reader)

    def test_synthetic_open_list_read_plain_and_once(self, tmp_path: Path) -> None:
        raw_ogg = b"OggS\x00\x02plain-audio-payload"
        dec_once = b"OggS\x00\x02encrypted-once-audio-payload-1234567890"
        wrapped_once = _wrap_once(dec_once)
        short_once = b"ONCE-too-short"

        arc_path = tmp_path / "bgm.bin"
        arc_path.write_bytes(_build_odio([raw_ogg, wrapped_once, short_once]))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "BIN/ODIO"
            entries = arc.entries()
            assert len(entries) == 3

            assert entries[0].name == "bgm#0000.ogg"
            assert entries[0].type == "audio"
            assert entries[0].offset == HEADER_SIZE + 3 * INDEX_ENTRY_SIZE
            assert entries[0].size == len(raw_ogg)

            assert entries[1].name == "bgm#0001.ogg"
            assert entries[1].type == "audio"
            assert entries[1].size == len(wrapped_once)

            assert entries[2].name == "bgm#0002.ogg"
            assert entries[2].type == "audio"
            assert entries[2].size == len(short_once)

            assert arc.read("bgm#0000.ogg") == raw_ogg
            assert arc.read("bgm#0001.ogg") == dec_once
            assert arc.read("bgm#0002.ogg") == short_once

    def test_roundtrip_create_and_read(self, tmp_path: Path) -> None:
        fmt = get_native_format("BIN/ODIO")
        assert fmt is not None

        src_dir = tmp_path / "src"
        src_dir.mkdir()
        p0 = b"OggS\x00\x02track-zero-content" * 3
        p1 = b"OggS\x00\x02track-one-content"
        p2 = b""
        (src_dir / "a.ogg").write_bytes(p0)
        (src_dir / "b.ogg").write_bytes(p1)
        (src_dir / "c.ogg").write_bytes(p2)

        arc_path = tmp_path / "voice.bin"
        with arc_path.open("wb") as out:
            fmt.create(out, ["a.ogg", "b.ogg", "c.ogg"], base_dir=src_dir)

        with BinaryReader.open_file(arc_path) as reader:
            assert fmt.probe(reader)

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "BIN/ODIO"
            entries = arc.entries()
            assert [e.name for e in entries] == [
                "voice#0000.ogg",
                "voice#0001.ogg",
                "voice#0002.ogg",
            ]
            assert arc.read("voice#0000.ogg") == p0
            assert arc.read("voice#0001.ogg") == p1
            assert arc.read("voice#0002.ogg") == p2

    def test_create_empty_raises(self, tmp_path: Path) -> None:
        fmt = get_native_format("BIN/ODIO")
        assert fmt is not None
        out_path = tmp_path / "empty.bin"
        with out_path.open("wb") as out:
            with pytest.raises(CorruptArchiveError):
                fmt.create(out, [], base_dir=tmp_path)

    def test_corrupt_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("BIN/ODIO")
        assert fmt is not None

        cases = [
            ("wrong_magic", _build_raw_odio(magic=b"XXXX", offsets=[0x18], payload=b"abcd")),
            ("nonzero_reserved", _build_raw_odio(reserved0=9, offsets=[0x18], payload=b"abcd")),
            ("wrong_marker", _build_raw_odio(marker=0xDEADBEEF, offsets=[0x18], payload=b"abcd")),
            ("truncated_header", b"ODIO\x00\x00\x00\x00"),
            ("first_before_index", _build_raw_odio(offsets=[0x12], payload=b"abcd")),
            ("unaligned_index", _build_raw_odio(offsets=[0x19], payload=b"abcd")),
            ("first_past_eof", _build_raw_odio(offsets=[0x80], payload=b"abcd")),
            ("decreasing_offset", _build_raw_odio(offsets=[0x1E, 0x18], payload=b"0123456789")),
            ("offset_past_eof", _build_raw_odio(offsets=[0x1E, 0x99], payload=b"0123456789")),
        ]
        for label, blob in cases:
            path = tmp_path / f"{label}.bin"
            path.write_bytes(blob)
            with BinaryReader.open_file(path) as reader:
                with pytest.raises(CorruptArchiveError):
                    fmt.list_entries(reader, path)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        plain = b"OggS\x00\x02bridge-parity-plain"
        dec_once = b"OggS\x00\x02bridge-parity-once-encrypted-payload!"
        wrapped_once = _wrap_once(dec_once)

        arc_path = tmp_path / "parity.bin"
        arc_path.write_bytes(_build_odio([plain, wrapped_once]))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "BIN/ODIO"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert be.size == ne.size
                assert bridge_arc.read(be.name) == native_data[ne.name]
