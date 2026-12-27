"""Integration and unit tests for pure-Python CRI/PS2 AFS (.afs) decoder & creator."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.afs import AfsFormat
from garex.errors import CorruptArchiveError

AFS_BLOCK_SIZE = 0x800
AFS_NAME_SIZE = 0x20
AFS_META_ENTRY_SIZE = 0x30


def _align(offset: int, block_size: int = AFS_BLOCK_SIZE) -> int:
    return (offset + block_size - 1) & ~(block_size - 1)


def _build_afs(
    entries: list[tuple[str, bytes]],
    *,
    encoding: str = "cp932",
    include_meta_ptr: bool = True,
) -> bytes:
    """Construct a synthetic AFS archive matching ArcAFS.cs."""
    count = len(entries)
    index_end = 8 + count * 8
    header_end = index_end + (8 if include_meta_ptr else 0)
    cursor = _align(header_end)

    buf = bytearray(cursor)
    index_records: list[tuple[int, int]] = []

    for _, data in entries:
        off = len(buf)
        buf.extend(data)
        index_records.append((off, len(data)))
        padded_end = _align(len(buf))
        if padded_end > len(buf):
            buf.extend(b"\x00" * (padded_end - len(buf)))

    meta_offset = _align(index_records[-1][0] + index_records[-1][1]) if entries else cursor
    if len(buf) < meta_offset:
        buf.extend(b"\x00" * (meta_offset - len(buf)))

    for (name, data), _ in zip(entries, index_records):
        raw_name = name.encode(encoding)[:AFS_NAME_SIZE]
        buf.extend(raw_name.ljust(AFS_NAME_SIZE, b"\x00"))
        buf.extend(struct.pack("<6HI", 0, 0, 0, 0, 0, 0, len(data)))

    meta_size = count * AFS_META_ENTRY_SIZE

    struct.pack_into("<4si", buf, 0, b"AFS\x00", count)
    pos = 8
    for off, size in index_records:
        struct.pack_into("<II", buf, pos, off, size)
        pos += 8
    if include_meta_ptr:
        struct.pack_into("<II", buf, index_end, meta_offset, meta_size)

    return bytes(buf)


class TestNativeAfs:
    """Test suite for CRI/PS2 AFS native archive format."""

    def test_alias_registered(self) -> None:
        fmt = get_native_format("AFS")
        alias_fmt = get_native_format("CRI/AFS")
        assert fmt is not None
        assert alias_fmt is fmt
        assert fmt.tag == "AFS"
        assert fmt.can_write is True

    def test_probe_invalid_and_truncated(self, tmp_path: Path) -> None:
        fmt = AfsFormat()

        # Wrong magic
        bad_magic = tmp_path / "bad_magic.afs"
        bad_magic.write_bytes(b"NOPE" + b"\x00" * 4096)
        with BinaryReader.open_file(bad_magic) as reader:
            assert fmt.probe(reader) is False

        # Truncated header
        short = tmp_path / "short.afs"
        short.write_bytes(b"AFS\x00")
        with BinaryReader.open_file(short) as reader:
            assert fmt.probe(reader) is False

        # Zero count
        zero = tmp_path / "zero.afs"
        zero.write_bytes(struct.pack("<4si", b"AFS\x00", 0) + b"\x00" * 2048)
        with BinaryReader.open_file(zero) as reader:
            assert fmt.probe(reader) is False

        # Magic matches, count matches, but bogus index out of bounds
        bogus_idx = tmp_path / "bogus_idx.afs"
        bogus_idx.write_bytes(struct.pack("<4siII", b"AFS\x00", 1, 0x999999, 100))
        with BinaryReader.open_file(bogus_idx) as reader:
            assert fmt.probe(reader) is False

        # Magic matches, valid payload, but empty filename at metadata table
        raw = bytearray(_build_afs([("file.bin", b"hello")]))
        meta_off = _align(0x800 + 5)
        raw[meta_off : meta_off + AFS_NAME_SIZE] = b"\x00" * AFS_NAME_SIZE
        empty_name = tmp_path / "empty_name.afs"
        empty_name.write_bytes(bytes(raw))
        with BinaryReader.open_file(empty_name) as reader:
            assert fmt.probe(reader) is False

    def test_create_and_read_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        bgm_data = b"RIFF" + bytes(range(128))
        txt_data = b"AFS test payload\r\n"
        large_data = bytes((i * 37) % 256 for i in range(4096 + 13))
        (src_dir / "track01.wav").write_bytes(bgm_data)
        (src_dir / "readme.txt").write_bytes(txt_data)
        (src_dir / "data.bin").write_bytes(large_data)

        arc_path = tmp_path / "disc.afs"
        with garex.create_archive(
            arc_path,
            ["track01.wav", "readme.txt", "data.bin"],
            base_dir=src_dir,
            format="AFS",
            backend="native",
        ) as created:
            assert created.format == "AFS"
            assert len(created) == 3

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "AFS"
            entries = arc.entries()
            assert [e.name for e in entries] == ["track01.wav", "readme.txt", "data.bin"]
            assert entries[0].type == "audio"
            assert entries[1].type == "script"
            assert entries[2].type == "unknown"
            assert arc.read("track01.wav") == bgm_data
            assert arc.read("readme.txt") == txt_data
            assert arc.read("data.bin") == large_data

    def test_roundtrip_with_empty_last_entry(self, tmp_path: Path) -> None:
        arc_path = tmp_path / "empty_last.afs"
        arc_path.write_bytes(_build_afs([("first.bin", b"abc"), ("empty.txt", b"")]))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert len(arc) == 2
            assert arc.read("first.bin") == b"abc"
            assert arc.read("empty.txt") == b""

    def test_corrupt_archives_raise_error(self, tmp_path: Path) -> None:
        fmt = AfsFormat()

        # Bad signature
        bad_sig = tmp_path / "bad_sig.afs"
        bad_sig.write_bytes(b"BAD!" + b"\x00" * 16)
        with BinaryReader.open_file(bad_sig) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_sig)

        # Count exceeds limit
        bad_count = tmp_path / "bad_count.afs"
        bad_count.write_bytes(struct.pack("<4si", b"AFS\x00", 0x100000))
        with BinaryReader.open_file(bad_count) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_count)

        # Entry extends beyond archive bounds
        oob_entry = tmp_path / "oob_entry.afs"
        oob_entry.write_bytes(struct.pack("<4siII", b"AFS\x00", 1, 0x800, 100))
        with BinaryReader.open_file(oob_entry) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_entry)

        # Truncated metadata table
        raw = _build_afs([("a.bin", b"1234")])
        trunc_meta = tmp_path / "trunc_meta.afs"
        trunc_meta.write_bytes(raw[:-16])
        with BinaryReader.open_file(trunc_meta) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_meta)

        # Empty filename in metadata table
        raw_empty = bytearray(_build_afs([("a.bin", b"1234")]))
        meta_off = _align(0x800 + 4)
        raw_empty[meta_off : meta_off + AFS_NAME_SIZE] = b"\x00" * AFS_NAME_SIZE
        empty_name = tmp_path / "empty_name.afs"
        empty_name.write_bytes(bytes(raw_empty))
        with BinaryReader.open_file(empty_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name)

        # read_entry out of bounds
        valid_path = tmp_path / "valid.afs"
        valid_path.write_bytes(_build_afs([("a.bin", b"1234")]))
        with BinaryReader.open_file(valid_path) as reader:
            _, entries = fmt.list_entries(reader, valid_path)
            bad_entry = entries[0].__class__(
                name="a.bin", size=len(raw) + 100, packed_size=None, offset=0x800, type="unknown"
            )
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, bad_entry)

    def test_create_rejects_empty_and_overlong_name(self, tmp_path: Path) -> None:
        import io

        src_dir = tmp_path / "src"
        src_dir.mkdir()
        long_name = "a" * 32 + ".bin"
        (src_dir / long_name).write_bytes(b"data")

        with pytest.raises(ValueError):
            with garex.create_archive(
                tmp_path / "empty.afs",
                [],
                base_dir=src_dir,
                format="AFS",
                backend="native",
            ):
                pass

        with pytest.raises(CorruptArchiveError):
            AfsFormat().create(io.BytesIO(), [], base_dir=src_dir)

        with pytest.raises(CorruptArchiveError):
            with garex.create_archive(
                tmp_path / "long.afs",
                [long_name],
                base_dir=src_dir,
                format="AFS",
                backend="native",
            ):
                pass

    @pytest.mark.bridge
    def test_bridge_parity(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        payload = b"GARbro AFS parity check!" + bytes(range(64))
        (src_dir / "sample.bin").write_bytes(payload)

        arc_path = tmp_path / "parity.afs"
        with garex.create_archive(
            arc_path,
            ["sample.bin"],
            base_dir=src_dir,
            format="AFS",
            backend="native",
        ):
            pass

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert len(bridge_arc) == 1
            assert bridge_arc.entries()[0].name == "sample.bin"
            assert (
                hashlib.sha256(bridge_arc.read("sample.bin")).hexdigest()
                == hashlib.sha256(payload).hexdigest()
            )
