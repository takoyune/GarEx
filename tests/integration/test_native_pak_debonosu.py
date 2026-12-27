"""Tests for Native PAK/Debonosu archive format decoder and creator."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE, BinaryReader
from garex.errors import CorruptArchiveError, UnsupportedFormatError

MAGIC = b"PAK\x00"
INDEX_HEADER_SIZE = 0x14
DIR_FLAG = 0x10


def _raw_deflate_compress(data: bytes) -> bytes:
    """Compress bytes using raw deflate (-15)."""
    compressor = zlib.compressobj(level=6, method=zlib.DEFLATED, wbits=-zlib.MAX_WBITS)
    return compressor.compress(data) + compressor.flush()


def _serialize_index_entry(
    name: str,
    *,
    offset: int = 0,
    unpacked: int = 0,
    packed: int = 0,
    flags: int = 0,
) -> bytes:
    name_bytes = name.encode("cp932") + b"\x00"
    return struct.pack("<qqqIQQQ", offset, unpacked, packed, flags, 0, 0, 0) + name_bytes


def _build_debonosu_pak(
    root_items: list[tuple[str, bytes | list]],
    *,
    magic: bytes = MAGIC,
    index_offset: int = 12,
    header_u16_at_10: int = 0,
    info_size: int = INDEX_HEADER_SIZE,
    root_count_override: int | None = None,
    unpacked_size_override: int | None = None,
    packed_size_override: int | None = None,
    raw_index_override: bytes | None = None,
    packed_index_override: bytes | None = None,
) -> bytes:
    """Build a synthetic PAK/Debonosu archive in memory."""
    index_buf = bytearray()
    payload_buf = bytearray()

    def _emit(items: list[tuple[str, bytes | list]]) -> None:
        for name, value in items:
            if isinstance(value, list):
                index_buf.extend(
                    _serialize_index_entry(name, offset=0, unpacked=len(value), packed=0, flags=DIR_FLAG)
                )
                _emit(value)
            else:
                comp = _raw_deflate_compress(value)
                off = len(payload_buf)
                index_buf.extend(
                    _serialize_index_entry(name, offset=off, unpacked=len(value), packed=len(comp), flags=0)
                )
                payload_buf.extend(comp)

    _emit(root_items)

    raw_index = raw_index_override if raw_index_override is not None else bytes(index_buf)
    packed_index = (
        packed_index_override if packed_index_override is not None else _raw_deflate_compress(raw_index)
    )
    root_count = root_count_override if root_count_override is not None else len(root_items)
    unpacked_size = unpacked_size_override if unpacked_size_override is not None else len(raw_index)
    packed_size = packed_size_override if packed_size_override is not None else len(packed_index)

    header = bytearray(index_offset)
    header[0:4] = magic
    struct.pack_into("<H", header, 4, index_offset)
    struct.pack_into("<H", header, 10, header_u16_at_10)

    info = bytearray(max(info_size, INDEX_HEADER_SIZE))
    struct.pack_into("<IIiII", info, 0, info_size, 0, root_count, unpacked_size, packed_size)
    info = info[:info_size]

    return bytes(header) + bytes(info) + packed_index + bytes(payload_buf)


def test_pak_debonosu_registered_and_aliases() -> None:
    """Verify PAK/Debonosu is registered with canonical tag and expected aliases."""
    fmt = get_native_format("PAK/Debonosu")
    assert fmt is not None
    assert fmt.tag == "PAK/Debonosu"
    assert fmt.can_write is True
    assert "pak" in fmt.extensions
    assert get_native_format("DEBONOSU/PAK") is fmt
    assert get_native_format("DEBONOSU") is fmt


def test_pak_debonosu_open_list_read_hierarchical(tmp_path: Path) -> None:
    """Verify reading nested directory entries, CP932 names, and empty files."""
    readme = b"Debonosu Works archive README!\n" * 4
    script = b"SCRIPT_BODY_" * 20
    jp_data = b"JP_ASSET_BYTES" * 5
    empty = b""

    arc_bytes = _build_debonosu_pak(
        [
            ("readme.txt", readme),
            (
                "data",
                [
                    ("script.bin", script),
                    ("empty.dat", empty),
                    ("画像", [("背景.bin", jp_data)]),
                ],
            ),
        ]
    )
    arc_path = tmp_path / "sample.pak"
    arc_path.write_bytes(arc_bytes)

    with garex.open_archive(arc_path, backend="native") as arc:
        assert arc.format == "PAK/Debonosu"
        assert len(arc) == 4
        entries = arc.entries()
        by_name = {e.name: e for e in entries}

        assert set(by_name.keys()) == {
            "readme.txt",
            "data/script.bin",
            "data/empty.dat",
            "data/画像/背景.bin",
        }
        assert by_name["readme.txt"].size == len(readme)
        assert by_name["readme.txt"].is_packed is True
        assert by_name["data/empty.dat"].size == 0

        assert arc.read("readme.txt") == readme
        assert arc.read("data/script.bin") == script
        assert arc.read("data/empty.dat") == empty
        assert arc.read("data/画像/背景.bin") == jp_data


def test_pak_debonosu_create_roundtrip(tmp_path: Path) -> None:
    """Verify write-enabled roundtrip via NativeFormat.create()."""
    src_dir = tmp_path / "src"
    (src_dir / "nested" / "deep").mkdir(parents=True)
    files = {
        "root.txt": b"Root level content " * 10,
        "nested/audio.wav": b"RIFFfakewavdata" * 8,
        "nested/deep/背景.bin": b"Shift-JIS nested payload",
        "empty.bin": b"",
    }
    rel_paths: list[str] = []
    for rel, content in files.items():
        p = src_dir / rel
        p.write_bytes(content)
        rel_paths.append(rel)

    out_path = tmp_path / "created.pak"
    fmt = get_native_format("PAK/Debonosu")
    assert fmt is not None
    with open(out_path, "wb") as f:
        fmt.create(f, rel_paths, base_dir=src_dir)

    with garex.open_archive(out_path, backend="native") as arc:
        assert arc.format == "PAK/Debonosu"
        assert len(arc) == len(files)
        for rel, content in files.items():
            assert arc.read(rel) == content


def test_pak_debonosu_probe_rejects_invalid(tmp_path: Path) -> None:
    """Verify tight probe rejects bad magic, nonzero offset 10, bad info_size, and truncation."""
    native = NativeBackend()

    cases = {
        "bad_magic.pak": _build_debonosu_pak([("a.bin", b"1234")], magic=b"NOPE"),
        "nonzero_u16_10.pak": _build_debonosu_pak([("a.bin", b"1234")], header_u16_at_10=1),
        "short_hdr.pak": b"PAK\x00\x0c\x00",
        "bad_index_off_low.pak": b"PAK\x00\x08\x00\x00\x00\x00\x00\x00\x00" + b"\x00" * 32,
        "bad_info_size.pak": _build_debonosu_pak([("a.bin", b"1234")], info_size=12),
        "neg_root_count.pak": _build_debonosu_pak([("a.bin", b"1234")], root_count_override=-1),
        "zero_root_count.pak": _build_debonosu_pak([("a.bin", b"1234")], root_count_override=0),
        "trunc_packed_idx.pak": _build_debonosu_pak([("a.bin", b"1234")], packed_size_override=99999),
        "huge_unpacked_idx.pak": _build_debonosu_pak(
            [("a.bin", b"1234")], unpacked_size_override=DEFAULT_MAX_DECOMPRESS_SIZE + 1
        ),
    }
    for filename, blob in cases.items():
        p = tmp_path / filename
        p.write_bytes(blob)
        assert native.probe(p) is None, f"Expected probe to reject {filename}"

    bad_magic_path = tmp_path / "bad_magic.pak"
    with pytest.raises(UnsupportedFormatError):
        garex.open_archive(bad_magic_path, backend="native")


def test_pak_debonosu_corrupt_index_and_bounds_raise(tmp_path: Path) -> None:
    """Verify CorruptArchiveError is raised for corrupt index stream and out-of-bounds entry."""
    fmt = get_native_format("PAK/Debonosu")
    assert fmt is not None

    bad_deflate = tmp_path / "bad_deflate.pak"
    bad_deflate.write_bytes(
        _build_debonosu_pak([("a.bin", b"1234")], packed_index_override=b"\xff\xff\xff\xff")
    )
    with BinaryReader.open_file(bad_deflate) as reader:
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(reader, bad_deflate)

    # Entry offset escapes EOF
    bad_entry_raw = _serialize_index_entry("escape.bin", offset=9999, unpacked=10, packed=10, flags=0)
    bad_entry_pak = tmp_path / "bad_entry.pak"
    bad_entry_pak.write_bytes(
        _build_debonosu_pak([], root_count_override=1, raw_index_override=bad_entry_raw)
    )
    with BinaryReader.open_file(bad_entry_pak) as reader:
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(reader, bad_entry_pak)

    # Negative offset
    neg_entry_raw = _serialize_index_entry("neg.bin", offset=-5, unpacked=10, packed=10, flags=0)
    neg_entry_pak = tmp_path / "neg_entry.pak"
    neg_entry_pak.write_bytes(
        _build_debonosu_pak([], root_count_override=1, raw_index_override=neg_entry_raw)
    )
    with BinaryReader.open_file(neg_entry_pak) as reader:
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(reader, neg_entry_pak)

    # Exceeds decompression cap
    bomb_raw = _serialize_index_entry("bomb.bin", offset=0, unpacked=DEFAULT_MAX_DECOMPRESS_SIZE + 1, packed=2, flags=0)
    bomb_pak = tmp_path / "bomb.pak"
    bomb_pak.write_bytes(_build_debonosu_pak([], root_count_override=1, raw_index_override=bomb_raw))
    with BinaryReader.open_file(bomb_pak) as reader:
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(reader, bomb_pak)


def test_pak_debonosu_create_validation_errors(tmp_path: Path) -> None:
    """Verify create() validates empty file list and invalid entry names."""
    fmt = get_native_format("PAK/Debonosu")
    assert fmt is not None
    out = tmp_path / "out.pak"
    with open(out, "wb") as f:
        with pytest.raises(ValueError):
            fmt.create(f, [])
    with open(out, "wb") as f:
        with pytest.raises(ValueError):
            fmt.create(f, ["bad\x00name.txt"], base_dir=tmp_path)


def test_pak_debonosu_read_entry_size_mismatch_raises(tmp_path: Path) -> None:
    """Verify read_entry raises CorruptArchiveError on truncated/corrupt entry payload."""
    good_bytes = _build_debonosu_pak([("a.txt", b"hello world " * 5)])
    # Corrupt the very last byte of the compressed stream
    tampered = good_bytes[:-1] + bytes([good_bytes[-1] ^ 0xFF])
    p = tmp_path / "tampered.pak"
    p.write_bytes(tampered)

    with garex.open_archive(p, backend="native") as arc:
        with pytest.raises(CorruptArchiveError):
            arc.read("a.txt")


@pytest.mark.bridge
def test_pak_debonosu_bridge_differential(tmp_path: Path) -> None:
    """Optional differential parity check against GARbro BridgeBackend."""
    import sys

    root_dir = Path(__file__).resolve().parents[2]
    if str(root_dir) not in sys.path:
        sys.path.insert(0, str(root_dir))
    from garex.backends.bridge import BridgeBackend
    from tools.difftest import difftest_archive

    arc_path = tmp_path / "diff.pak"
    arc_path.write_bytes(
        _build_debonosu_pak(
            [
                ("root.txt", b"Debonosu differential test!\n" * 3),
                ("sub", [("inner.bin", b"Nested payload " * 10)]),
            ]
        )
    )

    bridge = BridgeBackend()
    b_info, _ = bridge.list_entries(arc_path)
    assert b_info.format == "PAK/Debonosu"
    assert difftest_archive(arc_path, format_tag="PAK/Debonosu") is True
