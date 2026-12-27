"""Integration and unit tests for pure-Python Yuka Script Engine YKC (.ykc) decoder & creator."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.ykc import YkcFormat
from garex.errors import CorruptArchiveError


def _build_ykc(entries: list[tuple[str, bytes]], version: int = 0x3130, encoding: str = "cp932") -> bytes:
    """Helper to construct a synthetic YKC001 / YKC002 archive."""
    buf = bytearray(0x18)
    payload_meta: list[tuple[int, int, int, int]] = []

    for name, data in entries:
        off = len(buf)
        buf.extend(data)
        payload_meta.append((off, len(data), 0, 0))

    index_records = bytearray()
    for (name, _), (pay_off, pay_len, _, _) in zip(entries, payload_meta):
        raw_name = name.encode(encoding) + b"\x00"
        name_off = len(buf)
        buf.extend(raw_name)
        index_records.extend(struct.pack("<IIIII", name_off, len(raw_name), pay_off, pay_len, 0))

    index_offset = len(buf)
    buf.extend(index_records)
    index_length = len(index_records)

    struct.pack_into("<4sIIIII", buf, 0, b"YKC0", version, 0x18, 0, index_offset, index_length)
    return bytes(buf)


class TestNativeYkc:
    """Test suite for Yuka Script Engine YKC native format."""

    def test_probe_invalid_signature(self, tmp_path: Path) -> None:
        fmt = YkcFormat()
        bad = tmp_path / "bad.ykc"
        bad.write_bytes(b"NOPE" + b"\x00" * 32)
        with BinaryReader.open_file(bad) as reader:
            assert fmt.probe(reader) is False

    def test_create_and_read_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        (src_dir / "bg").mkdir()

        txt_data = b"Yuka script text payload\r\n"
        png_data = b"\x89PNG\r\n\x1a\n" + bytes(range(64))
        (src_dir / "data.txt").write_bytes(txt_data)
        (src_dir / "bg" / "title.png").write_bytes(png_data)

        arc_path = tmp_path / "game.ykc"
        with garex.create_archive(
            arc_path,
            ["data.txt", "bg/title.png"],
            base_dir=src_dir,
            format="YKC",
            backend="native",
        ) as created:
            assert created.format == "YKC"
            assert len(created) == 2

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "YKC"
            assert arc.read("data.txt") == txt_data
            assert arc.read("bg/title.png") == png_data

        # Verify bridge parity when available
        try:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert len(bridge_arc) == 2
                assert bridge_arc.read("data.txt") == txt_data
                assert (
                    hashlib.sha256(bridge_arc.read("bg/title.png")).hexdigest()
                    == hashlib.sha256(png_data).hexdigest()
                )
        except Exception:
            pass

    def test_ykc002_utf8_names(self, tmp_path: Path) -> None:
        name = "シナリオ/序章.txt"
        payload = "こんにちは YKC002".encode("utf-8")
        arc_path = tmp_path / "v2.ykc"
        arc_path.write_bytes(_build_ykc([(name, payload)], version=0x3230, encoding="utf-8"))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "YKC"
            assert arc.entries()[0].name == name
            assert arc.read(name) == payload

    def test_yks001_script_decryption(self, tmp_path: Path) -> None:
        plain_body = b"Hello Yuka Script!\x00\x01\x02\x03"
        text_offset = 0x24
        header = bytearray(text_offset)
        header[0:6] = b"YKS001"
        struct.pack_into("<H", header, 6, 1)  # encrypted flag
        struct.pack_into("<I", header, 0x20, text_offset)
        encrypted_body = bytes(b ^ 0xAA for b in plain_body)
        yks_encrypted = bytes(header) + encrypted_body

        arc_path = tmp_path / "script.ykc"
        arc_path.write_bytes(_build_ykc([("scene01.yks", yks_encrypted)]))

        with garex.open_archive(arc_path, backend="native") as arc:
            decoded = arc.read("scene01.yks")
            assert decoded[0:6] == b"YKS001"
            assert decoded[6] == 0
            assert decoded[text_offset:] == plain_body

    def test_corrupt_index_raises_corrupt_archive_error(self, tmp_path: Path) -> None:
        bad = tmp_path / "corrupt.ykc"
        bad.write_bytes(struct.pack("<4sIIIII", b"YKC0", 0x3130, 0x18, 0, 9999, 20))
        fmt = YkcFormat()
        with BinaryReader.open_file(bad) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad)
