"""Integration, round-trip, and hardening tests for pure-Python Hexenhaus ARCC decoder."""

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

ARCC_MAGIC = b"ARCC"
NAME_MAGIC = b"NAME"
NIDX_MAGIC = b"NIDX"
EIDX_MAGIC = b"EIDX"
CINF_MAGIC = b"CINF"
ADDR_MAGIC = b"ADDR"
FILE_MAGIC = b"FILE"

HEADER_SIZE = 0x2A
NAME_SECTION_SIZE = 0x0E
FILE_HEADER_SIZE = 0x22
NAME_XOR_KEY = 0x69


def _xor_name(raw: bytes) -> bytes:
    return bytes(b ^ NAME_XOR_KEY for b in raw)


def _build_arcc(
    entries: list[tuple[str, bytes]],
    *,
    encoding: str = "cp932",
    include_file_magic: bool = True,
    file_size_override: dict[int, int] | None = None,
) -> bytes:
    """Build a synthetic Hexenhaus ARCC archive."""
    count = len(entries)
    encoded = [(name.encode(encoding), payload) for name, payload in entries]

    nidx = bytearray(NIDX_MAGIC)
    eidx = bytearray(EIDX_MAGIC)
    cinf = bytearray(CINF_MAGIC)
    rel_cinf_offset = 0
    for raw_name, _payload in encoded:
        nidx.extend(struct.pack("<HIH", 0, rel_cinf_offset, 0))
        eidx.extend(b"\x00" * 8)
        cinf_rec = (
            b"\x00" * 6
            + struct.pack("<HH", len(raw_name), 0)
            + _xor_name(raw_name)
            + b"\x00\x00"
        )
        cinf.extend(cinf_rec)
        rel_cinf_offset += len(cinf_rec)

    addr_offset = HEADER_SIZE + NAME_SECTION_SIZE + len(nidx) + len(eidx) + len(cinf)
    addr_section_size = 4 + 12 * count
    data_cursor = addr_offset + addr_section_size

    addr = bytearray(ADDR_MAGIC)
    data = bytearray()
    for idx, (_raw_name, payload) in enumerate(encoded):
        addr.extend(struct.pack("<HqH", 0, data_cursor, 0))
        if include_file_magic:
            declared_size = (
                file_size_override[idx]
                if file_size_override and idx in file_size_override
                else len(payload)
            )
            chunk = (
                FILE_MAGIC
                + b"\x00" * 20
                + struct.pack("<I", declared_size)
                + b"\x00" * 6
                + payload
            )
        else:
            chunk = b"BAD!" + b"\x00" * (FILE_HEADER_SIZE - 4) + payload
        data.extend(chunk)
        data_cursor += len(chunk)

    header = ARCC_MAGIC + b"\x00" * 16 + struct.pack("<i", count) + b"\x00" * 18
    name_sec = NAME_MAGIC + struct.pack("<q", addr_offset) + b"\x00\x00"
    assert len(header) == HEADER_SIZE
    assert len(name_sec) == NAME_SECTION_SIZE
    return bytes(header + name_sec + nidx + eidx + cinf + addr + data)


class TestNativeArcc:
    """Test suite for Hexenhaus ARCC (.arc) native format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("ARCC")
        assert fmt is not None
        assert fmt.tag == "ARCC"
        assert fmt.extensions == ("arc",)
        assert fmt.can_write is True
        assert get_native_format("HEXENHAUS/ARCC") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("ARCC")
        assert fmt is not None
        backend = NativeBackend()

        # Random bytes
        rand_file = tmp_path / "random.arc"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(rand_file) is None

        # Truncated header
        tiny_file = tmp_path / "tiny.arc"
        tiny_file.write_bytes(b"ARCC\x00\x00\x00\x00")
        with BinaryReader.open_file(tiny_file) as reader:
            assert not fmt.probe(reader)

        # Wrong magic
        wrong_magic = bytearray(_build_arcc([("a.txt", b"hello")]))
        wrong_magic[0:4] = b"NOPE"
        wrong_path = tmp_path / "wrong.arc"
        wrong_path.write_bytes(bytes(wrong_magic))
        with BinaryReader.open_file(wrong_path) as reader:
            assert not fmt.probe(reader)

        # Missing NAME section tag
        bad_name = bytearray(_build_arcc([("a.txt", b"hello")]))
        bad_name[0x2A:0x2E] = b"XXXX"
        bad_name_path = tmp_path / "bad_name.arc"
        bad_name_path.write_bytes(bytes(bad_name))
        with BinaryReader.open_file(bad_name_path) as reader:
            assert not fmt.probe(reader)

        # Missing NIDX section tag
        bad_nidx = bytearray(_build_arcc([("a.txt", b"hello")]))
        bad_nidx[0x38:0x3C] = b"XXXX"
        bad_nidx_path = tmp_path / "bad_nidx.arc"
        bad_nidx_path.write_bytes(bytes(bad_nidx))
        with BinaryReader.open_file(bad_nidx_path) as reader:
            assert not fmt.probe(reader)

        # Zero count
        zero_count = bytearray(_build_arcc([("a.txt", b"hello")]))
        struct.pack_into("<i", zero_count, 0x14, 0)
        zero_path = tmp_path / "zero.arc"
        zero_path.write_bytes(bytes(zero_count))
        with BinaryReader.open_file(zero_path) as reader:
            assert not fmt.probe(reader)

        # Insane count (>= 0x40000)
        huge_count = bytearray(_build_arcc([("a.txt", b"hello")]))
        struct.pack_into("<i", huge_count, 0x14, 0x40000)
        huge_path = tmp_path / "huge.arc"
        huge_path.write_bytes(bytes(huge_count))
        with BinaryReader.open_file(huge_path) as reader:
            assert not fmt.probe(reader)

        # Valid archive passes probe
        valid_file = tmp_path / "valid.arc"
        valid_file.write_bytes(_build_arcc([("test.txt", b"hello hexenhaus")]))
        with BinaryReader.open_file(valid_file) as reader:
            assert fmt.probe(reader)
        probe_info = backend.probe(valid_file)
        assert probe_info is not None
        assert probe_info["format"] == "ARCC"

    def test_open_list_read_and_cp932_names(self, tmp_path: Path) -> None:
        script_data = b"Hexenhaus script payload\n" * 4
        cg_data = b"\x89PNG\r\n\x1a\n" + b"\x11\x22\x33\x44" * 8
        jp_data = b"cp932 filename content"

        arc_path = tmp_path / "sample.arc"
        arc_path.write_bytes(
            _build_arcc(
                [
                    ("intro.txt", script_data),
                    ("title.png", cg_data),
                    ("背景_01.bmp", jp_data),
                    ("ignored_empty.bin", b""),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "ARCC"
            entries = arc.entries()
            assert [e.name for e in entries] == ["intro.txt", "title.png", "背景_01.bmp"]
            assert entries[0].size == len(script_data)
            assert entries[1].size == len(cg_data)
            assert entries[2].size == len(jp_data)
            assert entries[0].type == "script"
            assert entries[1].type == "image"
            assert entries[2].type == "image"

            assert arc.read("intro.txt") == script_data
            assert arc.read("title.png") == cg_data
            assert arc.read("背景_01.bmp") == jp_data

    def test_create_roundtrip_and_extract(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        files_map = {
            "readme.txt": b"hello hexenhaus arcc\n",
            "data.bin": b"\x00\x01\x02\x03" * 32,
            "voice.wav": b"RIFF\x24\x00\x00\x00WAVEfmt ",
        }
        for rel, content in files_map.items():
            full = src_dir / rel
            full.write_bytes(content)

        out_arc = tmp_path / "created.arc"
        backend = NativeBackend()
        res = backend.create_archive(
            out_arc,
            list(files_map.keys()),
            base_dir=src_dir,
            format="ARCC",
        )
        assert res["format"] == "ARCC"
        assert res["entries_count"] == len(files_map)

        with garex.open_archive(out_arc, backend="native") as arc:
            assert arc.format == "ARCC"
            for rel, content in files_map.items():
                assert arc.read(rel) == content

        ext_dir = tmp_path / "ext"
        backend.extract(out_arc, ext_dir)
        for rel, content in files_map.items():
            assert (ext_dir / rel).read_bytes() == content

    def test_corrupt_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("ARCC")
        assert fmt is not None

        # Truncated header
        short = tmp_path / "short.arc"
        short.write_bytes(b"ARCC\x00\x00")
        with BinaryReader.open_file(short) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short)

        # Invalid magic
        bad_magic = bytearray(_build_arcc([("a.txt", b"hello")]))
        bad_magic[0:4] = b"XXXX"
        bad_magic_path = tmp_path / "bad_magic.arc"
        bad_magic_path.write_bytes(bytes(bad_magic))
        with BinaryReader.open_file(bad_magic_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic_path)

        # Corrupt EIDX tag
        raw = _build_arcc([("a.txt", b"hello")])
        bad_eidx = bytearray(raw)
        eidx_pos = 0x38 + 4 + 8
        bad_eidx[eidx_pos : eidx_pos + 4] = b"XXXX"
        bad_eidx_path = tmp_path / "bad_eidx.arc"
        bad_eidx_path.write_bytes(bytes(bad_eidx))
        with BinaryReader.open_file(bad_eidx_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_eidx_path)

        # Corrupt CINF tag
        bad_cinf = bytearray(raw)
        cinf_pos = eidx_pos + 4 + 8
        bad_cinf[cinf_pos : cinf_pos + 4] = b"XXXX"
        bad_cinf_path = tmp_path / "bad_cinf.arc"
        bad_cinf_path.write_bytes(bytes(bad_cinf))
        with BinaryReader.open_file(bad_cinf_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_cinf_path)

        # Corrupt ADDR offset out of bounds
        bad_addr_off = bytearray(raw)
        struct.pack_into("<q", bad_addr_off, 0x2E, 0x99999)
        bad_addr_off_path = tmp_path / "bad_addr_off.arc"
        bad_addr_off_path.write_bytes(bytes(bad_addr_off))
        with BinaryReader.open_file(bad_addr_off_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_addr_off_path)

        # Corrupt ADDR tag
        bad_addr_tag = bytearray(raw)
        addr_pos = struct.unpack_from("<q", raw, 0x2E)[0]
        bad_addr_tag[addr_pos : addr_pos + 4] = b"XXXX"
        bad_addr_tag_path = tmp_path / "bad_addr_tag.arc"
        bad_addr_tag_path.write_bytes(bytes(bad_addr_tag))
        with BinaryReader.open_file(bad_addr_tag_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_addr_tag_path)

        # Corrupt FILE size extends past EOF
        bad_size = tmp_path / "bad_size.arc"
        bad_size.write_bytes(_build_arcc([("a.txt", b"hello")], file_size_override={0: 9999}))
        with BinaryReader.open_file(bad_size) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_size)

        # FILE offset out of bounds
        bad_file_off = bytearray(raw)
        struct.pack_into("<q", bad_file_off, addr_pos + 4 + 2, 0x99999)
        bad_file_off_path = tmp_path / "bad_file_off.arc"
        bad_file_off_path.write_bytes(bytes(bad_file_off))
        with BinaryReader.open_file(bad_file_off_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_file_off_path)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        entries_data = [
            ("alpha.txt", b"bridge parity payload alpha"),
            ("beta.bin", b"\x00\x01\x02\x03" * 16),
        ]
        arc_path = tmp_path / "parity.arc"
        arc_path.write_bytes(_build_arcc(entries_data))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "ARCC"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert be.size == ne.size
                assert bridge_arc.read(be.name) == native_data[ne.name]
