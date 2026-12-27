"""Integration, round-trip, and hardening tests for pure-Python MAI (.arc) decoder."""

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

MAI_MAGIC = b"MAI\n"
HEADER_SIZE = 0x10
ENTRY_SIZE = 0x18
DIR_ENTRY_SIZE = 0x08


def _build_mai(
    entries: list[tuple[str, bytes]],
    *,
    folders: list[tuple[str, int]] | None = None,
    dir_level: int = 0,
    encoding: str = "cp932",
    override_file_size: int | None = None,
) -> bytes:
    """Build a synthetic MAI (.arc) archive.

    ``entries`` is a list of ``(name, payload)`` pairs where ``name`` fits in 16 bytes.
    ``folders`` is an optional list of ``(folder_name, start_index)`` pairs where
    ``folder_name`` fits in 4 bytes.
    """
    dir_list = folders or []
    effective_dir_level = dir_level if folders is None else (dir_level or 2)
    count = len(entries)
    dir_entries = len(dir_list)
    index_end = HEADER_SIZE + count * ENTRY_SIZE + dir_entries * DIR_ENTRY_SIZE

    index_buf = bytearray()
    payload_buf = bytearray()
    cursor = index_end
    for name, payload in entries:
        raw_name = name.encode(encoding)
        assert len(raw_name) <= 16
        name_field = raw_name.ljust(16, b"\x00")
        index_buf.extend(name_field)
        index_buf.extend(struct.pack("<II", cursor, len(payload)))
        payload_buf.extend(payload)
        cursor += len(payload)

    folder_buf = bytearray()
    for folder_name, start_idx in dir_list:
        raw_folder = folder_name.encode(encoding)
        assert len(raw_folder) <= 4
        folder_buf.extend(raw_folder.ljust(4, b"\x00"))
        folder_buf.extend(struct.pack("<i", start_idx))

    total_size = index_end + len(payload_buf)
    header_file_size = total_size if override_file_size is None else override_file_size
    header = struct.pack(
        "<4sIiBBH",
        MAI_MAGIC,
        header_file_size,
        count,
        0,
        effective_dir_level,
        dir_entries,
    )
    return bytes(header + index_buf + folder_buf + payload_buf)


class TestNativeMai:
    """Test suite for MAI (.arc) native archive format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("MAI")
        assert fmt is not None
        assert fmt.tag == "MAI"
        assert fmt.extensions == ("arc",)
        assert fmt.can_write is True
        assert get_native_format("MAI/ARC") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("MAI")
        assert fmt is not None
        backend = NativeBackend()

        # Random data
        rand_file = tmp_path / "random.arc"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(rand_file) is None

        # Truncated header (< 16 bytes)
        tiny_file = tmp_path / "tiny.arc"
        tiny_file.write_bytes(b"MAI\n\x00\x00\x00\x00")
        with BinaryReader.open_file(tiny_file) as reader:
            assert not fmt.probe(reader)

        # Wrong magic
        wrong_magic = tmp_path / "wrong.arc"
        data = bytearray(_build_mai([("test.txt", b"hello")]))
        data[:4] = b"NOPE"
        wrong_magic.write_bytes(bytes(data))
        with BinaryReader.open_file(wrong_magic) as reader:
            assert not fmt.probe(reader)

        # File size mismatch
        mismatch = tmp_path / "mismatch.arc"
        mismatch.write_bytes(_build_mai([("test.txt", b"hello")], override_file_size=9999))
        with BinaryReader.open_file(mismatch) as reader:
            assert not fmt.probe(reader)

        # Zero count
        zero_count = tmp_path / "zero.arc"
        zero_count.write_bytes(struct.pack("<4sIiBBH", MAI_MAGIC, 16, 0, 0, 0, 0))
        with BinaryReader.open_file(zero_count) as reader:
            assert not fmt.probe(reader)

        # Insane count (> 0xFFFFF)
        huge_count = tmp_path / "huge.arc"
        huge_count.write_bytes(struct.pack("<4sIiBBH", MAI_MAGIC, 32, 0x100000, 0, 0, 0) + b"\x00" * 16)
        with BinaryReader.open_file(huge_count) as reader:
            assert not fmt.probe(reader)

        # Valid archive passes probe
        valid_file = tmp_path / "valid.arc"
        valid_file.write_bytes(_build_mai([("test.txt", b"hello")]))
        with BinaryReader.open_file(valid_file) as reader:
            assert fmt.probe(reader)
        probe_info = backend.probe(valid_file)
        assert probe_info is not None
        assert probe_info["format"] == "MAI"

    def test_open_list_read_flat_and_type_detection(self, tmp_path: Path) -> None:
        cm_data = b"CM\x00\x00cm-image-bytes"
        am_data = b"AM\x00\x00am-image-bytes"
        bmp_data = b"BM\x00\x00bmp-image-bytes"
        txt_data = b"MAI script text\n"
        empty_data = b""

        arc_path = tmp_path / "data.arc"
        arc_path.write_bytes(
            _build_mai(
                [
                    ("pic1", cm_data),
                    ("pic2", am_data),
                    ("pic3", bmp_data),
                    ("story.txt", txt_data),
                    ("empty.bin", empty_data),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "MAI"
            entries = arc.entries()
            assert [e.name for e in entries] == ["pic1", "pic2", "pic3", "story.txt", "empty.bin"]
            assert entries[0].type == "image"
            assert entries[1].type == "image"
            assert entries[2].type == "image"
            assert entries[3].type == "script"
            assert entries[4].size == 0

            assert arc.read("pic1") == cm_data
            assert arc.read("pic2") == am_data
            assert arc.read("pic3") == bmp_data
            assert arc.read("story.txt") == txt_data
            assert arc.read("empty.bin") == empty_data

    def test_open_list_read_hierarchical_folders(self, tmp_path: Path) -> None:
        arc_path = tmp_path / "hier.arc"
        arc_path.write_bytes(
            _build_mai(
                [
                    ("root.txt", b"root"),
                    ("bg01.bmp", b"BMbg01"),
                    ("bg02.bmp", b"BMbg02"),
                    ("bgm1.wav", b"RIFFwav"),
                ],
                folders=[("bg", 1), ("bgm", 3)],
                dir_level=2,
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            entries = arc.entries()
            assert [e.name for e in entries] == [
                "root.txt",
                "bg/bg01.bmp",
                "bg/bg02.bmp",
                "bgm/bgm1.wav",
            ]
            assert arc.read("root.txt") == b"root"
            assert arc.read("bg/bg01.bmp") == b"BMbg01"
            assert arc.read("bg/bg02.bmp") == b"BMbg02"
            assert arc.read("bgm/bgm1.wav") == b"RIFFwav"

    def test_mask_arc_type_is_image(self, tmp_path: Path) -> None:
        arc_path = tmp_path / "mask.arc"
        arc_path.write_bytes(_build_mai([("m001", b"\x00\x01\x02\x03maskdata")]))

        with garex.open_archive(arc_path, backend="native") as arc:
            entries = arc.entries()
            assert len(entries) == 1
            assert entries[0].type == "image"
            assert arc.read("m001") == b"\x00\x01\x02\x03maskdata"

    def test_create_roundtrip_flat_and_hierarchical(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        files_map = {
            "readme.txt": b"hello mai\n",
            "bg/scene01.bmp": b"BM" + b"\x11\x22" * 16,
            "se/click.wav": b"RIFF" + b"\x00" * 12,
            "zero.dat": b"",
        }
        for rel, content in files_map.items():
            full = src_dir / rel
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_bytes(content)

        out_arc = tmp_path / "created.arc"
        backend = NativeBackend()
        res = backend.create_archive(
            out_arc,
            list(files_map.keys()),
            base_dir=src_dir,
            format="MAI",
        )
        assert res["format"] == "MAI"
        assert res["entries_count"] == len(files_map)

        with garex.open_archive(out_arc, backend="native") as arc:
            assert arc.format == "MAI"
            for rel, content in files_map.items():
                assert arc.read(rel) == content

        ext_dir = tmp_path / "ext"
        backend.extract(out_arc, ext_dir)
        for rel, content in files_map.items():
            assert (ext_dir / rel).read_bytes() == content

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = get_native_format("MAI")
        assert fmt is not None
        out = tmp_path / "bad.arc"

        # Empty file list
        with out.open("wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, [], base_dir=tmp_path)

        # Filename exceeding 16 bytes
        long_name = "a" * 17 + ".bin"
        (tmp_path / long_name).write_bytes(b"x")
        with out.open("wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, [long_name], base_dir=tmp_path)

        # Folder name exceeding 4 bytes
        long_dir = "folder"
        (tmp_path / long_dir).mkdir()
        (tmp_path / long_dir / "a.bin").write_bytes(b"x")
        with out.open("wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, [f"{long_dir}/a.bin"], base_dir=tmp_path)

    def test_corrupt_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("MAI")
        assert fmt is not None

        # Truncated header
        short = tmp_path / "short.arc"
        short.write_bytes(b"MAI\n\x00\x00")
        with BinaryReader.open_file(short) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short)

        # Empty filename
        empty_name = tmp_path / "empty_name.arc"
        index_end = HEADER_SIZE + ENTRY_SIZE
        hdr = struct.pack("<4sIiBBH", MAI_MAGIC, index_end + 4, 1, 0, 0, 0)
        idx = b"\x00" * 16 + struct.pack("<II", index_end, 4)
        empty_name.write_bytes(hdr + idx + b"data")
        with BinaryReader.open_file(empty_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name)

        # Entry payload extends past EOF
        oob = tmp_path / "oob.arc"
        oob_end = HEADER_SIZE + ENTRY_SIZE
        oob_hdr = struct.pack("<4sIiBBH", MAI_MAGIC, oob_end + 4, 1, 0, 0, 0)
        oob_idx = b"a.bin".ljust(16, b"\x00") + struct.pack("<II", oob_end, 999)
        oob.write_bytes(oob_hdr + oob_idx + b"tiny")
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # Entry payload overlaps directory index
        ovl = tmp_path / "ovl.arc"
        ovl_end = HEADER_SIZE + ENTRY_SIZE
        ovl_hdr = struct.pack("<4sIiBBH", MAI_MAGIC, ovl_end + 4, 1, 0, 0, 0)
        ovl_idx = b"a.bin".ljust(16, b"\x00") + struct.pack("<II", HEADER_SIZE, 4)
        ovl.write_bytes(ovl_hdr + ovl_idx + b"data")
        with BinaryReader.open_file(ovl) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, ovl)

        # Folder start index out of bounds
        bad_folder = tmp_path / "bad_folder.arc"
        bf_end = HEADER_SIZE + ENTRY_SIZE + DIR_ENTRY_SIZE
        bf_hdr = struct.pack("<4sIiBBH", MAI_MAGIC, bf_end + 4, 1, 0, 2, 1)
        bf_idx = b"a.bin".ljust(16, b"\x00") + struct.pack("<II", bf_end, 4)
        bf_dir = b"bg\x00\x00" + struct.pack("<i", 99)
        bad_folder.write_bytes(bf_hdr + bf_idx + bf_dir + b"data")
        with BinaryReader.open_file(bad_folder) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_folder)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        arc_path = tmp_path / "parity.arc"
        arc_path.write_bytes(
            _build_mai(
                [
                    ("alpha.txt", b"bridge parity payload alpha"),
                    ("beta.bin", b"\x00\x01\x02\x03" * 16),
                ],
                folders=[("sub", 1)],
                dir_level=2,
            )
        )

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "MAI"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name.replace("\\", "/") == ne.name
                assert be.size == ne.size
                assert bridge_arc.read(be.name) == native_data[ne.name]
