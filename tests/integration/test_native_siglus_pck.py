"""Integration and unit tests for pure-Python SiglusEngine Scene.pck decoder."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.circus_pck import CircusPckFormat
from garex.backends.native.formats.siglus_pck import SiglusPckFormat
from garex.errors import CorruptArchiveError, EncryptedArchiveError

HEADER_SIZE = 0x5C


def _build_siglus_pck(
    scenes: list[tuple[str, bytes]],
    *,
    extra_key_use: int = 0,
    source_header_length: int = 0,
    header_size: int = HEADER_SIZE,
) -> bytes:
    """Construct a synthetic SiglusEngine Scene.pck archive."""
    count = len(scenes)

    # Encode UTF-16LE scene names and build scene_name_index
    name_index_buf = bytearray()
    name_data_buf = bytearray()
    for name, _ in scenes:
        encoded = name.encode("utf-16-le")
        char_offset = len(name_data_buf) // 2
        char_len = len(encoded) // 2
        name_index_buf.extend(struct.pack("<ii", char_offset, char_len))
        name_data_buf.extend(encoded)

    scene_name_cnt = len(name_data_buf) // 2

    # Build scene_info and scene_data payload
    scene_info_buf = bytearray()
    scene_data_buf = bytearray()
    for _, data in scenes:
        rel_offset = len(scene_data_buf)
        scene_info_buf.extend(struct.pack("<ii", rel_offset, len(data)))
        scene_data_buf.extend(data)

    # Layout tables sequentially after header
    scene_name_index_offset = header_size
    scene_name_offset = scene_name_index_offset + len(name_index_buf)
    scene_info_offset = scene_name_offset + len(name_data_buf)
    scene_data_offset = scene_info_offset + len(scene_info_buf)

    header = bytearray(header_size)
    # 0x00: header_size
    struct.pack_into("<i", header, 0x00, header_size)
    # 0x04..0x33: var/cmd tables unused (zero) in synthetic test
    # 0x34: scene_name_index (offset, count)
    struct.pack_into("<ii", header, 0x34, scene_name_index_offset, count)
    # 0x3C: scene_name (offset, char count)
    struct.pack_into("<ii", header, 0x3C, scene_name_offset, scene_name_cnt)
    # 0x44: scene_info (offset, count)
    struct.pack_into("<ii", header, 0x44, scene_info_offset, count)
    # 0x4C: scene_data (offset, count)
    struct.pack_into("<ii", header, 0x4C, scene_data_offset, count)
    # 0x54: extra_key_use
    struct.pack_into("<i", header, 0x54, extra_key_use)
    # 0x58: source_header_length
    struct.pack_into("<i", header, 0x58, source_header_length)

    return (
        bytes(header)
        + bytes(name_index_buf)
        + bytes(name_data_buf)
        + bytes(scene_info_buf)
        + bytes(scene_data_buf)
    )


def _build_minimal_circus_pck(entries: list[tuple[str, bytes]]) -> bytes:
    """Construct a minimal synthetic CIRCUS PCK archive."""
    count = len(entries)
    index_size = 4 + count * 0x48
    first_offset = index_size
    table1 = bytearray()
    table2 = bytearray()
    payload = bytearray()
    curr = first_offset
    for name, data in entries:
        raw_name = name.encode("cp932").ljust(0x38, b"\x00")
        table1.extend(struct.pack("<II", curr, len(data)))
        table2.extend(raw_name)
        table2.extend(struct.pack("<II", curr, len(data)))
        payload.extend(data)
        curr += len(data)
    return struct.pack("<i", count) + bytes(table1) + bytes(table2) + bytes(payload)


class TestNativeSiglusPck:
    """Test suite for SiglusEngine Scene.pck (SIGLUS/PCK) native format."""

    def test_aliases_and_registration(self) -> None:
        fmt = get_native_format("SIGLUS/PCK")
        assert fmt is not None
        assert fmt.tag == "SIGLUS/PCK"
        assert get_native_format("SIGLUS").tag == "SIGLUS/PCK"  # type: ignore[union-attr]
        assert get_native_format("SCENE/PCK").tag == "SIGLUS/PCK"  # type: ignore[union-attr]

    def test_probe_rejects_invalid_and_random_bytes(self, tmp_path: Path) -> None:
        fmt = SiglusPckFormat()

        # Too short
        short = tmp_path / "short.pck"
        short.write_bytes(struct.pack("<i", HEADER_SIZE) + b"\x00" * 16)
        with BinaryReader.open_file(short) as reader:
            assert fmt.probe(reader) is False

        # Wrong header size
        bad_hdr = tmp_path / "bad_hdr.pck"
        raw = bytearray(_build_siglus_pck([("00_start", b"abc")]))
        struct.pack_into("<i", raw, 0x00, 0x40)
        bad_hdr.write_bytes(bytes(raw))
        with BinaryReader.open_file(bad_hdr) as reader:
            assert fmt.probe(reader) is False

        # Wrong extension
        wrong_ext = tmp_path / "Scene.bin"
        wrong_ext.write_bytes(_build_siglus_pck([("00_start", b"abc")]))
        with BinaryReader.open_file(wrong_ext) as reader:
            assert fmt.probe(reader) is False

        # Random bytes with .pck extension
        rand_file = tmp_path / "random.pck"
        rand_file.write_bytes(bytes((i * 37 + 13) & 0xFF for i in range(256)))
        with BinaryReader.open_file(rand_file) as reader:
            assert fmt.probe(reader) is False

    def test_no_collision_with_circus_pck(self, tmp_path: Path) -> None:
        siglus_fmt = SiglusPckFormat()
        circus_fmt = CircusPckFormat()

        circus_file = tmp_path / "TITLE.pck"
        circus_file.write_bytes(_build_minimal_circus_pck([("a.crx", b"CRX1"), ("b.crx", b"CRX2")]))
        with BinaryReader.open_file(circus_file) as reader:
            assert circus_fmt.probe(reader) is True
            assert siglus_fmt.probe(reader) is False

        siglus_file = tmp_path / "Scene.pck"
        siglus_file.write_bytes(_build_siglus_pck([("prologue", b"SCENEDATA1"), ("epilogue", b"SCENEDATA2")]))
        with BinaryReader.open_file(siglus_file) as reader:
            assert siglus_fmt.probe(reader) is True
            assert circus_fmt.probe(reader) is False

    def test_corrupt_header_and_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = SiglusPckFormat()

        # Header size out of range (> 0x1000)
        raw_hdr = bytearray(_build_siglus_pck([("s0", b"data")]))
        struct.pack_into("<i", raw_hdr, 0x00, 0x2000)
        p_hdr = tmp_path / "big_hdr.pck"
        p_hdr.write_bytes(bytes(raw_hdr))
        with BinaryReader.open_file(p_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_hdr)

        # Mismatched counts (scene_name_index_cnt != scene_info_cnt)
        raw_cnt = bytearray(_build_siglus_pck([("s0", b"data")]))
        struct.pack_into("<i", raw_cnt, 0x48, 2)
        p_cnt = tmp_path / "bad_cnt.pck"
        p_cnt.write_bytes(bytes(raw_cnt))
        with BinaryReader.open_file(p_cnt) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_cnt)

        # Count == 0
        raw_zero = bytearray(_build_siglus_pck([("s0", b"data")]))
        struct.pack_into("<i", raw_zero, 0x38, 0)
        struct.pack_into("<i", raw_zero, 0x48, 0)
        struct.pack_into("<i", raw_zero, 0x50, 0)
        p_zero = tmp_path / "zero_cnt.pck"
        p_zero.write_bytes(bytes(raw_zero))
        with BinaryReader.open_file(p_zero) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_zero)

        # Scene name index entry points out of bounds of name table
        raw_name_oob = bytearray(_build_siglus_pck([("s0", b"data")]))
        struct.pack_into("<ii", raw_name_oob, HEADER_SIZE, 0, 999)
        p_name_oob = tmp_path / "name_oob.pck"
        p_name_oob.write_bytes(bytes(raw_name_oob))
        with BinaryReader.open_file(p_name_oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_name_oob)

        # Scene info entry extends beyond EOF
        raw_data_oob = bytearray(_build_siglus_pck([("s0", b"data")]))
        info_off = struct.unpack_from("<i", raw_data_oob, 0x44)[0]
        struct.pack_into("<ii", raw_data_oob, info_off, 0, 9999)
        p_data_oob = tmp_path / "data_oob.pck"
        p_data_oob.write_bytes(bytes(raw_data_oob))
        with BinaryReader.open_file(p_data_oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_data_oob)

    def test_encrypted_extra_key_raises_encrypted_archive_error(self, tmp_path: Path) -> None:
        enc_path = tmp_path / "Scene.pck"
        enc_path.write_bytes(
            _build_siglus_pck(
                [("00_op", b"\xAA\xBB\xCC\xDD")],
                extra_key_use=1,
            )
        )

        with pytest.raises(EncryptedArchiveError, match="SiglusEngine"):
            garex.open_archive(enc_path, backend="native")

    def test_open_list_and_read_synthetic_utf16_japanese_scenes(self, tmp_path: Path) -> None:
        s1_data = b"SIGLUS_SCENE_BYTECODE_PROLOGUE" * 3
        s2_data = b"\x01\x02\x03\x04\x05\x06\x07\x08"
        s3_data = b""

        arc_path = tmp_path / "Scene.pck"
        arc_path.write_bytes(
            _build_siglus_pck(
                [
                    ("00_序章", s1_data),
                    ("01_夏の日", s2_data),
                    ("empty_scene", s3_data),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "SIGLUS/PCK"
            entries = arc.entries()
            assert len(entries) == 3
            assert [e.name for e in entries] == [
                "00_序章.ss",
                "01_夏の日.ss",
                "empty_scene.ss",
            ]
            assert all(e.type == "script" for e in entries)
            assert arc.read("00_序章.ss") == s1_data
            assert arc.read("01_夏の日.ss") == s2_data
            assert arc.read("empty_scene.ss") == s3_data
