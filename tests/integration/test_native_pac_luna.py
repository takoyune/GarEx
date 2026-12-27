"""Integration and unit tests for pure-Python LunaSoft PAC/LUNA (.pac) decoder & creator."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.pac_luna import PacLunaFormat
from garex.errors import CorruptArchiveError

PAC_LUNA_MAGIC = b"\x82\xcf\x82\xad"
PAC_LUNA_HEADER_SIZE = 0x10
PAC_LUNA_ENTRY_SIZE_32 = 0x10C
PAC_LUNA_ENTRY_SIZE_64 = 0x110


def _build_pac_luna(
    entries: list[tuple[str, bytes]],
    *,
    long_offsets: bool = False,
) -> bytes:
    """Helper to construct a synthetic PAC/LUNA archive."""
    entry_size = PAC_LUNA_ENTRY_SIZE_64 if long_offsets else PAC_LUNA_ENTRY_SIZE_32
    count = len(entries)
    base_offset = PAC_LUNA_HEADER_SIZE + count * entry_size

    buf = bytearray(base_offset)
    struct.pack_into("<4siII", buf, 0, PAC_LUNA_MAGIC, count, base_offset, 0)

    cur = PAC_LUNA_HEADER_SIZE
    for name, data in entries:
        raw_name = name.encode("cp932")
        assert 1 <= len(raw_name) <= 0x100
        rel_offset = len(buf) - base_offset
        size = len(data)
        buf.extend(data)

        buf[cur : cur + len(raw_name)] = raw_name
        if long_offsets:
            struct.pack_into("<qII", buf, cur + 0x100, rel_offset, size, len(raw_name))
        else:
            struct.pack_into("<III", buf, cur + 0x100, rel_offset, size, len(raw_name))
        cur += entry_size

    return bytes(buf)


class TestNativePacLuna:
    """Test suite for LunaSoft PAC/LUNA native format."""

    def test_alias_registered(self) -> None:
        fmt = get_native_format("LUNASOFT/PAC")
        assert fmt is not None
        assert fmt.tag == "PAC/LUNA"
        assert fmt.can_write is True

    def test_probe_invalid_and_random_signatures(self, tmp_path: Path) -> None:
        fmt = PacLunaFormat()

        bad = tmp_path / "bad.pac"
        bad.write_bytes(b"NOPE" + b"\x00" * 64)
        with BinaryReader.open_file(bad) as reader:
            assert fmt.probe(reader) is False

        short = tmp_path / "short.pac"
        short.write_bytes(PAC_LUNA_MAGIC)
        with BinaryReader.open_file(short) as reader:
            assert fmt.probe(reader) is False

        zero_count = tmp_path / "zero.pac"
        zero_count.write_bytes(struct.pack("<4siII", PAC_LUNA_MAGIC, 0, 0x10, 0))
        with BinaryReader.open_file(zero_count) as reader:
            assert fmt.probe(reader) is False

        oversized_count = tmp_path / "huge.pac"
        oversized_count.write_bytes(struct.pack("<4siII", PAC_LUNA_MAGIC, 9999, 0x10, 0))
        with BinaryReader.open_file(oversized_count) as reader:
            assert fmt.probe(reader) is False

    def test_synthetic_open_list_read_32bit(self, tmp_path: Path) -> None:
        txt_data = b"LunaSoft PAC/LUNA test script\r\n"
        png_data = b"\x89PNG\r\n\x1a\n" + bytes(range(64))
        name_jp = "scenario/序章.txt"
        jp_data = "こんにちは PAC/LUNA".encode("utf-8")

        arc_path = tmp_path / "sample32.pac"
        arc_path.write_bytes(
            _build_pac_luna(
                [
                    ("script.txt", txt_data),
                    ("cg/title.png", png_data),
                    (name_jp, jp_data),
                ],
                long_offsets=False,
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "PAC/LUNA"
            assert len(arc) == 3
            entries = arc.entries()
            assert [e.name for e in entries] == ["script.txt", "cg/title.png", name_jp]
            assert arc.read("script.txt") == txt_data
            assert arc.read("cg/title.png") == png_data
            assert arc.read(name_jp) == jp_data

    def test_synthetic_open_list_read_64bit_offsets(self, tmp_path: Path) -> None:
        a_data = b"64-bit offset entry A"
        b_data = b"64-bit offset entry B\x00\x01\x02"

        arc_path = tmp_path / "sample64.pac"
        arc_path.write_bytes(
            _build_pac_luna(
                [
                    ("dir/a.txt", a_data),
                    ("dir/b.bin", b_data),
                ],
                long_offsets=True,
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "PAC/LUNA"
            assert len(arc) == 2
            assert arc.read("dir/a.txt") == a_data
            assert arc.read("dir/b.bin") == b_data

    def test_create_and_read_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        (src_dir / "sub").mkdir(parents=True)

        a_data = b"Alpha payload 12345"
        b_data = b"Beta binary \x00\x01\x02\x03\xfe\xff"
        (src_dir / "alpha.txt").write_bytes(a_data)
        (src_dir / "sub" / "beta.bin").write_bytes(b_data)

        arc_path = tmp_path / "created.pac"
        with garex.create_archive(
            arc_path,
            ["alpha.txt", "sub/beta.bin"],
            base_dir=src_dir,
            format="LUNASOFT/PAC",
            backend="native",
        ) as created:
            assert created.format == "PAC/LUNA"
            assert len(created) == 2

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "PAC/LUNA"
            assert arc.read("alpha.txt") == a_data
            assert arc.read("sub/beta.bin") == b_data

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = PacLunaFormat()

        # Directory count exceeds file length
        trunc_dir = tmp_path / "trunc_dir.pac"
        trunc_dir.write_bytes(struct.pack("<4siII", PAC_LUNA_MAGIC, 5, 0x10, 0))
        with BinaryReader.open_file(trunc_dir) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_dir)

        # Negative count
        neg_count = tmp_path / "neg.pac"
        neg_count.write_bytes(struct.pack("<4siII", PAC_LUNA_MAGIC, -1, 0x10, 0))
        with BinaryReader.open_file(neg_count) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, neg_count)

        # Entry name length exceeds 0x100
        bad_name_len = bytearray(PAC_LUNA_HEADER_SIZE + PAC_LUNA_ENTRY_SIZE_32)
        struct.pack_into("<4siII", bad_name_len, 0, PAC_LUNA_MAGIC, 1, len(bad_name_len), 0)
        struct.pack_into("<III", bad_name_len, PAC_LUNA_HEADER_SIZE + 0x100, 0, 0, 0x101)
        bad_name_path = tmp_path / "bad_name.pac"
        bad_name_path.write_bytes(bytes(bad_name_len))
        with BinaryReader.open_file(bad_name_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_name_path)

        # Entry payload extends beyond file length
        bad_payload = bytearray(PAC_LUNA_HEADER_SIZE + PAC_LUNA_ENTRY_SIZE_32)
        struct.pack_into("<4siII", bad_payload, 0, PAC_LUNA_MAGIC, 1, len(bad_payload), 0)
        bad_payload[PAC_LUNA_HEADER_SIZE : PAC_LUNA_HEADER_SIZE + 5] = b"a.txt"
        struct.pack_into("<III", bad_payload, PAC_LUNA_HEADER_SIZE + 0x100, 0, 100, 5)
        bad_payload_path = tmp_path / "bad_payload.pac"
        bad_payload_path.write_bytes(bytes(bad_payload))
        with BinaryReader.open_file(bad_payload_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_payload_path)

    def test_empty_entry_read(self, tmp_path: Path) -> None:
        arc_path = tmp_path / "empty_entry.pac"
        arc_path.write_bytes(_build_pac_luna([("empty.dat", b"")]))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert len(arc) == 1
            assert arc.read("empty.dat") == b""

    @pytest.mark.bridge
    def test_bridge_parity(self, tmp_path: Path) -> None:
        payload = b"Bridge parity check data\x00\xaa\x55"
        arc_path = tmp_path / "parity.pac"
        arc_path.write_bytes(_build_pac_luna([("test.bin", payload)]))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert len(native_arc) == len(bridge_arc) == 1
                assert (
                    hashlib.sha256(native_arc.read("test.bin")).hexdigest()
                    == hashlib.sha256(bridge_arc.read("test.bin")).hexdigest()
                )
