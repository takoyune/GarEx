"""Integration and hardening tests for pure-Python PAK/FilePack format."""

from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError, UnsupportedFormatError

MAGIC = b"FilePack"
HEADER_SIZE = 0x0C
NAME_SIZE = 0x20
ENTRY_SIZE = 0x28


def _xor_ff(data: bytes) -> bytes:
    return bytes(b ^ 0xFF for b in data)


def _build_filepack(
    entries: list[tuple[str, bytes]],
    *,
    magic: bytes = MAGIC,
    count_override: int | None = None,
    name_overrides: dict[str, bytes] | None = None,
    placement_overrides: dict[str, tuple[int, int]] | None = None,
) -> bytes:
    """Build a synthetic PAK/FilePack archive in memory."""
    count = count_override if count_override is not None else len(entries)
    index_end = HEADER_SIZE + len(entries) * ENTRY_SIZE

    header = struct.pack("<8si", magic, count)
    index = bytearray()
    payload = bytearray()
    cur_offset = index_end

    for name, data in entries:
        if name_overrides and name in name_overrides:
            raw_name = name_overrides[name]
        else:
            raw_name = _xor_ff(name.encode("cp932").ljust(NAME_SIZE, b"\x00"))
        assert len(raw_name) == NAME_SIZE

        if placement_overrides and name in placement_overrides:
            size, offset = placement_overrides[name]
        else:
            size, offset = len(data), cur_offset

        index += raw_name
        index += struct.pack("<II", size, offset)
        payload += data
        cur_offset += len(data)

    return header + bytes(index) + bytes(payload)


class TestNativePakFilePack:
    """Test suite for PAK/FilePack (Palette) native archive format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("PAK/FilePack")
        assert fmt is not None
        assert fmt.tag == "PAK/FilePack"
        assert "pak" in fmt.extensions
        assert fmt.aliases == ("PALETTE/PAK", "FILEPACK")
        assert fmt.can_write is True
        assert get_native_format("PALETTE/PAK") is fmt
        assert get_native_format("FILEPACK") is fmt

    def test_open_list_read_mixed(self, tmp_path: Path) -> None:
        pga = b"PGA\x00image-payload"
        ogg = b"OggS\x00\x02audio-payload"
        wav = b"RIFF\x24\x00\x00\x00WAVEfmt "
        empty = b""

        arc_path = tmp_path / "data.pak"
        arc_path.write_bytes(
            _build_filepack(
                [
                    ("bg01.pga", pga),
                    ("bgm01.ogg", ogg),
                    ("se01.wav", wav),
                    ("empty.bin", empty),
                ]
            )
        )

        backend = NativeBackend()
        probe_res = backend.probe(arc_path)
        assert probe_res is not None
        assert probe_res["format"] == "PAK/FilePack"

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "PAK/FilePack"
            entries = arc.entries()
            assert len(entries) == 4

            expected_offset = HEADER_SIZE + 4 * ENTRY_SIZE
            assert entries[0].name == "bg01.pga"
            assert entries[0].size == len(pga)
            assert entries[0].offset == expected_offset
            expected_offset += len(pga)

            assert entries[1].name == "bgm01.ogg"
            assert entries[1].size == len(ogg)
            assert entries[1].offset == expected_offset
            assert entries[1].type == "audio"
            expected_offset += len(ogg)

            assert entries[2].name == "se01.wav"
            assert entries[2].size == len(wav)
            assert entries[2].offset == expected_offset
            assert entries[2].type == "audio"
            expected_offset += len(wav)

            assert entries[3].name == "empty.bin"
            assert entries[3].size == 0
            assert entries[3].offset == expected_offset

            assert arc.read("bg01.pga") == pga
            assert arc.read("bgm01.ogg") == ogg
            assert arc.read("se01.wav") == wav
            assert arc.read("empty.bin") == empty

    def test_shift_jis_entry_name(self, tmp_path: Path) -> None:
        jp_name = "背景_01.pga"
        payload = b"SJIS_FILEPACK_DATA" * 3
        arc_path = tmp_path / "sjis.pak"
        arc_path.write_bytes(_build_filepack([(jp_name, payload)]))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert [e.name for e in arc.entries()] == [jp_name]
            assert arc.read(jp_name) == payload

    def test_probe_rejects_invalid(self, tmp_path: Path) -> None:
        fmt = get_native_format("PAK/FilePack")
        assert fmt is not None
        backend = NativeBackend()

        # Wrong magic
        bad_magic = tmp_path / "bad_magic.pak"
        bad_magic.write_bytes(_build_filepack([("a.bin", b"1234")], magic=b"FileNope"))
        assert backend.probe(bad_magic) is None
        with pytest.raises(UnsupportedFormatError):
            garex.open_archive(bad_magic, backend="native")

        # Random bytes
        rand_file = tmp_path / "random.pak"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)

        # Truncated header
        for size in (0, 4, 8, 11):
            tiny = tmp_path / f"tiny_{size}.pak"
            tiny.write_bytes((MAGIC + struct.pack("<i", 1))[:size])
            with BinaryReader.open_file(tiny) as reader:
                assert not fmt.probe(reader)

        # Invalid counts
        for count in (0, -1, 0x40000):
            bad_cnt = tmp_path / f"bad_cnt_{count}.pak"
            bad_cnt.write_bytes(struct.pack("<8si", MAGIC, count))
            with BinaryReader.open_file(bad_cnt) as reader:
                assert not fmt.probe(reader)

        # Truncated index table
        trunc_idx = tmp_path / "trunc_idx.pak"
        trunc_idx.write_bytes(struct.pack("<8si", MAGIC, 2) + b"\xff" * ENTRY_SIZE)
        with BinaryReader.open_file(trunc_idx) as reader:
            assert not fmt.probe(reader)

        # Empty name (first byte after XOR 0xFF is 0x00)
        empty_name = tmp_path / "empty_name.pak"
        empty_name.write_bytes(
            _build_filepack([("a.bin", b"1234")], name_overrides={"a.bin": b"\xff" * NAME_SIZE})
        )
        with BinaryReader.open_file(empty_name) as reader:
            assert not fmt.probe(reader)

        # Offset before index_end
        off_low = tmp_path / "off_low.pak"
        off_low.write_bytes(
            _build_filepack([("a.bin", b"1234")], placement_overrides={"a.bin": (4, 0x0C)})
        )
        with BinaryReader.open_file(off_low) as reader:
            assert not fmt.probe(reader)

        # Size/offset past EOF
        off_eof = tmp_path / "off_eof.pak"
        off_eof.write_bytes(
            _build_filepack(
                [("a.bin", b"1234")],
                placement_overrides={"a.bin": (999, HEADER_SIZE + ENTRY_SIZE)},
            )
        )
        with BinaryReader.open_file(off_eof) as reader:
            assert not fmt.probe(reader)

    def test_corrupt_bounds_and_names_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("PAK/FilePack")
        assert fmt is not None

        # Short header
        short_hdr = tmp_path / "short.pak"
        short_hdr.write_bytes(b"FilePa")
        with BinaryReader.open_file(short_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short_hdr)

        # Wrong magic
        bad_magic = tmp_path / "bad_magic.pak"
        bad_magic.write_bytes(_build_filepack([("a.bin", b"1234")], magic=b"NOPE1234"))
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Invalid count
        bad_count = tmp_path / "bad_count.pak"
        bad_count.write_bytes(_build_filepack([("a.bin", b"1234")], count_override=0))
        with BinaryReader.open_file(bad_count) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_count)

        # Empty name
        empty_name = tmp_path / "empty_name.pak"
        empty_name.write_bytes(
            _build_filepack([("a.bin", b"1234")], name_overrides={"a.bin": b"\xff" * NAME_SIZE})
        )
        with BinaryReader.open_file(empty_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name)

        # Placement out of bounds
        oob = tmp_path / "oob.pak"
        oob.write_bytes(
            _build_filepack(
                [("escape.bin", b"tiny")],
                placement_overrides={"escape.bin": (9999, HEADER_SIZE + ENTRY_SIZE)},
            )
        )
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

    def test_roundtrip_create_open_read(self, tmp_path: Path) -> None:
        fmt = get_native_format("PAK/FilePack")
        assert fmt is not None

        src_dir = tmp_path / "src"
        src_dir.mkdir()
        sub_dir = src_dir / "nested"
        sub_dir.mkdir()

        entries_spec = [
            ("voice.ogg", b"OggS\x00\x02sample-voice"),
            ("nested/背景.pga", b"PGA\x00shiftjis-image"),
            ("empty.dat", b""),
        ]
        files: list[str] = []
        for rel_name, data in entries_spec:
            (src_dir / rel_name).write_bytes(data)
            files.append(rel_name)

        out_pak = tmp_path / "created.pak"
        with out_pak.open("wb") as fp:
            fmt.create(fp, files, base_dir=src_dir)

        with garex.open_archive(out_pak, backend="native") as arc:
            assert arc.format == "PAK/FilePack"
            entries = arc.entries()
            assert len(entries) == len(entries_spec)
            for (rel_name, expected), entry in zip(entries_spec, entries, strict=True):
                assert entry.name == Path(rel_name).name
                assert entry.size == len(expected)
                assert arc.read(entry.name) == expected

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = get_native_format("PAK/FilePack")
        assert fmt is not None

        out_pak = tmp_path / "invalid.pak"
        with out_pak.open("wb") as fp:
            with pytest.raises(ValueError, match="count"):
                fmt.create(fp, [], base_dir=tmp_path)

        long_name = "a" * (NAME_SIZE + 1) + ".bin"
        (tmp_path / long_name).write_bytes(b"data")
        with out_pak.open("wb") as fp:
            with pytest.raises(ValueError, match="name"):
                fmt.create(fp, [long_name], base_dir=tmp_path)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        p0 = b"bridge parity payload A" * 3
        p1 = b"bridge parity payload B" * 5
        arc_path = tmp_path / "parity.pak"
        arc_path.write_bytes(_build_filepack([("alpha.ogg", p0), ("beta.wav", p1)]))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = [native_arc.read(e.name) for e in native_entries]

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "PAK/FilePack"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for be, ne, expected in zip(bridge_entries, native_entries, native_data, strict=True):
                assert be.name == ne.name
                assert be.size == len(expected)
                assert bridge_arc.read(be.name) == expected
