"""Integration and hardening tests for pure-Python Wild Bug WBP (.wbp) decoder and creator."""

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

WBP_MAGIC_PREFIX = b"ARCFORM"
WBP_MAGIC_SUFFIX = b" WBUG "
HEADER_SIZE = 0x20
V3_ENTRY_HEADER_SIZE = 0x14
V4_DIR_TABLE_OFFSET = 0x24
V4_RES_TABLE_OFFSET = 0x424
V4_INDEX_START = 0x824


def _build_wbp_v3(
    entries: list[tuple[str, bytes]],
    *,
    version: int = 3,
    count_override: int | None = None,
    index_offset_override: int | None = None,
    index_size_override: int | None = None,
    data_offset_override: int | None = None,
    encoding: str = "cp932",
) -> bytes:
    """Build a synthetic Wild Bug WBP v2/v3 archive."""
    count = len(entries) if count_override is None else count_override
    index_offset = HEADER_SIZE

    encoded_names = [name.encode(encoding) for name, _ in entries]
    index_size = sum(V3_ENTRY_HEADER_SIZE + len(raw) for raw in encoded_names)
    data_offset = index_offset + index_size

    index = bytearray()
    payload = bytearray()
    cursor = data_offset
    for raw_name, (_, data) in zip(encoded_names, entries, strict=True):
        if len(raw_name) > 255:
            raise ValueError("Test entry name exceeds 255 bytes")
        index += struct.pack("<IIBB10s", cursor, len(data), 0, len(raw_name), b"\x00" * 10)
        index += raw_name
        payload += data
        cursor += len(data)

    hdr_index_offset = index_offset if index_offset_override is None else index_offset_override
    hdr_index_size = index_size if index_size_override is None else index_size_override
    hdr_data_offset = data_offset if data_offset_override is None else data_offset_override

    header = struct.pack(
        "<7sB6s2siIII",
        WBP_MAGIC_PREFIX,
        ord("0") + version,
        WBP_MAGIC_SUFFIX,
        b"\x00\x00",
        count,
        hdr_index_offset,
        hdr_index_size,
        hdr_data_offset,
    )
    return header + bytes(index) + bytes(payload)


def _checksum_u8(data: bytes) -> int:
    return sum(data) & 0xFF


def _build_wbp_v4(
    entries: list[tuple[str, str, bytes]],
    *,
    encoding: str = "cp932",
    corrupt_dir_checksum: bool = False,
    corrupt_res_checksum: bool = False,
    missing_dir_id: bool = False,
    dir_id_override: int | None = None,
) -> bytes:
    """Build a synthetic Wild Bug WBP v4 archive with hash-bucketed directory/resource tables.

    Each item in *entries* is ``(dir_name, file_name, payload)``.
    """
    unique_dirs: dict[str, int] = {}
    for dir_name, _, _ in entries:
        if dir_name not in unique_dirs:
            unique_dirs[dir_name] = len(unique_dirs) + 1

    dir_buckets: dict[int, list[tuple[int, bytes]]] = {}
    for dir_name, dir_id in unique_dirs.items():
        raw_dir = dir_name.encode(encoding)
        h = _checksum_u8(raw_dir)
        dir_buckets.setdefault(h, []).append((dir_id, raw_dir))

    res_buckets: dict[int, list[tuple[int, bytes, bytes]]] = {}
    for dir_name, file_name, data in entries:
        raw_file = file_name.encode(encoding)
        h = _checksum_u8(raw_file)
        dir_id = unique_dirs[dir_name]
        if missing_dir_id:
            dir_id = 9999
        elif dir_id_override is not None:
            dir_id = dir_id_override
        res_buckets.setdefault(h, []).append((dir_id, raw_file, data))

    dir_ptrs = [0] * 0x100
    res_ptrs = [0] * 0x100
    dir_blob = bytearray()
    base = V4_INDEX_START

    for h in sorted(dir_buckets):
        dir_ptrs[h] = base + len(dir_blob)
        for dir_id, raw_dir in dir_buckets[h]:
            stored_hash = (h ^ 0xFF) if corrupt_dir_checksum else h
            dir_blob += struct.pack("<BBH", stored_hash, len(raw_dir), dir_id)
            dir_blob += raw_dir
            dir_blob += b"\x00"
        # Bucket terminator byte guaranteed != h
        dir_blob += bytes([(h + 1) & 0xFF])

    # Align resource records to 4 bytes
    while len(dir_blob) % 4 != 0:
        dir_blob += b"\x00"

    res_start_offset = base + len(dir_blob)
    res_sizes: list[tuple[int, int, bytes, bytes]] = []
    res_blob_size = 0
    for h in sorted(res_buckets):
        res_ptrs[h] = res_start_offset + res_blob_size
        for dir_id, raw_file, data in res_buckets[h]:
            record_size = (0x18 + len(raw_file)) & ~3
            res_sizes.append((h, dir_id, raw_file, data))
            res_blob_size += record_size
        # Bucket terminator byte (4-byte aligned) guaranteed != h
        res_blob_size += 4

    index_offset = V4_INDEX_START
    index_size = len(dir_blob) + res_blob_size
    data_offset = index_offset + index_size

    res_blob = bytearray()
    payload = bytearray()
    cursor = data_offset
    for h in sorted(res_buckets):
        for dir_id, raw_file, data in res_buckets[h]:
            stored_hash = (h ^ 0xFF) if corrupt_res_checksum else h
            record_size = (0x18 + len(raw_file)) & ~3
            rec = bytearray(struct.pack("<BBHII8s", stored_hash, len(raw_file), dir_id, cursor, len(data), b"\x00" * 8))
            rec += raw_file
            rec += b"\x00" * (record_size - len(rec))
            res_blob += rec
            payload += data
            cursor += len(data)
        res_blob += bytes([(h + 1) & 0xFF, 0, 0, 0])

    header = struct.pack(
        "<7sB6s2siIIII",
        WBP_MAGIC_PREFIX,
        ord("4"),
        WBP_MAGIC_SUFFIX,
        b"\x00\x00",
        len(entries),
        index_offset,
        index_size,
        data_offset,
        0,
    )
    dir_table = struct.pack("<256I", *dir_ptrs)
    res_table = struct.pack("<256I", *res_ptrs)
    assert len(header) + len(dir_table) + len(res_table) == V4_INDEX_START
    return header + dir_table + res_table + bytes(dir_blob) + bytes(res_blob) + bytes(payload)


class TestNativeWbp:
    """Test suite for Wild Bug WBP native format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("WBP")
        assert fmt is not None
        assert fmt.tag == "WBP"
        assert fmt.extensions == ("wbp",)
        assert fmt.kind == "archive"
        assert fmt.can_write is True
        assert get_native_format("WILDBUG/WBP") is fmt
        assert get_native_format("ARCF") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("WBP")
        assert fmt is not None
        backend = NativeBackend()

        # Random bytes
        rand_file = tmp_path / "random.wbp"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(rand_file) is None

        # Truncated header
        tiny_file = tmp_path / "tiny.wbp"
        tiny_file.write_bytes(b"ARCFORM3 WBUG ")
        with BinaryReader.open_file(tiny_file) as reader:
            assert not fmt.probe(reader)

        # Invalid version (1 and 5)
        for bad_ver in (1, 5):
            bad_v = tmp_path / f"bad_v{bad_ver}.wbp"
            bad_v.write_bytes(_build_wbp_v3([("a.bin", b"1234")], version=bad_ver))
            with BinaryReader.open_file(bad_v) as reader:
                assert not fmt.probe(reader)

        # Wrong suffix
        bad_suffix = tmp_path / "bad_suffix.wbp"
        raw = bytearray(_build_wbp_v3([("a.bin", b"1234")]))
        raw[8:14] = b" NOPE "
        bad_suffix.write_bytes(bytes(raw))
        with BinaryReader.open_file(bad_suffix) as reader:
            assert not fmt.probe(reader)

        # Zero / negative / huge count
        for bad_cnt in (0, -1, 0x40000):
            bad_c = tmp_path / f"bad_cnt_{bad_cnt}.wbp"
            bad_c.write_bytes(_build_wbp_v3([("a.bin", b"1234")], count_override=bad_cnt))
            with BinaryReader.open_file(bad_c) as reader:
                assert not fmt.probe(reader)

        # data_offset < index_offset
        bad_doff = tmp_path / "bad_doff.wbp"
        bad_doff.write_bytes(_build_wbp_v3([("a.bin", b"1234")], data_offset_override=0x10))
        with BinaryReader.open_file(bad_doff) as reader:
            assert not fmt.probe(reader)

        # data_offset > file_size
        oob_doff = tmp_path / "oob_doff.wbp"
        oob_doff.write_bytes(_build_wbp_v3([("a.bin", b"1234")], data_offset_override=0x9999))
        with BinaryReader.open_file(oob_doff) as reader:
            assert not fmt.probe(reader)

        # index_size exceeds file
        oob_idx = tmp_path / "oob_idx.wbp"
        oob_idx.write_bytes(_build_wbp_v3([("a.bin", b"1234")], index_size_override=0x9999))
        with BinaryReader.open_file(oob_idx) as reader:
            assert not fmt.probe(reader)

        # V4 corrupt checksums fail probe
        bad_v4_dir = tmp_path / "bad_v4_dir.wbp"
        bad_v4_dir.write_bytes(_build_wbp_v4([("\\bg\\", "title.png", b"png")], corrupt_dir_checksum=True))
        with BinaryReader.open_file(bad_v4_dir) as reader:
            assert not fmt.probe(reader)

        bad_v4_res = tmp_path / "bad_v4_res.wbp"
        bad_v4_res.write_bytes(_build_wbp_v4([("\\bg\\", "title.png", b"png")], corrupt_res_checksum=True))
        with BinaryReader.open_file(bad_v4_res) as reader:
            assert not fmt.probe(reader)

    @pytest.mark.parametrize("version", [2, 3])
    def test_synthetic_v2_v3_open_list_read(self, tmp_path: Path, version: int) -> None:
        p0 = b"\x89PNG\r\n\x1a\n" + b"image"
        p1 = b"OggS\x00\x02" + b"audio" * 4
        p2 = b"script text"
        arc_path = tmp_path / f"sample_v{version}.wbp"
        arc_path.write_bytes(
            _build_wbp_v3(
                [("bg\\title.png", p0), ("se\\click.ogg", p1), ("data/main.txt", p2)],
                version=version,
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "WBP"
            entries = arc.entries()
            assert len(entries) == 3

            assert [e.name for e in entries] == ["bg/title.png", "se/click.ogg", "data/main.txt"]
            assert entries[0].type == "image"
            assert entries[1].type == "audio"
            assert entries[2].type == "script"

            assert arc.read("bg/title.png") == p0
            assert arc.read("se/click.ogg") == p1
            assert arc.read("data/main.txt") == p2

    def test_synthetic_v4_open_list_read(self, tmp_path: Path) -> None:
        # Include two entries in different directories and two sharing the same directory
        p0 = b"PNG-BG-1"
        p1 = b"PNG-BG-2" * 3
        p2 = b"OGG-BGM" * 5
        p3 = b"voice-jp"
        arc_path = tmp_path / "sample_v4.wbp"
        arc_path.write_bytes(
            _build_wbp_v4(
                [
                    ("\\bg\\", "a.png", p0),
                    ("\\bg\\", "ab.png", p1),
                    ("\\sound\\", "bgm.ogg", p2),
                    ("\\音声\\", "セリフ.wav", p3),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "WBP"
            entries = arc.entries()
            assert len(entries) == 4
            by_name = {e.name: e for e in entries}
            assert set(by_name) == {"bg/a.png", "bg/ab.png", "sound/bgm.ogg", "音声/セリフ.wav"}
            assert arc.read("bg/a.png") == p0
            assert arc.read("bg/ab.png") == p1
            assert arc.read("sound/bgm.ogg") == p2
            assert arc.read("音声/セリフ.wav") == p3

    def test_create_roundtrip(self, tmp_path: Path) -> None:
        fmt = get_native_format("WBP")
        assert fmt is not None

        src_dir = tmp_path / "src"
        (src_dir / "bg").mkdir(parents=True)
        (src_dir / "se").mkdir(parents=True)
        files = {
            "bg/scene01.png": b"\x89PNG-data-1",
            "se/beep.ogg": b"OggS-data-2" * 4,
            "empty.bin": b"",
            "画像.dat": b"cp932-payload",
        }
        for rel, data in files.items():
            (src_dir / rel).write_bytes(data)

        out_path = tmp_path / "rebuilt.wbp"
        with out_path.open("wb") as fh:
            fmt.create(fh, list(files.keys()), base_dir=src_dir)

        with garex.open_archive(out_path, backend="native") as arc:
            assert arc.format == "WBP"
            entries = arc.entries()
            assert [e.name for e in entries] == list(files.keys())
            for rel, expected in files.items():
                assert arc.read(rel) == expected

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = get_native_format("WBP")
        assert fmt is not None

        out_path = tmp_path / "invalid.wbp"
        with out_path.open("wb") as fh:
            with pytest.raises(ValueError, match="entry count"):
                fmt.create(fh, [], base_dir=tmp_path)

        long_name = "x" * 256 + ".bin"
        with out_path.open("wb") as fh:
            with pytest.raises(ValueError, match="255 CP932 bytes"):
                fmt.create(fh, [long_name], base_dir=tmp_path)

    def test_corrupt_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("WBP")
        assert fmt is not None

        # Truncated header
        short_hdr = tmp_path / "short.wbp"
        short_hdr.write_bytes(b"ARCFORM3 WBUG ")
        with BinaryReader.open_file(short_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short_hdr)

        # V3 empty name
        empty_name = tmp_path / "empty_name.wbp"
        empty_name.write_bytes(_build_wbp_v3([("", b"1234")]))
        with BinaryReader.open_file(empty_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name)

        # V3 entry offset out of bounds
        bad_v3 = bytearray(_build_wbp_v3([("a.bin", b"1234")]))
        struct.pack_into("<II", bad_v3, HEADER_SIZE, 0x9999, 4)
        oob_entry = tmp_path / "oob_entry.wbp"
        oob_entry.write_bytes(bytes(bad_v3))
        with BinaryReader.open_file(oob_entry) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_entry)

        # V3 entry name truncated past EOF
        trunc_name = bytearray(_build_wbp_v3([("abcdef.bin", b"1234")]))
        trunc_name = trunc_name[: HEADER_SIZE + V3_ENTRY_HEADER_SIZE + 2]
        trunc_file = tmp_path / "trunc_name.wbp"
        trunc_file.write_bytes(bytes(trunc_name))
        with BinaryReader.open_file(trunc_file) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_file)

        # V4 missing dir_id
        missing_dir = tmp_path / "v4_missing_dir.wbp"
        missing_dir.write_bytes(_build_wbp_v4([("\\bg\\", "a.png", b"data")], missing_dir_id=True))
        with BinaryReader.open_file(missing_dir) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, missing_dir)

        # V4 corrupt dir checksum
        bad_dir_cs = tmp_path / "v4_bad_dir_cs.wbp"
        bad_dir_cs.write_bytes(_build_wbp_v4([("\\bg\\", "a.png", b"data")], corrupt_dir_checksum=True))
        with BinaryReader.open_file(bad_dir_cs) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_dir_cs)

        # V4 corrupt res checksum
        bad_res_cs = tmp_path / "v4_bad_res_cs.wbp"
        bad_res_cs.write_bytes(_build_wbp_v4([("\\bg\\", "a.png", b"data")], corrupt_res_checksum=True))
        with BinaryReader.open_file(bad_res_cs) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_res_cs)

        # V4 truncated header (< 0x824 bytes)
        trunc_v4 = tmp_path / "v4_trunc.wbp"
        raw_v4 = _build_wbp_v4([("\\bg\\", "a.png", b"data")])[:0x100]
        trunc_v4.write_bytes(raw_v4)
        with BinaryReader.open_file(trunc_v4) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_v4)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        p0 = b"bridge parity payload A"
        p1 = b"bridge parity payload B" * 4
        arc_path = tmp_path / "parity.wbp"
        arc_path.write_bytes(_build_wbp_v3([("bg\\title.png", p0), ("se\\click.ogg", p1)]))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "WBP"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name.replace("\\", "/") == ne.name
                assert be.size == ne.size
                assert be.offset == ne.offset
                assert bridge_arc.read(be.name) == native_data[ne.name]
