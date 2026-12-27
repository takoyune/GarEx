"""Integration and unit tests for pure-Python MangaGamer PAC/SHA (.pac) decoder & creator."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.pac_sha import PacShaFormat
from garex.errors import CorruptArchiveError


def _build_pac_sha(entries: list[tuple[str, bytes]]) -> bytes:
    """Helper to construct a synthetic PAC/SHA archive."""
    header_size = 0x0C
    entry_size = 0x50
    count = len(entries)
    data_start = header_size + count * entry_size

    buf = bytearray(data_start)
    struct.pack_into("<4sIi", buf, 0, b"SHA_", 0, count)

    cur = header_size
    for name, data in entries:
        raw_name = name.encode("utf-8")
        assert 1 <= len(raw_name) <= 0x3F
        offset = len(buf)
        size = len(data)
        buf.extend(data)

        buf[cur] = len(raw_name)
        buf[cur + 1 : cur + 1 + len(raw_name)] = raw_name
        struct.pack_into("<II", buf, cur + 0x40, offset, size)
        cur += entry_size

    return bytes(buf)


class TestNativePacSha:
    """Test suite for MangaGamer PAC/SHA native format."""

    def test_probe_invalid_and_random_signatures(self, tmp_path: Path) -> None:
        fmt = PacShaFormat()

        bad = tmp_path / "bad.pac"
        bad.write_bytes(b"NOPE" + b"\x00" * 64)
        with BinaryReader.open_file(bad) as reader:
            assert fmt.probe(reader) is False

        short = tmp_path / "short.pac"
        short.write_bytes(b"SHA_")
        with BinaryReader.open_file(short) as reader:
            assert fmt.probe(reader) is False

        zero_count = tmp_path / "zero.pac"
        zero_count.write_bytes(struct.pack("<4sIi", b"SHA_", 0, 0))
        with BinaryReader.open_file(zero_count) as reader:
            assert fmt.probe(reader) is False

        oversized_count = tmp_path / "huge.pac"
        oversized_count.write_bytes(struct.pack("<4sIi", b"SHA_", 0, 9999))
        with BinaryReader.open_file(oversized_count) as reader:
            assert fmt.probe(reader) is False

    def test_synthetic_open_list_read(self, tmp_path: Path) -> None:
        txt_data = b"MangaGamer PAC/SHA test script\r\n"
        png_data = b"\x89PNG\r\n\x1a\n" + bytes(range(64))
        name_utf8 = "序章.txt"
        utf8_data = "こんにちは SHA_".encode("utf-8")

        arc_path = tmp_path / "sample.pac"
        arc_path.write_bytes(
            _build_pac_sha(
                [
                    ("script.txt", txt_data),
                    ("title.png", png_data),
                    (name_utf8, utf8_data),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "PAC/SHA"
            assert len(arc) == 3
            entries = arc.entries()
            assert [e.name for e in entries] == ["script.txt", "title.png", name_utf8]
            assert arc.read("script.txt") == txt_data
            assert arc.read("title.png") == png_data
            assert arc.read(name_utf8) == utf8_data

    def test_create_and_read_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        a_data = b"Alpha payload 12345"
        b_data = b"Beta binary \x00\x01\x02\x03\xfe\xff"
        (src_dir / "alpha.txt").write_bytes(a_data)
        (src_dir / "beta.bin").write_bytes(b_data)

        arc_path = tmp_path / "created.pac"
        with garex.create_archive(
            arc_path,
            ["alpha.txt", "beta.bin"],
            base_dir=src_dir,
            format="SHA",
            backend="native",
        ) as created:
            assert created.format == "PAC/SHA"
            assert len(created) == 2

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "PAC/SHA"
            assert arc.read("alpha.txt") == a_data
            assert arc.read("beta.bin") == b_data

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = PacShaFormat()

        # Directory count exceeds file length
        trunc_dir = tmp_path / "trunc_dir.pac"
        trunc_dir.write_bytes(struct.pack("<4sIi", b"SHA_", 0, 5))
        with BinaryReader.open_file(trunc_dir) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_dir)

        # Negative count
        neg_count = tmp_path / "neg.pac"
        neg_count.write_bytes(struct.pack("<4sIi", b"SHA_", 0, -1))
        with BinaryReader.open_file(neg_count) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, neg_count)

        # Entry name length exceeds 0x3F
        bad_name_len = bytearray(0x0C + 0x50)
        struct.pack_into("<4sIi", bad_name_len, 0, b"SHA_", 0, 1)
        bad_name_len[0x0C] = 0x40
        bad_name_path = tmp_path / "bad_name.pac"
        bad_name_path.write_bytes(bytes(bad_name_len))
        with BinaryReader.open_file(bad_name_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_name_path)

        # Entry payload extends beyond file length
        bad_payload = bytearray(0x0C + 0x50)
        struct.pack_into("<4sIi", bad_payload, 0, b"SHA_", 0, 1)
        bad_payload[0x0C] = 5
        bad_payload[0x0D : 0x0D + 5] = b"a.txt"
        struct.pack_into("<II", bad_payload, 0x0C + 0x40, 0x5C, 100)
        bad_payload_path = tmp_path / "bad_payload.pac"
        bad_payload_path.write_bytes(bytes(bad_payload))
        with BinaryReader.open_file(bad_payload_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_payload_path)

    @pytest.mark.bridge
    def test_bridge_parity(self, tmp_path: Path) -> None:
        payload = b"Bridge parity check data\x00\xaa\x55"
        arc_path = tmp_path / "parity.pac"
        arc_path.write_bytes(_build_pac_sha([("test.bin", payload)]))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert len(native_arc) == len(bridge_arc) == 1
                assert (
                    hashlib.sha256(native_arc.read("test.bin")).hexdigest()
                    == hashlib.sha256(bridge_arc.read("test.bin")).hexdigest()
                )
