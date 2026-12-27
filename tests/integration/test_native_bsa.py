"""Integration, round-trip, and hardening tests for pure-Python BSA decoder."""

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

BSA_MAGIC = b"BSAr"
BSA_SUB_MAGIC = ord("c")
HEADER_SIZE = 0x10
V1_NAME_SIZE = 0x20
V1_ENTRY_SIZE = 0x28
V2_ENTRY_SIZE = 0x0C


def _build_bsa_v1(
    records: list[tuple[str, bytes]],
    *,
    version: int = 1,
    encoding: str = "cp932",
) -> bytes:
    """Build a synthetic BSA v1 archive.

    Records starting with ``>`` push a directory; ``<`` pops a directory.
    """
    payloads = bytearray()
    index = bytearray()
    cursor = HEADER_SIZE

    for name, data in records:
        raw_name = name.encode(encoding)
        assert len(raw_name) < V1_NAME_SIZE
        if name.startswith((">", "<")):
            offset, size = 0, 0
        else:
            offset, size = cursor, len(data)
            payloads.extend(data)
            cursor += size
        index.extend(raw_name.ljust(V1_NAME_SIZE, b"\x00"))
        index.extend(struct.pack("<II", offset, size))

    index_offset = cursor
    header = struct.pack(
        "<4sHHHHI",
        BSA_MAGIC,
        BSA_SUB_MAGIC,
        0,
        version,
        len(records),
        index_offset,
    )
    return bytes(header + payloads + index)


def _build_bsa_v2(
    records: list[tuple[str, bytes]],
    *,
    version: int = 2,
    encoding: str = "cp932",
) -> bytes:
    """Build a synthetic BSA v2/v3 archive.

    Records starting with ``>`` push a directory; ``<`` pops a directory.
    """
    payloads = bytearray()
    index = bytearray()
    names_buf = bytearray()
    cursor = HEADER_SIZE

    for name, data in records:
        raw_name = name.encode(encoding) + b"\x00"
        name_offset = len(names_buf)
        names_buf.extend(raw_name)
        if name.startswith((">", "<")):
            offset, size = 0, 0
        else:
            offset, size = cursor, len(data)
            payloads.extend(data)
            cursor += size
        index.extend(struct.pack("<iII", name_offset, offset, size))

    index_offset = cursor
    header = struct.pack(
        "<4sHHHHI",
        BSA_MAGIC,
        BSA_SUB_MAGIC,
        0,
        version,
        len(records),
        index_offset,
    )
    return bytes(header + payloads + index + names_buf)


class TestNativeBsa:
    """Test suite for Bishop BSA native format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("BSA")
        assert fmt is not None
        assert fmt.tag == "BSA"
        assert fmt.extensions == ("bsa",)
        assert fmt.can_write is True
        assert get_native_format("BISHOP/BSA") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("BSA")
        assert fmt is not None
        backend = NativeBackend()

        # Random bytes
        rand_file = tmp_path / "random.bsa"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(rand_file) is None

        # Wrong magic
        wrong_magic = tmp_path / "wrong.bsa"
        wrong_magic.write_bytes(
            struct.pack("<4sHHHHI", b"NOPE", BSA_SUB_MAGIC, 0, 2, 1, HEADER_SIZE)
            + b"\x00" * 32
        )
        with BinaryReader.open_file(wrong_magic) as reader:
            assert not fmt.probe(reader)

        # Wrong sub-magic at offset 4 (must be 'c' == 0x0063)
        wrong_sub = tmp_path / "wrong_sub.bsa"
        wrong_sub.write_bytes(
            struct.pack("<4sHHHHI", BSA_MAGIC, ord("x"), 0, 2, 1, HEADER_SIZE)
            + struct.pack("<iII", 0, HEADER_SIZE, 0)
            + b"a.bin\x00"
        )
        with BinaryReader.open_file(wrong_sub) as reader:
            assert not fmt.probe(reader)

        # Truncated header (< 16 bytes)
        tiny_file = tmp_path / "tiny.bsa"
        tiny_file.write_bytes(BSA_MAGIC + b"c\x00\x00\x00")
        with BinaryReader.open_file(tiny_file) as reader:
            assert not fmt.probe(reader)

        # Invalid version (0 and 4)
        for bad_ver in (0, 4):
            bad_ver_file = tmp_path / f"ver_{bad_ver}.bsa"
            bad_ver_file.write_bytes(
                struct.pack("<4sHHHHI", BSA_MAGIC, BSA_SUB_MAGIC, 0, bad_ver, 1, HEADER_SIZE)
                + struct.pack("<iII", 0, HEADER_SIZE, 0)
                + b"a.bin\x00"
            )
            with BinaryReader.open_file(bad_ver_file) as reader:
                assert not fmt.probe(reader)

        # Zero / negative count
        for bad_count in (0, -1):
            bad_cnt_file = tmp_path / f"cnt_{bad_count}.bsa"
            bad_cnt_file.write_bytes(
                struct.pack("<4sHHHhI", BSA_MAGIC, BSA_SUB_MAGIC, 0, 1, bad_count, HEADER_SIZE)
                + b"\x00" * V1_ENTRY_SIZE
            )
            with BinaryReader.open_file(bad_cnt_file) as reader:
                assert not fmt.probe(reader)

        # index_offset < HEADER_SIZE or >= file_size
        bad_off = tmp_path / "bad_off.bsa"
        bad_off.write_bytes(
            struct.pack("<4sHHHHI", BSA_MAGIC, BSA_SUB_MAGIC, 0, 2, 1, 8)
            + b"\x00" * 32
        )
        with BinaryReader.open_file(bad_off) as reader:
            assert not fmt.probe(reader)

        eof_off = tmp_path / "eof_off.bsa"
        eof_off.write_bytes(
            struct.pack("<4sHHHHI", BSA_MAGIC, BSA_SUB_MAGIC, 0, 2, 1, HEADER_SIZE)
        )
        with BinaryReader.open_file(eof_off) as reader:
            assert not fmt.probe(reader)

        # Truncated index table
        trunc_idx = tmp_path / "trunc_idx.bsa"
        trunc_idx.write_bytes(
            struct.pack("<4sHHHHI", BSA_MAGIC, BSA_SUB_MAGIC, 0, 1, 2, HEADER_SIZE)
            + b"\x00" * V1_ENTRY_SIZE
        )
        with BinaryReader.open_file(trunc_idx) as reader:
            assert not fmt.probe(reader)

    def test_open_list_read_v1_hierarchical(self, tmp_path: Path) -> None:
        records = [
            (">img", b""),
            ("bg01.png", b"\x89PNG\r\n\x1a\n" + b"v1-bg"),
            (">sub", b""),
            ("voice01.ogg", b"OggS" + b"v1-audio"),
            ("<", b""),
            ("<", b""),
            ("script.txt", b"scene 01\n"),
            ("empty.bin", b""),
        ]
        arc_path = tmp_path / "v1.bsa"
        arc_path.write_bytes(_build_bsa_v1(records))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "BSA"
            entries = arc.entries()
            assert [e.name for e in entries] == [
                "img/bg01.png",
                "img/sub/voice01.ogg",
                "script.txt",
                "empty.bin",
            ]
            assert entries[0].type == "image"
            assert entries[1].type == "audio"
            assert entries[2].type == "script"
            assert arc.read("img/bg01.png") == b"\x89PNG\r\n\x1a\n" + b"v1-bg"
            assert arc.read("img/sub/voice01.ogg") == b"OggS" + b"v1-audio"
            assert arc.read("script.txt") == b"scene 01\n"
            assert arc.read("empty.bin") == b""

    def test_open_list_read_v2_and_v3_hierarchical(self, tmp_path: Path) -> None:
        long_name = "very_long_bishop_resource_filename_exceeding_32_bytes.txt"
        records = [
            (">背景", b""),
            ("空_01.bmp", b"BM\x00\x00\x00\x00"),
            ("<", b""),
            (long_name, b"long name payload"),
        ]
        for version in (2, 3):
            arc_path = tmp_path / f"v{version}.bsa"
            arc_path.write_bytes(_build_bsa_v2(records, version=version))

            with garex.open_archive(arc_path, backend="native") as arc:
                assert arc.format == "BSA"
                entries = arc.entries()
                assert [e.name for e in entries] == ["背景/空_01.bmp", long_name]
                assert arc.read("背景/空_01.bmp") == b"BM\x00\x00\x00\x00"
                assert arc.read(long_name) == b"long name payload"

    def test_v2_falls_back_to_v1_layout(self, tmp_path: Path) -> None:
        """GARbro tries ReadV2 when version > 1, then falls back to ReadV1."""
        records = [("alpha.txt", b"fallback payload")]
        arc_path = tmp_path / "fallback.bsa"
        arc_path.write_bytes(_build_bsa_v1(records, version=2))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "BSA"
            entries = arc.entries()
            assert [e.name for e in entries] == ["alpha.txt"]
            assert arc.read("alpha.txt") == b"fallback payload"

    def test_create_roundtrip_and_extract(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        (src_dir / "img" / "cg").mkdir(parents=True)
        (src_dir / "snd").mkdir(parents=True)
        files_map = {
            "readme.txt": b"hello bishop bsa\n",
            "img/cg/title_with_a_very_long_filename_for_v2.png": b"\x89PNG\r\n\x1a\n" + b"X" * 32,
            "img/背景.bmp": b"BM" + b"\x00" * 10,
            "snd/empty.wav": b"",
        }
        for rel, content in files_map.items():
            (src_dir / rel).write_bytes(content)

        out_arc = tmp_path / "created.bsa"
        backend = NativeBackend()
        res = backend.create_archive(
            out_arc,
            list(files_map.keys()),
            base_dir=src_dir,
            format="BSA",
        )
        assert res["format"] == "BSA"
        assert res["entries_count"] == len(files_map)

        with garex.open_archive(out_arc, backend="native") as arc:
            assert arc.format == "BSA"
            assert {e.name for e in arc.entries()} == set(files_map.keys())
            for rel, content in files_map.items():
                assert arc.read(rel) == content

        ext_dir = tmp_path / "ext"
        backend.extract(out_arc, ext_dir)
        for rel, content in files_map.items():
            assert (ext_dir / rel).read_bytes() == content

    def test_corrupt_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("BSA")
        assert fmt is not None

        # Truncated header
        short = tmp_path / "short.bsa"
        short.write_bytes(BSA_MAGIC + b"c\x00")
        with BinaryReader.open_file(short) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short)

        # Invalid magic
        bad_magic = tmp_path / "bad_magic.bsa"
        bad_magic.write_bytes(b"XXXX" + b"\x00" * 32)
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Negative count
        neg_cnt = tmp_path / "neg_cnt.bsa"
        neg_cnt.write_bytes(
            struct.pack("<4sHHHhI", BSA_MAGIC, BSA_SUB_MAGIC, 0, 1, -2, HEADER_SIZE)
        )
        with BinaryReader.open_file(neg_cnt) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, neg_cnt)

        # Empty entry name in V1
        empty_v1 = tmp_path / "empty_v1.bsa"
        empty_v1.write_bytes(
            struct.pack("<4sHHHHI", BSA_MAGIC, BSA_SUB_MAGIC, 0, 1, 1, HEADER_SIZE)
            + b"\x00" * V1_NAME_SIZE
            + struct.pack("<II", HEADER_SIZE, 0)
        )
        with BinaryReader.open_file(empty_v1) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_v1)

        # Negative V2 name_offset
        neg_name_off = tmp_path / "neg_name_off.bsa"
        neg_name_off.write_bytes(
            struct.pack("<4sHHHHI", BSA_MAGIC, BSA_SUB_MAGIC, 0, 2, 1, HEADER_SIZE)
            + struct.pack("<iII", -1, HEADER_SIZE, 0)
            + b"a.bin\x00"
        )
        with BinaryReader.open_file(neg_name_off) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, neg_name_off)

        # Out-of-bounds V2 name_offset
        oob_name_off = tmp_path / "oob_name_off.bsa"
        oob_name_off.write_bytes(
            struct.pack("<4sHHHHI", BSA_MAGIC, BSA_SUB_MAGIC, 0, 2, 1, HEADER_SIZE)
            + struct.pack("<iII", 999, HEADER_SIZE, 0)
            + b"a.bin\x00"
        )
        with BinaryReader.open_file(oob_name_off) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_name_off)

        # Entry payload extends past EOF
        oob_payload = tmp_path / "oob_payload.bsa"
        oob_payload.write_bytes(
            struct.pack("<4sHHHHI", BSA_MAGIC, BSA_SUB_MAGIC, 0, 2, 1, HEADER_SIZE)
            + struct.pack("<iII", 0, HEADER_SIZE, 9999)
            + b"a.bin\x00"
        )
        with BinaryReader.open_file(oob_payload) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_payload)

        # Entry payload overlaps header (< 0x10)
        ovl_header = tmp_path / "ovl_header.bsa"
        ovl_header.write_bytes(
            struct.pack("<4sHHHHI", BSA_MAGIC, BSA_SUB_MAGIC, 0, 1, 1, HEADER_SIZE)
            + b"a.bin".ljust(V1_NAME_SIZE, b"\x00")
            + struct.pack("<II", 4, 8)
        )
        with BinaryReader.open_file(ovl_header) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, ovl_header)

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = get_native_format("BSA")
        assert fmt is not None
        out = tmp_path / "out.bsa"

        with pytest.raises(ValueError, match="entry count"):
            with out.open("wb") as fh:
                fmt.create(fh, [], base_dir=tmp_path)

        with pytest.raises(ValueError, match="Invalid"):
            with out.open("wb") as fh:
                fmt.create(fh, ["bad\x00name.txt"], base_dir=tmp_path)

        with pytest.raises(ValueError, match="Invalid"):
            with out.open("wb") as fh:
                fmt.create(fh, [">reserved.txt"], base_dir=tmp_path)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        cases = {
            "v1": _build_bsa_v1(
                [
                    (">dir", b""),
                    ("alpha.txt", b"bridge parity v1 alpha"),
                    ("<", b""),
                    ("beta.bin", b"\x00\x01\x02\x03" * 8),
                ]
            ),
            "v2": _build_bsa_v2(
                [
                    (">dir", b""),
                    ("alpha.txt", b"bridge parity v2 alpha"),
                    ("<", b""),
                    ("beta.bin", b"\x04\x05\x06\x07" * 8),
                ]
            ),
        }

        for label, blob in cases.items():
            arc_path = tmp_path / f"parity_{label}.bsa"
            arc_path.write_bytes(blob)

            with garex.open_archive(arc_path, backend="native") as native_arc:
                native_entries = native_arc.entries()
                native_data = {e.name: native_arc.read(e.name) for e in native_entries}

            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert bridge_arc.format == "BSA"
                bridge_entries = bridge_arc.entries()
                assert len(bridge_entries) == len(native_entries)
                for ne, be in zip(native_entries, bridge_entries, strict=True):
                    assert be.name.replace("\\", "/") == ne.name
                    assert be.size == ne.size
                    assert bridge_arc.read(be.name) == native_data[ne.name]
