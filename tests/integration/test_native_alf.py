"""Integration and differential tests for pure-Python Eushully ALF decoder.

Covers companion index lookup (sys4ini.bin, sys3ini.bin, .AAI), LZSS-compressed
index variants (S4AC, S4IC, S3IC), raw S3IN index, strict bounds validation,
and optional bridge differential checks.
"""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.alf import EushullyAlfFormat
from garex.errors import CorruptArchiveError


def _lzss_encode_literals(data: bytes) -> bytes:
    """Encode bytes as a valid Okumura 1989 LZSS literal-only stream."""
    out = bytearray()
    pos = 0
    while pos < len(data):
        chunk = data[pos : pos + 8]
        ctl = (1 << len(chunk)) - 1
        out.append(ctl)
        out.extend(chunk)
        pos += len(chunk)
    return bytes(out)


def _build_sysini(
    arc_names: list[str],
    entries: list[tuple[str, int, int, int, int]],
) -> bytes:
    """Build raw Eushully sys*ini table.

    Each entry tuple is (name, arc_id, file_num, offset, size).
    """
    buf = bytearray()
    buf.extend(struct.pack("<i", len(arc_names)))
    for name in arc_names:
        raw = name.encode("cp932")
        assert len(raw) < 0x100
        buf.extend(raw.ljust(0x100, b"\x00"))
    buf.extend(struct.pack("<i", len(entries)))
    for name, arc_id, file_num, offset, size in entries:
        raw = name.encode("cp932")
        assert len(raw) < 0x40
        buf.extend(raw.ljust(0x40, b"\x00"))
        buf.extend(struct.pack("<iiII", arc_id, file_num, offset, size))
    return bytes(buf)


def _build_index(magic: bytes, raw_table: bytes) -> bytes:
    """Wrap raw sys*ini table in S4AC, S4IC, S3IC, or S3IN header."""
    if magic == b"S4AC":
        packed = _lzss_encode_literals(raw_table)
        hdr = bytearray(0x114)
        hdr[0:4] = magic
        return bytes(hdr) + struct.pack("<I", len(packed)) + packed
    if magic in (b"S4IC", b"S3IC"):
        packed = _lzss_encode_literals(raw_table)
        hdr = bytearray(0x134)
        hdr[0:4] = magic
        return bytes(hdr) + struct.pack("<I", len(packed)) + packed
    if magic == b"S3IN":
        hdr = bytearray(0x12C)
        hdr[0:4] = magic
        return bytes(hdr) + raw_table
    raise ValueError(f"Unsupported magic: {magic!r}")


@pytest.fixture
def alf_format() -> EushullyAlfFormat:
    return EushullyAlfFormat()


class TestNativeEushullyAlf:
    """Test suite for Eushully ALF native format."""

    def test_metadata_and_alias(self, alf_format: EushullyAlfFormat) -> None:
        assert alf_format.tag == "ALF"
        assert alf_format.can_write is False
        assert "EUSHULLY/ALF" in alf_format.aliases
        assert get_native_format("ALF") is not None
        assert get_native_format("EUSHULLY/ALF") is not None

    def test_probe_missing_index_rejected(self, tmp_path: Path, alf_format: EushullyAlfFormat) -> None:
        alf_path = tmp_path / "data01.alf"
        alf_path.write_bytes(b"PAYLOAD_WITHOUT_INDEX" * 4)

        with BinaryReader.open_file(alf_path) as reader:
            assert alf_format.probe(reader) is False

        assert NativeBackend().probe(alf_path) is None

    def test_probe_unrelated_index_rejected(self, tmp_path: Path, alf_format: EushullyAlfFormat) -> None:
        alf_path = tmp_path / "data01.alf"
        alf_path.write_bytes(b"DATA" * 8)

        table = _build_sysini(["other.alf"], [("foo.scr", 0, 1, 0, 4)])
        (tmp_path / "sys4ini.bin").write_bytes(_build_index(b"S4IC", table))

        with BinaryReader.open_file(alf_path) as reader:
            assert alf_format.probe(reader) is False

        assert NativeBackend().probe(alf_path) is None

    def test_probe_invalid_index_magic_rejected(self, tmp_path: Path, alf_format: EushullyAlfFormat) -> None:
        alf_path = tmp_path / "data01.alf"
        alf_path.write_bytes(b"DATA" * 8)
        (tmp_path / "sys4ini.bin").write_bytes(b"BAD!" + b"\x00" * 0x200)

        with BinaryReader.open_file(alf_path) as reader:
            assert alf_format.probe(reader) is False
            with pytest.raises(CorruptArchiveError):
                alf_format.list_entries(reader, alf_path)

    def test_corrupt_index_variants_raise(self, tmp_path: Path, alf_format: EushullyAlfFormat) -> None:
        alf_path = tmp_path / "data01.alf"
        alf_path.write_bytes(b"0123456789ABCDEF")
        ini_path = tmp_path / "sys4ini.bin"

        # 1. Missing index
        with BinaryReader.open_file(alf_path) as reader:
            with pytest.raises(CorruptArchiveError):
                alf_format.list_entries(reader, alf_path)

        # 2. Truncated S4IC header
        ini_path.write_bytes(b"S4IC" + b"\x00" * 0x20)
        with BinaryReader.open_file(alf_path) as reader:
            with pytest.raises(CorruptArchiveError):
                alf_format.list_entries(reader, alf_path)

        # 3. packed_size exceeds file bounds
        hdr = bytearray(0x134)
        hdr[0:4] = b"S4IC"
        ini_path.write_bytes(bytes(hdr) + struct.pack("<I", 99999) + b"\xFF\x00")
        with BinaryReader.open_file(alf_path) as reader:
            with pytest.raises(CorruptArchiveError):
                alf_format.list_entries(reader, alf_path)

        # 4. Invalid arc_count (0)
        bad_arc_count = struct.pack("<i", 0)
        ini_path.write_bytes(_build_index(b"S4IC", bad_arc_count))
        with BinaryReader.open_file(alf_path) as reader:
            with pytest.raises(CorruptArchiveError):
                alf_format.list_entries(reader, alf_path)

        # 5. Invalid arc_id (out of range)
        bad_arc_id = _build_sysini(["data01.alf"], [("a.scr", 5, 0, 0, 4)])
        ini_path.write_bytes(_build_index(b"S4IC", bad_arc_id))
        with BinaryReader.open_file(alf_path) as reader:
            with pytest.raises(CorruptArchiveError):
                alf_format.list_entries(reader, alf_path)

        # 6. Entry offset/size exceeds archive length
        oob_entry = _build_sysini(["data01.alf"], [("a.scr", 0, 0, 10, 20)])
        ini_path.write_bytes(_build_index(b"S4IC", oob_entry))
        with BinaryReader.open_file(alf_path) as reader:
            with pytest.raises(CorruptArchiveError):
                alf_format.list_entries(reader, alf_path)

    def test_s4ic_lzss_open_list_read(self, tmp_path: Path) -> None:
        p1 = b"AGF_IMAGE_PAYLOAD_1"
        p2 = b"RIFF_WAVE_PAYLOAD_22"
        p3 = b"SCRIPT_BODY_333"
        alf_data = p1 + p2 + p3
        alf_path = tmp_path / "sys_data.alf"
        alf_path.write_bytes(alf_data)

        table = _build_sysini(
            ["other.alf", "SYS_DATA.ALF"],
            [
                ("ignored.bin", 0, 0, 0, 4),
                ("cg01.agf", 1, 1, 0, len(p1)),
                ("@", 1, 2, 0, 0),  # Deleted placeholder must be skipped
                ("bgm01.wav", 1, 3, len(p1), len(p2)),
                ("main.scr", 1, 4, len(p1) + len(p2), len(p3)),
            ],
        )
        (tmp_path / "sys4ini.bin").write_bytes(_build_index(b"S4IC", table))

        arc = garex.open_archive(alf_path, backend="native")
        assert arc.format == "ALF"
        entries = {e.name: e for e in arc.entries()}
        assert list(entries.keys()) == ["cg01.agf", "bgm01.wav", "main.scr"]
        assert entries["cg01.agf"].type == "image"
        assert entries["bgm01.wav"].type == "audio"
        assert entries["main.scr"].type == "script"

        dest = tmp_path / "out_s4ic"
        arc.extract_all(dest)
        assert (dest / "cg01.agf").read_bytes() == p1
        assert (dest / "bgm01.wav").read_bytes() == p2
        assert (dest / "main.scr").read_bytes() == p3

    def test_s3in_raw_open_list_read(self, tmp_path: Path) -> None:
        p1 = b"RAW_S3IN_ENTRY_ALPHA"
        p2 = b"RAW_S3IN_ENTRY_BETA!"
        alf_path = tmp_path / "voice.alf"
        alf_path.write_bytes(p1 + p2)

        table = _build_sysini(
            ["voice.alf"],
            [
                ("v01.wav", 0, 0, 0, len(p1)),
                ("v02.aog", 0, 1, len(p1), len(p2)),
            ],
        )
        (tmp_path / "sys3ini.bin").write_bytes(_build_index(b"S3IN", table))

        arc = garex.open_archive(alf_path, backend="native")
        assert arc.format == "ALF"
        entries = arc.entries()
        assert len(entries) == 2
        assert arc.read("v01.wav") == p1
        assert arc.read("v02.aog") == p2

    def test_s4ac_and_aai_companion(self, tmp_path: Path) -> None:
        payload = b"APPEND_S4AC_PAYLOAD_DATA"
        alf_path = tmp_path / "append01.alf"
        alf_path.write_bytes(payload)

        table = _build_sysini(["append01.alf"], [("app.scr", 0, 0, 0, len(payload))])
        (tmp_path / "append01.AAI").write_bytes(_build_index(b"S4AC", table))

        arc = garex.open_archive(alf_path, backend="native")
        assert arc.format == "ALF"
        assert arc.read("app.scr") == payload

    def test_s3ic_lzss_companion(self, tmp_path: Path) -> None:
        payload = b"S3IC_LZSS_PAYLOAD_DATA"
        alf_path = tmp_path / "s3data.alf"
        alf_path.write_bytes(payload)

        table = _build_sysini(["s3data.alf"], [("map.bin", 0, 0, 0, len(payload))])
        (tmp_path / "sys3ini.bin").write_bytes(_build_index(b"S3IC", table))

        arc = garex.open_archive(alf_path, backend="native")
        assert arc.format == "ALF"
        assert arc.read("map.bin") == payload

    @pytest.mark.bridge
    def test_synthetic_s4ic_bridge_differential(self, tmp_path: Path) -> None:
        p1 = b"BRIDGE_DIFF_ONE_" * 4
        p2 = b"BRIDGE_DIFF_TWO_" * 6
        alf_path = tmp_path / "diff_test.alf"
        alf_path.write_bytes(p1 + p2)

        table = _build_sysini(
            ["diff_test.alf"],
            [
                ("one.scr", 0, 0, 0, len(p1)),
                ("two.wav", 0, 1, len(p1), len(p2)),
            ],
        )
        (tmp_path / "sys4ini.bin").write_bytes(_build_index(b"S4IC", table))

        arc_native = garex.open_archive(alf_path, backend="native")
        try:
            arc_bridge = garex.open_archive(alf_path, backend="bridge")
        except Exception as exc:
            pytest.skip(f"GARbro bridge unavailable: {exc}")

        native_entries = {e.name: e for e in arc_native.entries()}
        bridge_entries = {e.name: e for e in arc_bridge.entries()}
        assert set(native_entries.keys()) == set(bridge_entries.keys())

        for name in native_entries:
            nb = arc_native.read(name)
            bb = arc_bridge.read(name)
            assert hashlib.sha256(nb).hexdigest() == hashlib.sha256(bb).hexdigest()
