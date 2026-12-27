"""Integration and unit tests for pure-Python Kogado (ARC/KOGADO, .arc) decoder.

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Kogado/ArcARC.cs
"""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE, BinaryReader
from garex.errors import CorruptArchiveError

_SIGNATURE = 0xA8BCADBE  # 'ARCW' ^ 0xFFFFFFFF


def _xor_ff(data: bytes) -> bytes:
    """XOR every byte with 0xFF."""
    return bytes(b ^ 0xFF for b in data)


def _lzss_compress_simple(data: bytes) -> bytes:
    """Simple Okumura 1989 LZSS encoder (0x1000 ring, init 0xFEE, fill 0) for tests."""
    frame_size = 0x1000
    frame_mask = frame_size - 1
    frame = bytearray(frame_size)
    frame_pos = 0xFEE

    out = bytearray()
    pos = 0
    n = len(data)
    while pos < n:
        ctl_idx = len(out)
        out.append(0)
        ctl = 0
        for bit_idx in range(8):
            if pos >= n:
                break
            best_len = 0
            best_off = 0
            max_match = min(18, n - pos)
            if max_match >= 3:
                for back in range(1, min(frame_size, 256) + 1):
                    start = (frame_pos - back) & frame_mask
                    match_len = 0
                    while match_len < max_match:
                        if frame[(start + match_len) & frame_mask] == data[pos + match_len]:
                            match_len += 1
                        else:
                            break
                    if match_len > best_len:
                        best_len = match_len
                        best_off = start
                        if best_len == max_match:
                            break
            if best_len >= 3:
                lo = best_off & 0xFF
                hi = ((best_off >> 4) & 0xF0) | ((best_len - 3) & 0x0F)
                out.append(lo)
                out.append(hi)
                for _ in range(best_len):
                    frame[frame_pos] = data[pos]
                    frame_pos = (frame_pos + 1) & frame_mask
                    pos += 1
            else:
                b = data[pos]
                ctl |= 1 << bit_idx
                out.append(b)
                frame[frame_pos] = b
                frame_pos = (frame_pos + 1) & frame_mask
                pos += 1
        out[ctl_idx] = ctl
    return bytes(out)


def _pack_chunk(raw_data: bytes, chunk_type: int = 0) -> bytes:
    """Compress with LZSS, XOR with 0xFF, and wrap in a 12-byte chunk header."""
    body = _xor_ff(_lzss_compress_simple(raw_data))
    size = 12 + len(body)
    return struct.pack("<iii", size, chunk_type, len(raw_data)) + body


def _build_kogado_archive(
    generic_entries: list[tuple[str, bytes]] | None = None,
    dds_entries: list[tuple[str, bytes, int, int, int]] | None = None,
    ova_entries: list[tuple[str, bytes, bytes]] | None = None,
) -> bytes:
    """Build a synthetic Kogado .arc archive matching ArcARC.cs layout.

    - generic_entries: list of (name, plaintext_payload)
    - dds_entries: list of (name, plaintext_payload, flags, width, height)
    - ova_entries: list of (name, header_bytes, body_bytes_after_header)
    """
    generic_entries = generic_entries or []
    dds_entries = dds_entries or []
    ova_entries = ova_entries or []

    filenames = bytearray()

    def add_name(name: str) -> int:
        off = len(filenames)
        filenames.extend(name.encode("utf-16-le") + b"\x00\x00")
        return off

    payload = bytearray()
    sections: list[bytes] = []

    if generic_entries:
        name_offsets = bytearray()
        layout = bytearray()
        for name, data in generic_entries:
            name_offsets.extend(struct.pack("<i", add_name(name)))
            stored = _xor_ff(_lzss_compress_simple(data))
            off = len(payload)
            payload.extend(stored)
            layout.extend(struct.pack("<IIII", off, len(stored), 0, len(data)))
        body = bytes(name_offsets) + bytes(layout)
        sec_hdr = b"SCR\x00" + struct.pack("<iii", 0, len(generic_entries), len(body))
        sections.append(sec_hdr + body)

    if dds_entries:
        name_offsets = bytearray()
        headers = bytearray()
        layout = bytearray()
        headers.extend(struct.pack("<i", len(dds_entries)))
        for idx, (name, data, flags, width, height) in enumerate(dds_entries):
            name_offsets.extend(struct.pack("<i", add_name(name)))
            headers.extend(struct.pack("<III", flags, width, height))
            stored = _xor_ff(_lzss_compress_simple(data))
            off = len(payload)
            payload.extend(stored)
            layout.extend(struct.pack("<IIIIi", off, len(stored), 0, len(data), idx))
        body = bytes(name_offsets) + bytes(headers) + bytes(layout)
        sec_hdr = b"DDS\x00" + struct.pack("<iii", 0, len(dds_entries), len(body))
        sections.append(sec_hdr + body)

    if ova_entries:
        name_offsets = bytearray()
        headers = bytearray()
        layout = bytearray()
        headers.extend(struct.pack("<ii", 0, len(ova_entries)))
        for idx, (name, ova_hdr, ova_body) in enumerate(ova_entries):
            name_offsets.extend(struct.pack("<i", add_name(name)))
            headers.extend(struct.pack("<iii", 0, 0, len(ova_hdr)) + ova_hdr)
            stored = _xor_ff(ova_body)
            off = len(payload)
            payload.extend(stored)
            unpacked_size = len(ova_hdr) + len(ova_body)
            layout.extend(struct.pack("<IIi", off, unpacked_size, idx))
        body = bytes(name_offsets) + bytes(headers) + bytes(layout)
        sec_hdr = b"OVA\x00" + struct.pack("<iii", 0, len(ova_entries), len(body))
        sections.append(sec_hdr + body)

    index_raw = struct.pack("<i", len(sections)) + b"".join(sections)
    if not filenames:
        filenames.extend(b"\x00\x00")

    fn_chunk = _pack_chunk(bytes(filenames))
    idx_chunk = _pack_chunk(index_raw)
    base_offset = 0x10 + len(fn_chunk) + len(idx_chunk)
    header = struct.pack("<IIII", _SIGNATURE, 0, 0, base_offset)
    return header + fn_chunk + idx_chunk + bytes(payload)


def _build_with_raw_index(filenames: bytes, index_raw: bytes, payload: bytes = b"") -> bytes:
    fn_chunk = _pack_chunk(filenames)
    idx_chunk = _pack_chunk(index_raw)
    base_offset = 0x10 + len(fn_chunk) + len(idx_chunk)
    header = struct.pack("<IIII", _SIGNATURE, 0, 0, base_offset)
    return header + fn_chunk + idx_chunk + payload


class TestNativeKogado:
    """Test suite for pure-Python ARC/KOGADO native format handler."""

    def test_format_registered_and_aliases(self):
        fmt = get_native_format("ARC/KOGADO")
        assert fmt is not None
        assert fmt.tag == "ARC/KOGADO"
        assert get_native_format("KOGADO") is fmt

    def test_probe_rejects_invalid_and_random(self):
        fmt = get_native_format("ARC/KOGADO")
        assert fmt is not None

        assert fmt.probe(BinaryReader(b"", name="empty.arc")) is False
        assert fmt.probe(BinaryReader(b"\xbe\xad\xbc\xa8", name="short.arc")) is False
        assert fmt.probe(BinaryReader(bytes(range(256)), name="noise.arc")) is False

        # Wrong magic even with valid structure length
        bad_magic = struct.pack("<IIII", 0x12345678, 0, 0, 0x40) + b"\x00" * 64
        assert fmt.probe(BinaryReader(bad_magic, name="bad_magic.arc")) is False

        # Valid magic but truncated first chunk
        trunc_chunk = struct.pack("<IIII", _SIGNATURE, 0, 0, 0x40) + struct.pack("<iii", 9999, 0, 16) + b"\xff" * 8
        assert fmt.probe(BinaryReader(trunc_chunk, name="trunc.arc")) is False

        # Valid synthetic archive probes True
        valid = _build_kogado_archive(generic_entries=[("test.txt", b"hello kogado")])
        assert fmt.probe(BinaryReader(valid, name="valid.arc")) is True

    def test_open_list_read_all_section_types(self, tmp_path: Path):
        script_data = b"Kogado script content line 1\n" * 12
        jp_data = b"Japanese path payload " * 8
        dds_pixels = bytes([0x10, 0x20, 0x30, 0xFF]) * 16  # 4x4 BGRA
        ova_header = b"OggS\x00\x02\x00\x00"
        ova_body = b"vorbis_audio_payload_12345"

        arc_bytes = _build_kogado_archive(
            generic_entries=[
                ("script/main.txt", script_data),
                ("画像/テスト.bin", jp_data),
            ],
            dds_entries=[
                ("cg/hero.dds", dds_pixels, 0x41, 4, 4),
            ],
            ova_entries=[
                ("voice/line01.ova", ova_header, ova_body),
            ],
        )
        arc_path = tmp_path / "data.arc"
        arc_path.write_bytes(arc_bytes)

        arc = garex.open_archive(arc_path, backend="native")
        assert arc.info.format == "ARC/KOGADO"
        entries = arc.entries()
        assert len(entries) == 4

        by_name = {e.name: e for e in entries}
        assert by_name["script/main.txt"].size == len(script_data)
        assert by_name["画像/テスト.bin"].size == len(jp_data)
        assert by_name["cg/hero.dds"].size == len(dds_pixels)
        assert by_name["voice/line01.ova"].size == len(ova_header) + len(ova_body)

        out_dir = tmp_path / "extracted"
        arc.extract_all(out_dir)

        assert (out_dir / "script" / "main.txt").read_bytes() == script_data
        assert (out_dir / "画像" / "テスト.bin").read_bytes() == jp_data
        assert (out_dir / "cg" / "hero.dds").read_bytes() == dds_pixels
        assert (out_dir / "voice" / "line01.ova").read_bytes() == ova_header + ova_body

    def test_corrupt_archives_raise_error(self, tmp_path: Path):
        fmt = get_native_format("ARC/KOGADO")
        assert fmt is not None

        # 1. Bad signature
        bad_sig = tmp_path / "bad_sig.arc"
        bad_sig.write_bytes(b"NOPE" + b"\x00" * 64)
        with BinaryReader.open_file(bad_sig) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_sig)

        # 2. Chunk unpacked_size exceeds decompression bomb limit
        bomb_chunk = tmp_path / "bomb_chunk.arc"
        bomb_header = struct.pack("<IIII", _SIGNATURE, 0, 0, 0x40)
        bomb_header += struct.pack("<iii", 16, 0, DEFAULT_MAX_DECOMPRESS_SIZE + 1) + b"\xff\xff\xff\xff"
        bomb_chunk.write_bytes(bomb_header)
        with BinaryReader.open_file(bomb_chunk) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bomb_chunk)

        # 3. Negative section count
        neg_sec = tmp_path / "neg_sec.arc"
        neg_sec.write_bytes(_build_with_raw_index(b"\x00\x00", struct.pack("<i", -1)))
        with BinaryReader.open_file(neg_sec) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, neg_sec)

        # 4. Section extends beyond index buffer
        bad_sec_size = tmp_path / "bad_sec_size.arc"
        idx = struct.pack("<i", 1) + b"SCR\x00" + struct.pack("<iii", 0, 1, 9999)
        bad_sec_size.write_bytes(_build_with_raw_index(b"a\x00\x00\x00", idx))
        with BinaryReader.open_file(bad_sec_size) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_sec_size)

        # 5. Entry offset/size out of bounds
        oob = tmp_path / "oob.arc"
        fn = "a.bin".encode("utf-16-le") + b"\x00\x00"
        body = struct.pack("<i", 0) + struct.pack("<IIII", 0, 500, 0, 10)
        idx = struct.pack("<i", 1) + b"SCR\x00" + struct.pack("<iii", 0, 1, len(body)) + body
        oob.write_bytes(_build_with_raw_index(fn, idx, b"\xff" * 4))
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # 6. Entry unpacked_size exceeds decompression bomb cap
        bomb_entry = tmp_path / "bomb_entry.arc"
        body = struct.pack("<i", 0) + struct.pack("<IIII", 0, 4, 0, DEFAULT_MAX_DECOMPRESS_SIZE + 1)
        idx = struct.pack("<i", 1) + b"SCR\x00" + struct.pack("<iii", 0, 1, len(body)) + body
        bomb_entry.write_bytes(_build_with_raw_index(fn, idx, b"\xff" * 4))
        with BinaryReader.open_file(bomb_entry) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bomb_entry)

        # 7. Filename offset out of bounds
        bad_name = tmp_path / "bad_name.arc"
        body = struct.pack("<i", 999) + struct.pack("<IIII", 0, 4, 0, 4)
        idx = struct.pack("<i", 1) + b"SCR\x00" + struct.pack("<iii", 0, 1, len(body)) + body
        bad_name.write_bytes(_build_with_raw_index(fn, idx, b"\xff" * 4))
        with BinaryReader.open_file(bad_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_name)

        # 8. Invalid DDS header_id
        bad_dds = tmp_path / "bad_dds.arc"
        dds_body = struct.pack("<i", 0) + struct.pack("<i", 0) + struct.pack("<IIIIi", 0, 4, 4, 4, 0)
        dds_idx = struct.pack("<i", 1) + b"DDS\x00" + struct.pack("<iii", 0, 1, len(dds_body)) + dds_body
        bad_dds.write_bytes(_build_with_raw_index(fn, dds_idx, b"\xff" * 4))
        with BinaryReader.open_file(bad_dds) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_dds)

        # 9. OVA unpacked_size smaller than header length
        bad_ova = tmp_path / "bad_ova.arc"
        ova_hdr = b"HEADER1234"
        ova_body = (
            struct.pack("<i", 0)
            + struct.pack("<ii", 0, 1)
            + struct.pack("<iii", 0, 0, len(ova_hdr))
            + ova_hdr
            + struct.pack("<IIi", 0, 2, 0)
        )
        ova_idx = struct.pack("<i", 1) + b"OVA\x00" + struct.pack("<iii", 0, 1, len(ova_body)) + ova_body
        bad_ova.write_bytes(_build_with_raw_index(fn, ova_idx, b"\xff" * 4))
        with BinaryReader.open_file(bad_ova) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_ova)

    @pytest.mark.bridge
    def test_synthetic_differential_against_bridge(self, tmp_path: Path):
        script_data = b"KOGADO_BRIDGE_DIFF_" * 20
        dds_data = bytes([0xAA, 0xBB, 0xCC, 0xFF]) * 8
        ova_hdr = b"OggS\x00\x02"
        ova_body = b"audio_stream_payload"

        arc_path = tmp_path / "diff.arc"
        arc_path.write_bytes(
            _build_kogado_archive(
                generic_entries=[("a.txt", script_data)],
                dds_entries=[("b.dds", dds_data, 0x41, 4, 2)],
                ova_entries=[("c.ova", ova_hdr, ova_body)],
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
            assert (out_native / entry.name).read_bytes() == (out_bridge / entry.name).read_bytes()
