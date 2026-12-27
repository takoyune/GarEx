"""Integration and hardening tests for pure-Python ARCX archive format."""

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

ARCX_MAGIC = b"ARCX"
HEADER_SIZE = 0x10
NAME_SIZE = 100
META_SIZE = 0x1C
ENTRY_SIZE = NAME_SIZE + META_SIZE  # 0x80 (128)


def _encode_lzss_literals(data: bytes) -> bytes:
    """Encode bytes as a valid Okumura 1989 LZSS stream using literal runs."""
    out = bytearray()
    for i in range(0, len(data), 8):
        chunk = data[i : i + 8]
        ctl = (1 << len(chunk)) - 1
        out.append(ctl)
        out.extend(chunk)
    return bytes(out)


def _build_arcx(entries: list[tuple[str, bytes, bool]]) -> bytes:
    """Build a valid synthetic ARCX archive.

    Each tuple is ``(name, raw_payload, pack_with_lzss)``.
    """
    count = len(entries)
    cursor = HEADER_SIZE + count * ENTRY_SIZE
    header = struct.pack("<4siII", ARCX_MAGIC, count, 0, 0)
    index = bytearray()
    body = bytearray()

    for name, raw, is_packed in entries:
        encoded_name = name.encode("cp932").ljust(NAME_SIZE, b"\x00")
        stored = _encode_lzss_literals(raw) if is_packed else raw
        index += encoded_name
        index += struct.pack("<III7xB8x", cursor, len(stored), len(raw), 1 if is_packed else 0)
        body += stored
        cursor += len(stored)

    return bytes(header + index + body)


class TestNativeArcx:
    """Test suite for ARCX native archive format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("ARCX")
        assert fmt is not None
        assert fmt.tag == "ARCX"
        assert fmt.extensions == ("arc",)
        assert fmt.can_write is True
        assert get_native_format("ARC/ARCX") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("ARCX")
        assert fmt is not None
        backend = NativeBackend()

        wrong_magic = tmp_path / "wrong.arc"
        wrong_magic.write_bytes(b"NOPE" + struct.pack("<iII", 1, 0, 0) + b"\x00" * ENTRY_SIZE)
        with BinaryReader.open_file(wrong_magic) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(wrong_magic) is None

        rand_file = tmp_path / "random.arc"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)

        tiny = tmp_path / "tiny.arc"
        tiny.write_bytes(b"ARCX\x01\x00\x00\x00")
        with BinaryReader.open_file(tiny) as reader:
            assert not fmt.probe(reader)

        zero_cnt = tmp_path / "zero.arc"
        zero_cnt.write_bytes(struct.pack("<4siII", ARCX_MAGIC, 0, 0, 0))
        with BinaryReader.open_file(zero_cnt) as reader:
            assert not fmt.probe(reader)

        neg_cnt = tmp_path / "neg.arc"
        neg_cnt.write_bytes(struct.pack("<4siII", ARCX_MAGIC, -1, 0, 0))
        with BinaryReader.open_file(neg_cnt) as reader:
            assert not fmt.probe(reader)

        huge_cnt = tmp_path / "huge.arc"
        huge_cnt.write_bytes(struct.pack("<4siII", ARCX_MAGIC, 0x40000, 0, 0))
        with BinaryReader.open_file(huge_cnt) as reader:
            assert not fmt.probe(reader)

        trunc_idx = tmp_path / "trunc_idx.arc"
        trunc_idx.write_bytes(struct.pack("<4siII", ARCX_MAGIC, 2, 0, 0) + b"\x00" * ENTRY_SIZE)
        with BinaryReader.open_file(trunc_idx) as reader:
            assert not fmt.probe(reader)

        # Valid header/index shape, but first entry offset extends past EOF
        bad_first = tmp_path / "bad_first.arc"
        bad_first.write_bytes(
            struct.pack("<4siII", ARCX_MAGIC, 1, 0, 0)
            + b"a.bin".ljust(NAME_SIZE, b"\x00")
            + struct.pack("<III7xB8x", HEADER_SIZE + ENTRY_SIZE, 100, 100, 0)
        )
        with BinaryReader.open_file(bad_first) as reader:
            assert not fmt.probe(reader)

        # Valid synthetic archive probes True
        valid = tmp_path / "valid.arc"
        valid.write_bytes(_build_arcx([("a.txt", b"ok", False)]))
        with BinaryReader.open_file(valid) as reader:
            assert fmt.probe(reader)
        probed = backend.probe(valid)
        assert probed is not None
        assert probed["format"] == "ARCX"

    def test_synthetic_open_list_read_unpacked_and_lzss(self, tmp_path: Path) -> None:
        raw_plain = b"hello ARCX plain payload"
        raw_packed = b"ARCX LZSS compressed payload! " * 6
        arc_path = tmp_path / "sample.arc"
        arc_path.write_bytes(
            _build_arcx(
                [
                    ("scripts/intro.txt", raw_plain, False),
                    ("data/blob.bin", raw_packed, True),
                    ("empty.dat", b"", False),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "ARCX"
            entries = arc.entries()
            assert len(entries) == 3

            assert entries[0].name == "scripts/intro.txt"
            assert entries[0].size == len(raw_plain)
            assert entries[0].packed_size is None
            assert entries[0].type == "script"

            assert entries[1].name == "data/blob.bin"
            assert entries[1].size == len(raw_packed)
            assert entries[1].packed_size == len(_encode_lzss_literals(raw_packed))

            assert entries[2].name == "empty.dat"
            assert entries[2].size == 0

            assert arc.read("scripts/intro.txt") == raw_plain
            assert arc.read("data/blob.bin") == raw_packed
            assert arc.read("empty.dat") == b""

    def test_read_entry_without_prior_list_uses_reader_cache(self, tmp_path: Path) -> None:
        fmt = get_native_format("ARCX")
        assert fmt is not None

        payload = b"lazy cache population payload"
        arc_path = tmp_path / "cache.arc"
        arc_path.write_bytes(_build_arcx([("packed.bin", payload, True)]))

        with BinaryReader.open_file(arc_path) as reader:
            _, entries = fmt.list_entries(reader, arc_path)
            assert reader.cache  # populated on reader instance

        with BinaryReader.open_file(arc_path) as fresh_reader:
            assert not fresh_reader.cache
            result = fmt.read_entry(fresh_reader, entries[0])
            assert result == payload
            assert fresh_reader.cache

    def test_create_roundtrip(self, tmp_path: Path) -> None:
        fmt = get_native_format("ARCX")
        assert fmt is not None

        src_dir = tmp_path / "src"
        (src_dir / "sub").mkdir(parents=True)
        (src_dir / "hello.txt").write_bytes(b"roundtrip text")
        (src_dir / "sub" / "img.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x01\x02\x03")

        out_arc = tmp_path / "created.arc"
        with open(out_arc, "wb") as f:
            fmt.create(f, ["hello.txt", "sub/img.png"], base_dir=src_dir)

        with garex.open_archive(out_arc, backend="native") as arc:
            assert arc.format == "ARCX"
            entries = arc.entries()
            assert [e.name for e in entries] == ["hello.txt", "sub/img.png"]
            assert arc.read("hello.txt") == b"roundtrip text"
            assert arc.read("sub/img.png") == b"\x89PNG\r\n\x1a\n" + b"\x01\x02\x03"

    def test_corrupt_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("ARCX")
        assert fmt is not None

        bad_magic = tmp_path / "bad_magic.arc"
        bad_magic.write_bytes(b"XXXX" + struct.pack("<iII", 1, 0, 0) + b"\x00" * ENTRY_SIZE)
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        short_hdr = tmp_path / "short.arc"
        short_hdr.write_bytes(b"ARCX\x01\x00")
        with BinaryReader.open_file(short_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short_hdr)

        insane_cnt = tmp_path / "insane.arc"
        insane_cnt.write_bytes(struct.pack("<4siII", ARCX_MAGIC, 0x50000, 0, 0))
        with BinaryReader.open_file(insane_cnt) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, insane_cnt)

        overlap = tmp_path / "overlap.arc"
        overlap.write_bytes(
            struct.pack("<4siII", ARCX_MAGIC, 1, 0, 0)
            + b"ov.bin".ljust(NAME_SIZE, b"\x00")
            + struct.pack("<III7xB8x", HEADER_SIZE, 4, 4, 0)
            + b"1234"
        )
        with BinaryReader.open_file(overlap) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, overlap)

        oob = tmp_path / "oob.arc"
        oob.write_bytes(
            struct.pack("<4siII", ARCX_MAGIC, 1, 0, 0)
            + b"oob.bin".ljust(NAME_SIZE, b"\x00")
            + struct.pack("<III7xB8x", HEADER_SIZE + ENTRY_SIZE, 100, 100, 0)
            + b"short"
        )
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        plain = b"bridge parity plain data"
        packed = b"bridge parity lzss data " * 5
        arc_path = tmp_path / "parity.arc"
        arc_path.write_bytes(
            _build_arcx(
                [
                    ("plain.txt", plain, False),
                    ("sub/packed.bin", packed, True),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "ARCX"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert bridge_arc.read(be.name) == native_data[ne.name]
