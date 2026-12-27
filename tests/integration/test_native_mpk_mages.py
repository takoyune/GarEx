"""Integration and unit tests for pure-Python MAGES MPK (.mpk) archive decoder."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.mpk_mages import MpkMagesFormat
from garex.errors import CorruptArchiveError

MPK_HEADER_SIZE = 0x48
MPK_ENTRY_SIZE = 0x100


def _build_mpk(
    entries: list[tuple[str, bytes]],
    *,
    encoding: str = "cp932",
    version: int = 0x00020000,
    unpacked_sizes: list[int] | None = None,
) -> bytes:
    """Construct a synthetic MPK/MAGES archive."""
    count = len(entries)
    header = bytearray(MPK_HEADER_SIZE)
    header[0:4] = b"MPK\x00"
    struct.pack_into("<II", header, 4, version, count)

    index = bytearray(count * MPK_ENTRY_SIZE)
    payload = bytearray()
    data_start = MPK_HEADER_SIZE + len(index)

    for i, (name, data) in enumerate(entries):
        offset = data_start + len(payload)
        stored_size = len(data)
        unpacked_size = unpacked_sizes[i] if unpacked_sizes is not None else stored_size
        raw_name = name.encode(encoding)[:0xE0]

        base = i * MPK_ENTRY_SIZE
        struct.pack_into("<qI", index, base, offset, stored_size)
        struct.pack_into("<I", index, base + 0x10, unpacked_size)
        index[base + 0x18 : base + 0x18 + len(raw_name)] = raw_name

        payload.extend(data)

    return bytes(header) + bytes(index) + bytes(payload)


class TestNativeMpkMages:
    """Test suite for MAGES engine MPK/MAGES native format."""

    def test_probe_invalid_signature(self, tmp_path: Path) -> None:
        fmt = MpkMagesFormat()
        bad = tmp_path / "bad.mpk"
        bad.write_bytes(b"NOPE" + b"\x00" * (MPK_HEADER_SIZE + MPK_ENTRY_SIZE))
        with BinaryReader.open_file(bad) as reader:
            assert fmt.probe(reader) is False

    def test_probe_truncated_header(self, tmp_path: Path) -> None:
        fmt = MpkMagesFormat()
        short = tmp_path / "short.mpk"
        short.write_bytes(b"MPK\x00" + b"\x00" * 16)
        with BinaryReader.open_file(short) as reader:
            assert fmt.probe(reader) is False

    def test_probe_invalid_count_and_bounds(self, tmp_path: Path) -> None:
        fmt = MpkMagesFormat()
        zero_count = tmp_path / "zero.mpk"
        hdr = bytearray(MPK_HEADER_SIZE)
        hdr[0:4] = b"MPK\x00"
        struct.pack_into("<i", hdr, 8, 0)
        zero_count.write_bytes(bytes(hdr))
        with BinaryReader.open_file(zero_count) as reader:
            assert fmt.probe(reader) is False

        huge_count = tmp_path / "huge.mpk"
        struct.pack_into("<i", hdr, 8, 1000)
        huge_count.write_bytes(bytes(hdr))
        with BinaryReader.open_file(huge_count) as reader:
            assert fmt.probe(reader) is False

    def test_corrupt_header_raises_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = MpkMagesFormat()

        # Wrong magic
        bad_magic = tmp_path / "bad_magic.mpk"
        bad_magic.write_bytes(b"XXXX" + b"\x00" * MPK_HEADER_SIZE)
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Negative count
        neg_count = tmp_path / "neg_count.mpk"
        hdr = bytearray(MPK_HEADER_SIZE)
        hdr[0:4] = b"MPK\x00"
        struct.pack_into("<i", hdr, 8, -5)
        neg_count.write_bytes(bytes(hdr))
        with BinaryReader.open_file(neg_count) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, neg_count)

        # Count exceeds table bounds
        trunc_index = tmp_path / "trunc_index.mpk"
        struct.pack_into("<i", hdr, 8, 2)
        trunc_index.write_bytes(bytes(hdr) + b"\x00" * 16)
        with BinaryReader.open_file(trunc_index) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_index)

    def test_corrupt_entry_bounds_raises_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = MpkMagesFormat()
        raw = bytearray(_build_mpk([("a.bin", b"hello")]))
        # Corrupt entry offset beyond EOF
        struct.pack_into("<q", raw, MPK_HEADER_SIZE, len(raw) + 500)
        bad = tmp_path / "bad_offset.mpk"
        bad.write_bytes(bytes(raw))
        with BinaryReader.open_file(bad) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad)

        # Corrupt entry size beyond EOF
        raw2 = bytearray(_build_mpk([("a.bin", b"hello")]))
        struct.pack_into("<I", raw2, MPK_HEADER_SIZE + 8, len(raw2) + 100)
        bad2 = tmp_path / "bad_size.mpk"
        bad2.write_bytes(bytes(raw2))
        with BinaryReader.open_file(bad2) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad2)

    def test_open_list_and_read_synthetic_mpk(self, tmp_path: Path) -> None:
        txt_data = b"MAGES engine script payload\r\n"
        png_data = b"\x89PNG\r\n\x1a\n" + bytes(range(64))
        empty_data = b""
        arc_path = tmp_path / "archive.mpk"
        arc_path.write_bytes(
            _build_mpk(
                [
                    ("script01.scx", txt_data),
                    ("bg/title.png", png_data),
                    ("empty.bin", empty_data),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "MPK/MAGES"
            entries = arc.entries()
            assert len(entries) == 3
            assert [e.name for e in entries] == [
                "script01.scx",
                "bg/title.png",
                "empty.bin",
            ]
            assert entries[0].type == "script"
            assert entries[1].type == "image"
            assert arc.read("script01.scx") == txt_data
            assert arc.read("bg/title.png") == png_data
            assert arc.read("empty.bin") == empty_data

        # Optional bridge differential check
        try:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert len(bridge_arc) == 3
                assert bridge_arc.read("script01.scx") == txt_data
                assert (
                    hashlib.sha256(bridge_arc.read("bg/title.png")).hexdigest()
                    == hashlib.sha256(png_data).hexdigest()
                )
        except Exception:
            pass

    def test_packed_metadata_and_aliases(self, tmp_path: Path) -> None:
        from garex.backends.native.base import get_native_format

        assert get_native_format("MPK/MAGES") is not None
        assert get_native_format("MPK").tag == "MPK/MAGES"  # type: ignore[union-attr]
        assert get_native_format("MAGES").tag == "MPK/MAGES"  # type: ignore[union-attr]

        raw_payload = b"\x01\x02\x03\x04\x05"
        arc_path = tmp_path / "packed.mpk"
        arc_path.write_bytes(
            _build_mpk([("data.bin", raw_payload)], unpacked_sizes=[128])
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "MPK/MAGES"
            entry = arc.entries()[0]
            assert entry.is_packed is True
            assert entry.size == 128
            assert entry.packed_size == len(raw_payload)
            assert arc.read("data.bin") == raw_payload
