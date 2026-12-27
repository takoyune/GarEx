"""Integration and differential tests for pure-Python Will Co. v2 (ARC/WillV2, .arc/.ar2).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Will/ArcPulltop.cs
"""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError


def _rol2(data: bytes) -> bytes:
    return bytes((((b << 2) & 0xFF) | (b >> 6)) for b in data)


def _ror2(data: bytes) -> bytes:
    return bytes(((b >> 2) | ((b << 6) & 0xFF)) for b in data)


def _build_will_v2_archive(entries: list[tuple[str, bytes]], *, encrypt_scripts: bool = True) -> bytes:
    """Build a synthetic ARC/WillV2 archive in memory."""
    encoded_names = [name.encode("utf-16-le") + b"\x00\x00" for name, _ in entries]
    index_size = sum(8 + len(n) for n in encoded_names)

    index_buf = bytearray()
    payload_buf = bytearray()
    cur_offset = 0

    for (name, raw_data), enc_name in zip(entries, encoded_names, strict=True):
        if encrypt_scripts and name.lower().endswith((".ws2", ".json")):
            stored = _rol2(raw_data)
        else:
            stored = raw_data
        index_buf.extend(struct.pack("<II", len(stored), cur_offset))
        index_buf.extend(enc_name)
        payload_buf.extend(stored)
        cur_offset += len(stored)

    header = struct.pack("<II", len(entries), index_size)
    return header + bytes(index_buf) + bytes(payload_buf)


def _encode_psp_literals(raw: bytes) -> bytes:
    """Encode raw bytes using valid PSP LZSS literal chunks (for deterministic unit tests)."""
    out = bytearray(struct.pack("<I", len(raw)))
    pos = 0
    while pos < len(raw):
        chunk = raw[pos : pos + 8]
        ctl = (1 << len(chunk)) - 1
        out.append(ctl)
        out.extend(chunk)
        pos += len(chunk)
    return bytes(out)


def _build_psp_with_backref() -> tuple[bytes, bytes]:
    """Build a PSP stream that exercises both literal bytes and ring-buffer backreferences."""
    # Emit 4 literal bytes: b"ABCD" at frame positions 1, 2, 3, 4
    # Then emit a backreference: offset=1, count=4 (lo nibble = count - 2 = 2) -> repeats b"ABCD"
    # Total unpacked = 8 bytes: b"ABCDABCD"
    expected = b"ABCDABCD"
    ctl = 0b00001111  # bits 0..3 literals, bit 4 backref
    offset = 1
    count_code = 4 - 2
    hi = (offset >> 4) & 0xFF
    lo = ((offset & 0x0F) << 4) | (count_code & 0x0F)
    stream = struct.pack("<I", len(expected)) + bytes([ctl]) + b"ABCD" + bytes([hi, lo])
    return stream, expected


class TestNativeWillV2:
    """Test suite for pure-Python ARC/WillV2 native format handler."""

    def test_format_registered_and_aliases(self):
        fmt = get_native_format("ARC/WillV2")
        assert fmt is not None
        assert fmt.tag == "ARC/WillV2"
        assert fmt.can_write is True
        assert get_native_format("WILLV2") is fmt
        assert get_native_format("ADVHD") is fmt
        assert get_native_format("RIO") is fmt

    def test_probe_rejects_invalid_and_random_bytes(self):
        fmt = get_native_format("ARC/WillV2")
        assert fmt is not None

        assert fmt.probe(BinaryReader(b"", name="empty.arc")) is False
        assert fmt.probe(BinaryReader(b"\x01\x00\x00\x00", name="short.arc")) is False
        assert fmt.probe(BinaryReader(struct.pack("<II", 0, 0) + b"\x00" * 32, name="zero.arc")) is False
        assert fmt.probe(BinaryReader(struct.pack("<iI", -1, 16) + b"\x00" * 32, name="neg.arc")) is False
        assert fmt.probe(BinaryReader(struct.pack("<II", 1, 0) + b"\x00" * 32, name="zidx.arc")) is False
        assert fmt.probe(BinaryReader(struct.pack("<II", 1, 0xFFFFFFF8) + b"\x00" * 32, name="wrap.arc")) is False
        assert fmt.probe(BinaryReader(bytes(range(256)) * 2, name="noise.arc")) is False

        # Trailing garbage inside index (index_offset != base_offset) must fail probe
        enc_name = "a.bin".encode("utf-16-le") + b"\x00\x00"
        index_size = 8 + len(enc_name) + 4  # 4 extra unused bytes
        bad_trailing = (
            struct.pack("<II", 1, index_size)
            + struct.pack("<II", 4, 0)
            + enc_name
            + b"\x00" * 4
            + b"DATA"
        )
        assert fmt.probe(BinaryReader(bad_trailing, name="trailing.arc")) is False

    def test_no_collision_with_will_v1(self, tmp_path: Path):
        """Ensure ARC/Will (v1) and ARC/WillV2 probes do not collide."""
        fmt_v1 = get_native_format("ARC/Will")
        fmt_v2 = get_native_format("ARC/WillV2")
        assert fmt_v1 is not None
        assert fmt_v2 is not None

        # Create a valid ARC/Will v1 archive
        src_dir = tmp_path / "v1_src"
        src_dir.mkdir()
        (src_dir / "scn01.wsc").write_bytes(b"Will v1 script payload")
        (src_dir / "bgm01.ogg").write_bytes(b"OggS\x00\x02dummy v1 ogg")
        v1_arc = tmp_path / "v1.arc"
        garex.create_archive(
            v1_arc,
            ["scn01.wsc", "bgm01.ogg"],
            base_dir=src_dir,
            format="ARC/Will",
            backend="native",
        )

        with BinaryReader.open_file(v1_arc) as reader:
            assert fmt_v1.probe(reader) is True
            assert fmt_v2.probe(reader) is False

        # Valid ARC/WillV2 archive must NOT match ARC/Will v1
        v2_bytes = _build_will_v2_archive(
            [
                ("start.ws2", b"Will v2 script payload"),
                ("bgm01.ogg", b"OggS\x00\x02dummy v2 ogg"),
            ]
        )
        v2_arc = tmp_path / "Rio.arc"
        v2_arc.write_bytes(v2_bytes)
        with BinaryReader.open_file(v2_arc) as reader:
            assert fmt_v2.probe(reader) is True
            assert fmt_v1.probe(reader) is False

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path):
        fmt = get_native_format("ARC/WillV2")
        assert fmt is not None

        # 1. Zero count
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(BinaryReader(struct.pack("<II", 0, 16) + b"\x00" * 32, name="a.arc"), tmp_path / "a.arc")

        # 2. index_size + 8 >= file_size (no payload bytes)
        enc = "a.bin".encode("utf-16-le") + b"\x00\x00"
        idx_size = 8 + len(enc)
        no_payload = struct.pack("<II", 1, idx_size) + struct.pack("<II", 0, 0) + enc
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(BinaryReader(no_payload, name="b.arc"), tmp_path / "b.arc")

        # 3. Unterminated UTF-16LE name
        unterm = struct.pack("<II", 1, 12) + struct.pack("<II", 4, 0) + "ab".encode("utf-16-le") + b"DATA"
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(BinaryReader(unterm, name="c.arc"), tmp_path / "c.arc")

        # 4. Empty filename
        empty_name = struct.pack("<II", 1, 10) + struct.pack("<II", 4, 0) + b"\x00\x00" + b"DATA"
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(BinaryReader(empty_name, name="d.arc"), tmp_path / "d.arc")

        # 5. Entry extends beyond EOF
        oob = struct.pack("<II", 1, idx_size) + struct.pack("<II", 100, 0) + enc + b"DATA"
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(BinaryReader(oob, name="e.arc"), tmp_path / "e.arc")

        # 6. index_offset != base_offset (trailing unused index bytes)
        trailing = struct.pack("<II", 1, idx_size + 2) + struct.pack("<II", 4, 0) + enc + b"\x00\x00DATA"
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(BinaryReader(trailing, name="f.arc"), tmp_path / "f.arc")

    def test_synthetic_create_open_list_read_roundtrip(self, tmp_path: Path):
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        ws2_data = b"AdvHD WS2 scenario script content \x01\x02\xfe\xff"
        json_data = b'{"title": "WillV2 test", "count": 42}'
        ogg_data = b"OggS\x00\x02\x00\x00\x00\x00\x00\x00\x00\x00audio_stream"
        jp_name = "シナリオ_第一章.ws2"
        jp_ws2_data = "日本語シナリオテスト".encode("utf-8")

        files = ["start.ws2", "config.json", "bgm01.ogg", jp_name]
        (src_dir / "start.ws2").write_bytes(ws2_data)
        (src_dir / "config.json").write_bytes(json_data)
        (src_dir / "bgm01.ogg").write_bytes(ogg_data)
        (src_dir / jp_name).write_bytes(jp_ws2_data)

        arc_path = tmp_path / "Rio.arc"
        garex.create_archive(
            arc_path,
            files,
            base_dir=src_dir,
            format="ARC/WillV2",
            backend="native",
        )
        assert arc_path.is_file()

        fmt = get_native_format("ARC/WillV2")
        assert fmt is not None
        with BinaryReader.open_file(arc_path) as reader:
            assert fmt.probe(reader) is True

        arc = garex.open_archive(arc_path, backend="native")
        assert arc.info.format == "ARC/WillV2"
        entries = arc.entries()
        assert len(entries) == 4
        by_name = {e.name: e for e in entries}
        assert set(by_name) == set(files)
        assert by_name["start.ws2"].type == "script"
        assert by_name["config.json"].type == "script"
        assert by_name["bgm01.ogg"].type == "audio"
        assert by_name[jp_name].type == "script"

        out_dir = tmp_path / "out"
        arc.extract_all(out_dir)
        assert (out_dir / "start.ws2").read_bytes() == ws2_data
        assert (out_dir / "config.json").read_bytes() == json_data
        assert (out_dir / "bgm01.ogg").read_bytes() == ogg_data
        assert (out_dir / jp_name).read_bytes() == jp_ws2_data

    def test_model_archive_skips_script_rotation_and_psp_decompresses(self, tmp_path: Path):
        raw_json = b'{"model": true}'
        psp_stream, psp_expected = _build_psp_with_backref()

        arc_bytes = _build_will_v2_archive(
            [
                ("meta.json", raw_json),
                ("sprite.psp", psp_stream),
                ("lit.PSP", _encode_psp_literals(b"HELLO_WORLD!")),
            ],
            encrypt_scripts=False,
        )
        model_arc = tmp_path / "Model01.arc"
        model_arc.write_bytes(arc_bytes)

        arc = garex.open_archive(model_arc, backend="native")
        out_dir = tmp_path / "out_model"
        arc.extract_all(out_dir)
        # In archives whose filename contains "Model", script files are NOT rotated.
        assert (out_dir / "meta.json").read_bytes() == raw_json
        assert (out_dir / "sprite.psp").read_bytes() == psp_expected
        assert (out_dir / "lit.PSP").read_bytes() == b"HELLO_WORLD!"

    @pytest.mark.bridge
    def test_differential_sha256_against_bridge(self, tmp_path: Path):
        psp_stream, _ = _build_psp_with_backref()
        arc_path = tmp_path / "Rio.arc"
        arc_path.write_bytes(
            _build_will_v2_archive(
                [
                    ("start.ws2", b"WS2 bridge differential payload \x00\x55\xaa\xff"),
                    ("meta.json", b'{"format": "ARC/WillV2", "ok": true}'),
                    ("voice01.ogg", b"OggS\x00\x02bridge_ogg_data"),
                    ("テスト.ws2", "日本語差分検証".encode("utf-8")),
                    ("anim.psp", psp_stream),
                ]
            )
        )

        arc_native = garex.open_archive(arc_path, backend="native")
        arc_bridge = garex.open_archive(arc_path, backend="bridge")

        native_entries = arc_native.entries()
        bridge_entries = arc_bridge.entries()
        assert len(native_entries) == len(bridge_entries)

        out_native = tmp_path / "out_native"
        out_bridge = tmp_path / "out_bridge"
        arc_native.extract_all(out_native)
        arc_bridge.extract_all(out_bridge)

        for entry in native_entries:
            h_native = hashlib.sha256((out_native / entry.name).read_bytes()).hexdigest()
            h_bridge = hashlib.sha256((out_bridge / entry.name).read_bytes()).hexdigest()
            assert h_native == h_bridge, f"SHA-256 mismatch for {entry.name}"
