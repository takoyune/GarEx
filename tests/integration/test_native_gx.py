"""Integration, round-trip, and hardening tests for pure-Python Scoop GX decoder."""

from __future__ import annotations

import os
import struct
import zlib
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE, BinaryReader
from garex.errors import CorruptArchiveError

GX_MAGIC = b"PARROT1.0"
HEADER_SIZE = 0x10
ENTRY_RECORD_SIZE = 0x12  # 18 bytes: <HIIII


def _build_gx(
    entries: list[tuple[str, bytes, int]],
    *,
    magic: bytes = GX_MAGIC,
    pad: bytes = b"\x00",
    encoding: str = "cp932",
    override_payloads: dict[int, bytes] | None = None,
    override_unpacked: dict[int, int] | None = None,
    override_offsets: dict[int, int] | None = None,
    override_sizes: dict[int, int] | None = None,
) -> bytes:
    """Build a synthetic Scoop GX archive.

    Each tuple is ``(name, raw_payload, compression)`` where ``compression > 1``
    compresses the payload with zlib.
    """
    count = len(entries)
    names_start = HEADER_SIZE + count * ENTRY_RECORD_SIZE

    name_table = bytearray()
    name_offsets: list[int] = []
    for name, _raw, _comp in entries:
        name_offsets.append(names_start + len(name_table))
        name_table.extend(name.encode(encoding) + b"\x00")

    index_size = names_start + len(name_table)

    payloads = bytearray()
    index = bytearray()
    cursor = index_size

    for i, (_name, raw_payload, comp) in enumerate(entries):
        if override_payloads is not None and i in override_payloads:
            stored = override_payloads[i]
        elif comp > 1:
            stored = zlib.compress(raw_payload)
        else:
            stored = raw_payload

        offset = override_offsets[i] if (override_offsets and i in override_offsets) else cursor
        size = override_sizes[i] if (override_sizes and i in override_sizes) else len(stored)
        unpacked = (
            override_unpacked[i]
            if (override_unpacked and i in override_unpacked)
            else len(raw_payload)
        )

        index.extend(struct.pack("<HIIII", comp, name_offsets[i], offset, size, unpacked))
        payloads.extend(stored)
        cursor += len(stored)

    header = magic + pad + struct.pack("<hI", count, index_size)
    return bytes(header + index + name_table + payloads)


class TestNativeGx:
    """Test suite for Scoop GX native archive format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("GX")
        assert fmt is not None
        assert fmt.tag == "GX"
        assert fmt.extensions == ("gx", "fx", "vx")
        assert fmt.can_write is True
        assert get_native_format("SCOOP/GX") is fmt

    def test_probe_invalid_and_valid(self, tmp_path: Path) -> None:
        fmt = get_native_format("GX")
        assert fmt is not None
        backend = NativeBackend()

        # Random bytes
        rand_file = tmp_path / "random.gx"
        rand_file.write_bytes(os.urandom(512))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(rand_file) is None

        # Wrong magic
        bad_magic = tmp_path / "bad_magic.gx"
        bad_magic.write_bytes(_build_gx([("a.txt", b"hi", 0)], magic=b"PARROT2.0"))
        with BinaryReader.open_file(bad_magic) as reader:
            assert not fmt.probe(reader)

        # Truncated header
        tiny = tmp_path / "tiny.gx"
        tiny.write_bytes(b"PARROT1.0\x00\x01\x00")
        with BinaryReader.open_file(tiny) as reader:
            assert not fmt.probe(reader)

        # Zero count
        zero_cnt = tmp_path / "zero.gx"
        zero_cnt.write_bytes(GX_MAGIC + b"\x00" + struct.pack("<hI", 0, HEADER_SIZE) + b"\x00" * 32)
        with BinaryReader.open_file(zero_cnt) as reader:
            assert not fmt.probe(reader)

        # Negative count
        neg_cnt = tmp_path / "neg.gx"
        neg_cnt.write_bytes(GX_MAGIC + b"\x00" + struct.pack("<hI", -5, HEADER_SIZE) + b"\x00" * 32)
        with BinaryReader.open_file(neg_cnt) as reader:
            assert not fmt.probe(reader)

        # index_size > file size
        bad_idx = tmp_path / "bad_idx.gx"
        bad_idx.write_bytes(GX_MAGIC + b"\x00" + struct.pack("<hI", 1, 9999) + b"\x00" * 32)
        with BinaryReader.open_file(bad_idx) as reader:
            assert not fmt.probe(reader)

        # index_size < HEADER_SIZE + count * ENTRY_RECORD_SIZE
        short_idx = tmp_path / "short_idx.gx"
        short_idx.write_bytes(
            GX_MAGIC + b"\x00" + struct.pack("<hI", 2, HEADER_SIZE + ENTRY_RECORD_SIZE) + b"\x00" * 64
        )
        with BinaryReader.open_file(short_idx) as reader:
            assert not fmt.probe(reader)

        # Valid archive passes probe
        valid = tmp_path / "valid.gx"
        valid.write_bytes(_build_gx([("test.txt", b"hello scoop gx", 0)]))
        with BinaryReader.open_file(valid) as reader:
            assert fmt.probe(reader)
        probe_info = backend.probe(valid)
        assert probe_info is not None
        assert probe_info["format"] == "GX"

    def test_open_list_read_raw_and_zlib(self, tmp_path: Path) -> None:
        raw0 = b"uncompressed mode 0 payload"
        raw1 = b"uncompressed mode 1 payload"
        packed = (b"Scoop PARROT1.0 zlib compressed text!\n" * 20)
        empty = b""

        arc_path = tmp_path / "mixed.gx"
        arc_path.write_bytes(
            _build_gx(
                [
                    ("mode0.txt", raw0, 0),
                    ("mode1.txt", raw1, 1),
                    ("packed.txt", packed, 2),
                    ("empty.bin", empty, 0),
                    ("empty_z.bin", empty, 2),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "GX"
            entries = arc.entries()
            assert [e.name for e in entries] == [
                "mode0.txt",
                "mode1.txt",
                "packed.txt",
                "empty.bin",
                "empty_z.bin",
            ]
            assert entries[0].size == len(raw0)
            assert entries[0].is_packed is False
            assert entries[1].size == len(raw1)
            assert entries[1].is_packed is False
            assert entries[2].size == len(packed)
            assert entries[2].packed_size == len(zlib.compress(packed))
            assert entries[2].is_packed is True
            assert entries[3].size == 0
            assert entries[4].size == 0

            assert arc.read("mode0.txt") == raw0
            assert arc.read("mode1.txt") == raw1
            assert arc.read("packed.txt") == packed
            assert arc.read("empty.bin") == empty
            assert arc.read("empty_z.bin") == empty

    def test_packed_entry_same_size_as_unpacked(self, tmp_path: Path) -> None:
        # Build a deterministic payload whose zlib-compressed size equals len(payload)
        sample = None
        for n in range(1, 64):
            candidate = b"A" * n
            if len(zlib.compress(candidate)) == len(candidate):
                sample = candidate
                break
        assert sample is not None

        arc_path = tmp_path / "same_size.gx"
        arc_path.write_bytes(_build_gx([("equal.bin", sample, 2)]))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.read("equal.bin") == sample

    def test_cp932_entry_names(self, tmp_path: Path) -> None:
        payload = b"japanese name gx payload" * 4
        arc_path = tmp_path / "jp.fx"
        arc_path.write_bytes(_build_gx([("背景_01.bmp", payload, 2)]))

        with garex.open_archive(arc_path, backend="native") as arc:
            entries = arc.entries()
            assert [e.name for e in entries] == ["背景_01.bmp"]
            assert arc.read("背景_01.bmp") == payload

    def test_create_roundtrip_and_extract(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        files_map = {
            "readme.txt": b"hello scoop gx archive\n" * 16,
            "random.bin": bytes((i * 73 + 19) & 0xFF for i in range(64)),
            "zero.dat": b"",
        }
        for rel, content in files_map.items():
            (src_dir / rel).write_bytes(content)

        out_arc = tmp_path / "created.gx"
        backend = NativeBackend()
        res = backend.create_archive(
            out_arc,
            list(files_map.keys()),
            base_dir=src_dir,
            format="GX",
        )
        assert res["format"] == "GX"
        assert res["entries_count"] == len(files_map)

        raw = out_arc.read_bytes()
        assert raw[:9] == GX_MAGIC
        count, index_size = struct.unpack_from("<hI", raw, 0x0A)
        assert count == len(files_map)
        assert HEADER_SIZE + count * ENTRY_RECORD_SIZE < index_size <= len(raw)

        # Compressible entry should have compression=2; empty entry should have compression=0
        readme_comp = struct.unpack_from("<H", raw, HEADER_SIZE)[0]
        zero_comp = struct.unpack_from("<H", raw, HEADER_SIZE + 2 * ENTRY_RECORD_SIZE)[0]
        assert readme_comp == 2
        assert zero_comp == 0

        with garex.open_archive(out_arc, backend="native") as arc:
            assert arc.format == "GX"
            for rel, content in files_map.items():
                assert arc.read(rel) == content

        ext_dir = tmp_path / "ext"
        backend.extract(out_arc, ext_dir)
        for rel, content in files_map.items():
            assert (ext_dir / rel).read_bytes() == content

    def test_corrupt_bounds_and_zlib_errors_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("GX")
        assert fmt is not None

        # Truncated header
        short = tmp_path / "short.gx"
        short.write_bytes(b"PARROT1.0")
        with BinaryReader.open_file(short) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short)

        # name_offset inside header/directory table
        bad_name_off = tmp_path / "bad_name_off.gx"
        data = bytearray(_build_gx([("a.bin", b"data", 0)]))
        struct.pack_into("<I", data, HEADER_SIZE + 2, 0x04)
        bad_name_off.write_bytes(bytes(data))
        with BinaryReader.open_file(bad_name_off) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_name_off)

        # name_offset >= index_size
        name_oob = tmp_path / "name_oob.gx"
        data = bytearray(_build_gx([("a.bin", b"data", 0)]))
        _cnt, idx_sz = struct.unpack_from("<hI", data, 0x0A)
        struct.pack_into("<I", data, HEADER_SIZE + 2, idx_sz)
        name_oob.write_bytes(bytes(data))
        with BinaryReader.open_file(name_oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, name_oob)

        # Blank entry name
        blank = tmp_path / "blank.gx"
        blank.write_bytes(_build_gx([("   ", b"data", 0)]))
        with BinaryReader.open_file(blank) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, blank)

        # Entry extends past EOF
        oob = tmp_path / "oob.gx"
        oob.write_bytes(_build_gx([("a.bin", b"data", 0)], override_sizes={0: 999}))
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # Entry overlaps index/name table
        ovl = tmp_path / "ovl.gx"
        ovl.write_bytes(_build_gx([("a.bin", b"data", 0)], override_offsets={0: HEADER_SIZE}))
        with BinaryReader.open_file(ovl) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, ovl)

        # Corrupt zlib payload
        bad_z = tmp_path / "bad_z.gx"
        bad_z.write_bytes(
            _build_gx(
                [("z.bin", b"hello world", 2)],
                override_payloads={0: b"\x78\x9c\xff\xff\xff\xff"},
            )
        )
        with BinaryReader.open_file(bad_z) as reader:
            _info, entries = fmt.list_entries(reader, bad_z)
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, entries[0])

        # Unpacked size mismatch
        mismatch = tmp_path / "mismatch.gx"
        mismatch.write_bytes(
            _build_gx([("m.bin", b"hello world", 2)], override_unpacked={0: 100})
        )
        with BinaryReader.open_file(mismatch) as reader:
            _info, entries = fmt.list_entries(reader, mismatch)
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, entries[0])

        # Unpacked size exceeds DEFAULT_MAX_DECOMPRESS_SIZE
        bomb = tmp_path / "bomb.gx"
        bomb.write_bytes(
            _build_gx(
                [("b.bin", b"x", 2)],
                override_unpacked={0: DEFAULT_MAX_DECOMPRESS_SIZE + 1},
            )
        )
        with BinaryReader.open_file(bomb) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bomb)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        entries_data = [
            ("alpha.txt", b"bridge parity payload alpha", 0),
            ("beta.txt", b"bridge parity compressed payload " * 10, 2),
        ]
        arc_path = tmp_path / "parity.gx"
        arc_path.write_bytes(_build_gx(entries_data))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "GX"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert bridge_arc.read(be.name) == native_data[ne.name]
