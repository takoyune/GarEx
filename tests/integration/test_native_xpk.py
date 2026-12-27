"""Integration and unit tests for pure-Python KiriKiri/KAG System XPK archive format."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError, UnsupportedFormatError

XPK_MAGIC = b"XPK1\x1a"
UINT_TAG = b"\x04"


def _pack_xpk_uint(value: int) -> bytes:
    """Encode a tagged big-endian uint32 as used in KAG System XPK headers."""
    return UINT_TAG + struct.pack(">I", value)


def _build_xpk(
    entries: list[tuple[str, bytes, int | None]],
    *,
    header_pad: bytes = b"\x04\x00\x00\x00\x01",
    encoding: str = "cp932",
    exe_prefix: bytes = b"",
    relative_to_base: bool = True,
) -> bytes:
    """Construct a synthetic XPK1 archive with optional MZ prefix."""
    encoded_entries = [
        (name.encode(encoding), data, len(data) if unpacked_size is None else unpacked_size)
        for name, data, unpacked_size in entries
    ]

    index_len = 5 + sum(5 + 5 + 5 + 2 + len(raw_name) + 1 for raw_name, _, _ in encoded_entries)
    base_offset = len(exe_prefix)
    data_start_rel = 10 + index_len

    index_buf = bytearray()
    index_buf.extend(_pack_xpk_uint(len(encoded_entries)))

    payload = bytearray()
    cur_rel = data_start_rel
    for raw_name, data, unpacked_size in encoded_entries:
        stored_offset = cur_rel if relative_to_base else (base_offset + cur_rel)
        index_buf.extend(_pack_xpk_uint(stored_offset))
        index_buf.extend(_pack_xpk_uint(len(data)))
        index_buf.extend(_pack_xpk_uint(unpacked_size))
        index_buf.extend(b"\x00\x00")
        index_buf.extend(raw_name)
        index_buf.extend(b"\x00")
        payload.extend(data)
        cur_rel += len(data)

    return exe_prefix + XPK_MAGIC + header_pad + bytes(index_buf) + bytes(payload)


def _build_minimal_mz_prefix(pe_overlay_align: int = 0x200) -> bytes:
    """Build a minimal valid PE/MZ executable stub with overlay starting at pe_overlay_align."""
    buf = bytearray(pe_overlay_align)
    buf[0:2] = b"MZ"
    pe_offset = 0x80
    struct.pack_into("<I", buf, 0x3C, pe_offset)
    buf[pe_offset : pe_offset + 4] = b"PE\x00\x00"
    # COFF header: Machine, NumberOfSections=1, TimeDateStamp, ..., SizeOfOptionalHeader=0, Characteristics
    struct.pack_into("<HHIIIHH", buf, pe_offset + 4, 0x014C, 1, 0, 0, 0, 0, 0x0102)
    # Single section header at pe_offset + 24
    sec_off = pe_offset + 24
    buf[sec_off : sec_off + 8] = b".text\x00\x00\x00"
    struct.pack_into("<IIII", buf, sec_off + 8, 0x100, 0x1000, 0x100, 0x100)
    return bytes(buf)


class TestNativeXpk:
    """Test suite for KiriKiri / KAG System XPK native archive format."""

    def test_format_registration_and_aliases(self) -> None:
        fmt = get_native_format("XPK")
        assert fmt is not None
        assert fmt.tag == "XPK"
        assert fmt.extensions == ("xpk",)
        assert fmt.aliases == ("KIRIKIRI/XPK", "XPK1")
        assert fmt.can_write is True
        assert get_native_format("KIRIKIRI/XPK") is fmt
        assert get_native_format("kirikiri/xpk") is fmt
        assert get_native_format("XPK1") is fmt
        assert get_native_format("xpk") is fmt

    def test_probe_valid_and_invalid(self, tmp_path: Path) -> None:
        fmt = get_native_format("XPK")
        assert fmt is not None

        valid = _build_xpk([("data/test.txt", b"hello world", None)])
        with BinaryReader(valid) as reader:
            assert fmt.probe(reader) is True

        # Wrong magic
        with BinaryReader(b"XPK0\x1a" + valid[5:]) as reader:
            assert fmt.probe(reader) is False

        # Truncated header
        with BinaryReader(b"XPK1\x1a\x00") as reader:
            assert fmt.probe(reader) is False

        # Invalid uint tag on count
        bad_tag = bytearray(valid)
        bad_tag[10] = 0x03
        with BinaryReader(bytes(bad_tag)) as reader:
            assert fmt.probe(reader) is False

        # Zero entry count
        zero_count = XPK_MAGIC + b"\x04\x00\x00\x00\x01" + _pack_xpk_uint(0)
        with BinaryReader(zero_count) as reader:
            assert fmt.probe(reader) is False

        # Random bytes
        rand_path = tmp_path / "random.xpk"
        rand_path.write_bytes(bytes((i * 37) % 256 for i in range(128)))
        with BinaryReader.open_file(rand_path) as reader:
            assert fmt.probe(reader) is False

    def test_synthetic_xpk_open_list_read(self, tmp_path: Path) -> None:
        data_a = b"First KAG scenario script"
        data_b = b"\x89PNG\r\n\x1a\n" + b"fake-png-bytes"
        data_empty = b""

        arc_path = tmp_path / "sample.xpk"
        arc_path.write_bytes(
            _build_xpk(
                [
                    ("scenario/start.ks", data_a, None),
                    ("image/bg01.png", data_b, None),
                    ("empty.txt", data_empty, None),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "XPK"
            assert len(arc) == 3
            entries = arc.entries()
            assert [e.name for e in entries] == [
                "scenario/start.ks",
                "image/bg01.png",
                "empty.txt",
            ]
            assert entries[0].size == len(data_a)
            assert entries[0].packed_size is None
            assert entries[1].size == len(data_b)
            assert entries[2].size == 0

            assert arc.read("scenario/start.ks") == data_a
            assert arc.read("image/bg01.png") == data_b
            assert arc.read("empty.txt") == data_empty

    def test_xpk_with_packed_size_metadata(self, tmp_path: Path) -> None:
        raw_payload = b"compressed-or-sized-blob"
        arc_path = tmp_path / "packed_meta.xpk"
        arc_path.write_bytes(
            _build_xpk([("data/blob.bin", raw_payload, len(raw_payload) * 2)])
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            entries = arc.entries()
            assert len(entries) == 1
            assert entries[0].packed_size == len(raw_payload)
            assert entries[0].size == len(raw_payload) * 2
            assert entries[0].is_packed is True
            assert arc.read("data/blob.bin") == raw_payload

    def test_xpk_embedded_in_mz_exe_overlay(self, tmp_path: Path) -> None:
        mz_prefix = _build_minimal_mz_prefix(0x200)
        payload = b"Embedded KAG resource payload"
        arc_path = tmp_path / "sfx.exe"
        arc_path.write_bytes(
            _build_xpk([("scenario/init.ks", payload, None)], exe_prefix=mz_prefix)
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "XPK"
            entries = arc.entries()
            assert [e.name for e in entries] == ["scenario/init.ks"]
            assert entries[0].offset > 0x200
            assert arc.read("scenario/init.ks") == payload

    def test_create_and_read_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        (src_dir / "scenario").mkdir(parents=True)
        (src_dir / "image").mkdir(parents=True)

        ks_bytes = b"*start\r\n[wait time=200]\r\n"
        img_bytes = b"BG-DATA-" * 16
        empty_bytes = b""

        (src_dir / "scenario" / "main.ks").write_bytes(ks_bytes)
        (src_dir / "image" / "title.png").write_bytes(img_bytes)
        (src_dir / "empty.dat").write_bytes(empty_bytes)

        arc_path = tmp_path / "created.xpk"
        with garex.create_archive(
            arc_path,
            ["scenario/main.ks", "image/title.png", "empty.dat"],
            base_dir=src_dir,
            format="XPK",
            backend="native",
        ) as created:
            assert created.format == "XPK"
            assert len(created) == 3

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "XPK"
            assert [e.name for e in arc.entries()] == [
                "scenario/main.ks",
                "image/title.png",
                "empty.dat",
            ]
            assert arc.read("scenario/main.ks") == ks_bytes
            assert arc.read("image/title.png") == img_bytes
            assert arc.read("empty.dat") == empty_bytes

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = get_native_format("XPK")
        assert fmt is not None

        with pytest.raises(ValueError):
            with open(tmp_path / "empty.xpk", "wb") as out:
                fmt.create(out, [], base_dir=tmp_path)

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = get_native_format("XPK")
        assert fmt is not None

        # Truncated header
        p_trunc = tmp_path / "trunc.xpk"
        p_trunc.write_bytes(XPK_MAGIC + b"\x04\x00")
        with BinaryReader.open_file(p_trunc) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_trunc)

        # Invalid signature
        p_sig = tmp_path / "bad_sig.xpk"
        p_sig.write_bytes(b"NOPE!" + b"\x04\x00\x00\x00\x01" + _pack_xpk_uint(1))
        with BinaryReader.open_file(p_sig) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_sig)

        # Invalid tagged uint
        p_tag = tmp_path / "bad_tag.xpk"
        p_tag.write_bytes(XPK_MAGIC + b"\x04\x00\x00\x00\x01" + b"\x05\x00\x00\x00\x01")
        with BinaryReader.open_file(p_tag) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_tag)

        # Zero / huge count
        for label, count in (("zero", 0), ("huge", 0x40000)):
            p = tmp_path / f"{label}.xpk"
            p.write_bytes(XPK_MAGIC + b"\x04\x00\x00\x00\x01" + _pack_xpk_uint(count))
            with BinaryReader.open_file(p) as reader:
                with pytest.raises(CorruptArchiveError):
                    fmt.list_entries(reader, p)

        # Entry extending past EOF
        past_eof = bytearray(_build_xpk([("ok.bin", b"abcd", None)]))
        # count (5 bytes at 10..14), offset (5 bytes at 15..19), size (5 bytes at 20..24)
        struct.pack_into(">I", past_eof, 21, 9999)
        p_eof = tmp_path / "past_eof.xpk"
        p_eof.write_bytes(bytes(past_eof))
        with BinaryReader.open_file(p_eof) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_eof)

        # Entry offset pointing past EOF
        bad_off = bytearray(_build_xpk([("ok.bin", b"abcd", None)]))
        struct.pack_into(">I", bad_off, 16, 0xFFFF)
        p_off = tmp_path / "bad_off.xpk"
        p_off.write_bytes(bytes(bad_off))
        with BinaryReader.open_file(p_off) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_off)

        # Unterminated entry filename
        no_nul = (
            XPK_MAGIC
            + b"\x04\x00\x00\x00\x01"
            + _pack_xpk_uint(1)
            + _pack_xpk_uint(40)
            + _pack_xpk_uint(0)
            + _pack_xpk_uint(0)
            + b"\x00\x00"
            + b"unterminated"
        )
        p_nul = tmp_path / "no_nul.xpk"
        p_nul.write_bytes(no_nul)
        with BinaryReader.open_file(p_nul) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_nul)

    @pytest.mark.bridge
    def test_bridge_parity_xpk(self, tmp_path: Path) -> None:
        data_a = b"bridge-xpk-entry-1"
        data_b = b"bridge-xpk-entry-2"
        arc_path = tmp_path / "parity.xpk"
        arc_path.write_bytes(
            _build_xpk(
                [
                    ("scenario/first.ks", data_a, None),
                    ("data/second.bin", data_b, None),
                ]
            )
        )

        try:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert bridge_arc.format == "XPK"
                assert [e.name for e in bridge_arc.entries()] == [
                    "scenario/first.ks",
                    "data/second.bin",
                ]
                assert (
                    hashlib.sha256(bridge_arc.read("scenario/first.ks")).hexdigest()
                    == hashlib.sha256(data_a).hexdigest()
                )
                assert (
                    hashlib.sha256(bridge_arc.read("data/second.bin")).hexdigest()
                    == hashlib.sha256(data_b).hexdigest()
                )
        except UnsupportedFormatError:
            pytest.skip("GARbro bridge does not support XPK in this environment")
