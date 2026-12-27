"""Integration and unit tests for pure-Python Tanaka Tatsuhiro MBF (.mbf) archive format."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.mbf import MbfFormat
from garex.errors import CorruptArchiveError


def _make_bc_chunk(body: bytes) -> bytes:
    """Construct a valid BC payload chunk with embedded uint32 LE total size."""
    total_size = 6 + len(body)
    return b"BC" + struct.pack("<I", total_size) + body


def _make_seq_chunk(body: bytes) -> bytes:
    """Construct a valid $SEQ payload chunk with embedded uint32 LE total size."""
    total_size = 8 + len(body)
    return b"$SEQ" + struct.pack("<I", total_size) + body


def _build_mbf(
    entries: list[tuple[str, bytes]],
    *,
    magic: bytes = b"MBF0",
    flags: int = 0,
    skip_record: str | None = None,
    encoding: str = "cp932",
    nul_terminate: bool = True,
) -> bytes:
    """Construct a synthetic Tanaka MBF archive."""
    index_buf = bytearray()
    count = len(entries)

    if skip_record is not None:
        raw_skip = skip_record.encode(encoding)
        if nul_terminate:
            raw_skip += b"\x00"
        index_buf.extend(struct.pack("<H", len(raw_skip) + 2))
        index_buf.extend(raw_skip)
        count += 1

    payload_buf = bytearray()
    for name, payload in entries:
        raw_name = name.encode(encoding)
        if nul_terminate:
            raw_name += b"\x00"
        index_buf.extend(struct.pack("<H", len(raw_name) + 2))
        index_buf.extend(raw_name)
        payload_buf.extend(payload)

    data_offset = 0x20 + len(index_buf)
    header = struct.pack("<4siIB19s", magic, count, data_offset, flags, b"\x00" * 19)
    return header + bytes(index_buf) + bytes(payload_buf)


class TestNativeMbf:
    """Test suite for Tanaka MBF (.mbf) native archive decoder and writer."""

    def test_format_metadata_and_aliases(self) -> None:
        fmt = MbfFormat()
        assert fmt.tag == "MBF"
        assert fmt.extensions == ("mbf",)
        assert fmt.aliases == ("MBF0", "TANAKA/MBF")
        assert fmt.can_write is True

        assert get_native_format("MBF") is not None
        assert get_native_format("MBF0") is not None
        assert get_native_format("TANAKA/MBF") is not None

    def test_probe_valid_mbf0_and_mbf1(self, tmp_path: Path) -> None:
        fmt = MbfFormat()
        for magic in (b"MBF0", b"MBF1"):
            arc_path = tmp_path / f"valid_{magic.decode()}.mbf"
            arc_path.write_bytes(_build_mbf([("bg01.bc", _make_bc_chunk(b"\x01\x02\x03\x04"))], magic=magic))
            with BinaryReader.open_file(arc_path) as reader:
                assert fmt.probe(reader) is True

    def test_probe_rejects_invalid_magic_and_structure(self, tmp_path: Path) -> None:
        fmt = MbfFormat()

        # Wrong magic
        bad_magic = tmp_path / "bad_magic.mbf"
        bad_magic.write_bytes(_build_mbf([("a.bc", _make_bc_chunk(b"x"))], magic=b"NOPE"))
        with BinaryReader.open_file(bad_magic) as reader:
            assert fmt.probe(reader) is False

        # Truncated header
        short = tmp_path / "short.mbf"
        short.write_bytes(b"MBF0\x01\x00\x00\x00")
        with BinaryReader.open_file(short) as reader:
            assert fmt.probe(reader) is False

        # Invalid count (0, negative, too large)
        for bad_count in (0, -1, 0x40000):
            bad = tmp_path / f"bad_count_{bad_count}.mbf"
            bad.write_bytes(struct.pack("<4siIB19s", b"MBF0", bad_count, 0x20, 0, b"\x00" * 19))
            with BinaryReader.open_file(bad) as reader:
                assert fmt.probe(reader) is False

        # Valid magic/header but invalid payload signature
        bad_chunk = tmp_path / "bad_chunk.mbf"
        bad_chunk.write_bytes(_build_mbf([("a.bin", b"XXXX\x08\x00\x00\x00")]))
        with BinaryReader.open_file(bad_chunk) as reader:
            assert fmt.probe(reader) is False

    def test_open_list_and_read_bc_and_seq(self, tmp_path: Path) -> None:
        bc_payload = _make_bc_chunk(bytes(range(32)))
        seq_payload = _make_seq_chunk(b"SEQDATA_0123456789")

        arc_path = tmp_path / "gfx.mbf"
        arc_path.write_bytes(
            _build_mbf(
                [
                    ("sprite01.bc", bc_payload),
                    ("anim01.seq", seq_payload),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "MBF"
            assert len(arc) == 2
            entries = arc.entries()
            assert [e.name for e in entries] == ["sprite01.bc", "anim01.seq"]
            assert [e.size for e in entries] == [len(bc_payload), len(seq_payload)]
            assert entries[0].type == "image"
            assert arc.read("sprite01.bc") == bc_payload
            assert arc.read("anim01.seq") == seq_payload

    def test_skip_flag_ignores_first_index_record(self, tmp_path: Path) -> None:
        bc_payload = _make_bc_chunk(b"TANAKA_MBF")
        arc_path = tmp_path / "flagged.mbf"
        arc_path.write_bytes(
            _build_mbf(
                [("real_entry.bc", bc_payload)],
                flags=1,
                skip_record="dummy_header_entry",
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            entries = arc.entries()
            assert [e.name for e in entries] == ["real_entry.bc"]
            assert arc.read("real_entry.bc") == bc_payload

    def test_cp932_entry_name(self, tmp_path: Path) -> None:
        name = "背景01.bc"
        bc_payload = _make_bc_chunk(b"JP_IMAGE")
        arc_path = tmp_path / "jp.mbf"
        arc_path.write_bytes(_build_mbf([(name, bc_payload)], encoding="cp932"))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.entries()[0].name == name
            assert arc.read(name) == bc_payload

    def test_create_and_roundtrip_native(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        bc_payload = _make_bc_chunk(b"\xde\xad\xbe\xef" * 10)
        seq_payload = _make_seq_chunk(b"timeline_events")
        (src_dir / "hero.bc").write_bytes(bc_payload)
        (src_dir / "hero.seq").write_bytes(seq_payload)

        out_path = tmp_path / "out.mbf"
        with garex.create_archive(
            out_path,
            {"hero.bc": src_dir / "hero.bc", "hero.seq": src_dir / "hero.seq"},
            format="MBF",
            backend="native",
        ) as arc:
            assert arc.format == "MBF"
            assert [e.name for e in arc.entries()] == ["hero.bc", "hero.seq"]

        with garex.open_archive(out_path, backend="native") as arc:
            assert arc.format == "MBF"
            assert len(arc) == 2
            assert arc.entries()[0].type == "image"
            assert arc.read("hero.bc") == bc_payload
            assert arc.read("hero.seq") == seq_payload

    def test_create_rejects_invalid_chunk_payload(self, tmp_path: Path) -> None:
        bad_file = tmp_path / "raw.bin"
        bad_file.write_bytes(b"not a BC or $SEQ chunk")
        out_path = tmp_path / "bad.mbf"

        with pytest.raises(ValueError, match="BC|\\$SEQ"):
            garex.create_archive(out_path, {"raw.bin": bad_file}, format="MBF", backend="native")

        mismatch_bc = tmp_path / "bad_len.bc"
        mismatch_bc.write_bytes(b"BC" + struct.pack("<I", 99) + b"1234")
        with pytest.raises(ValueError, match="size"):
            garex.create_archive(out_path, {"bad_len.bc": mismatch_bc}, format="MBF", backend="native")

    def test_corrupt_archives_raise(self, tmp_path: Path) -> None:
        fmt = MbfFormat()

        # Bad signature
        bad_sig = tmp_path / "bad_sig.mbf"
        bad_sig.write_bytes(_build_mbf([("a.bc", _make_bc_chunk(b"x"))], magic=b"BAD!"))
        with BinaryReader.open_file(bad_sig) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_sig)

        # name_length < 3
        bad_namelen = tmp_path / "bad_namelen.mbf"
        bad_namelen.write_bytes(
            struct.pack("<4siIB19s", b"MBF0", 1, 0x22, 0, b"\x00" * 19) + struct.pack("<H", 2)
        )
        with BinaryReader.open_file(bad_namelen) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_namelen)

        # Empty name (length 3 containing only NUL)
        empty_name = tmp_path / "empty_name.mbf"
        empty_name.write_bytes(
            struct.pack("<4siIB19s", b"MBF0", 1, 0x23, 0, b"\x00" * 19)
            + struct.pack("<HB", 3, 0)
            + _make_bc_chunk(b"x")
        )
        with BinaryReader.open_file(empty_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name)

        # data_offset overlaps index table
        overlap = tmp_path / "overlap.mbf"
        raw = bytearray(_build_mbf([("long_name.bc", _make_bc_chunk(b"1234"))]))
        struct.pack_into("<I", raw, 8, 0x22)
        overlap.write_bytes(bytes(raw))
        with BinaryReader.open_file(overlap) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, overlap)

        # Chunk size exceeds file size
        trunc_chunk = tmp_path / "trunc_chunk.mbf"
        bad_bc = b"BC" + struct.pack("<I", 500) + b"short"
        trunc_chunk.write_bytes(_build_mbf([("a.bc", bad_bc)]))
        with BinaryReader.open_file(trunc_chunk) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_chunk)

        # Unknown chunk signature
        bad_chunk_sig = tmp_path / "bad_chunk_sig.mbf"
        bad_chunk_sig.write_bytes(_build_mbf([("a.bin", b"NOPE\x08\x00\x00\x00")]))
        with BinaryReader.open_file(bad_chunk_sig) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_chunk_sig)

        # BC chunk with declared size < 6
        tiny_bc = tmp_path / "tiny_bc.mbf"
        tiny_bc.write_bytes(_build_mbf([("a.bc", b"BC" + struct.pack("<I", 4))]))
        with BinaryReader.open_file(tiny_bc) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, tiny_bc)

        # $SEQ chunk with declared size < 8
        tiny_seq = tmp_path / "tiny_seq.mbf"
        tiny_seq.write_bytes(_build_mbf([("a.seq", b"$SEQ" + struct.pack("<I", 6))]))
        with BinaryReader.open_file(tiny_seq) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, tiny_seq)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic_mbf(self, tmp_path: Path) -> None:
        bc_payload = _make_bc_chunk(bytes(range(48)))
        seq_payload = _make_seq_chunk(b"BRIDGE_SEQ_CHECK")

        arc_path = tmp_path / "parity.mbf"
        arc_path.write_bytes(
            _build_mbf(
                [
                    ("sprite.bc", bc_payload),
                    ("motion.seq", seq_payload),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_bytes = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            bridge_entries = bridge_arc.entries()
            assert [e.name for e in bridge_entries] == [e.name for e in native_entries]
            assert [e.size for e in bridge_entries] == [e.size for e in native_entries]
            for name, expected in native_bytes.items():
                actual = bridge_arc.read(name)
                assert hashlib.sha256(actual).hexdigest() == hashlib.sha256(expected).hexdigest()
