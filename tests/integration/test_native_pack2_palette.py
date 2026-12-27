"""Integration and unit tests for pure-Python PACK2/Palette archive decoder & creator."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.pack2_palette import Pack2PaletteFormat
from garex.errors import CorruptArchiveError
from garex.models import Entry

_MAGIC = b"\x05PACK2"


def _xor_ff(data: bytes) -> bytes:
    return bytes(b ^ 0xFF for b in data)


def _build_pack2(entries: list[tuple[str, bytes]], encoding: str = "cp932") -> bytes:
    """Helper to construct a synthetic PACK2/Palette archive."""
    encoded_names = [name.encode(encoding) for name, _ in entries]
    for raw_name in encoded_names:
        assert 1 <= len(raw_name) <= 0xFF

    index_size = sum(1 + len(raw_name) + 8 for raw_name in encoded_names)
    data_start = 10 + index_size

    buf = bytearray(data_start)
    struct.pack_into("<6si", buf, 0, _MAGIC, len(entries))

    cur = 10
    for raw_name, (_, data) in zip(encoded_names, entries, strict=True):
        offset = len(buf)
        size = len(data)
        buf.extend(data)

        buf[cur] = len(raw_name)
        cur += 1
        xored = _xor_ff(raw_name)
        buf[cur : cur + len(xored)] = xored
        cur += len(xored)
        struct.pack_into("<II", buf, cur, offset, size)
        cur += 8

    return bytes(buf)


class TestNativePack2Palette:
    """Test suite for Palette PACK2 archive native format."""

    def test_registered_with_aliases(self) -> None:
        fmt_primary = get_native_format("PACK2/Palette")
        fmt_alias_1 = get_native_format("PALETTE/PACK2")
        fmt_alias_2 = get_native_format("PACK2")
        assert isinstance(fmt_primary, Pack2PaletteFormat)
        assert fmt_alias_1 is fmt_primary
        assert fmt_alias_2 is fmt_primary
        assert fmt_primary.can_write is True
        assert fmt_primary.extensions == ("pak",)

    def test_probe_valid_and_invalid(self, tmp_path: Path) -> None:
        fmt = Pack2PaletteFormat()

        valid = tmp_path / "valid.pak"
        valid.write_bytes(_build_pack2([("bg/a.png", b"hello")]))
        with BinaryReader.open_file(valid) as reader:
            assert fmt.probe(reader) is True

        # Wrong magic
        bad_magic = tmp_path / "bad_magic.pak"
        bad_magic.write_bytes(b"\x05PACK3" + struct.pack("<i", 1) + b"\x00" * 32)
        with BinaryReader.open_file(bad_magic) as reader:
            assert fmt.probe(reader) is False

        # Truncated header
        short = tmp_path / "short.pak"
        short.write_bytes(b"\x05PACK2\x01\x00")
        with BinaryReader.open_file(short) as reader:
            assert fmt.probe(reader) is False

        # Zero count
        zero_count = tmp_path / "zero.pak"
        zero_count.write_bytes(struct.pack("<6si", _MAGIC, 0))
        with BinaryReader.open_file(zero_count) as reader:
            assert fmt.probe(reader) is False

        # Negative count
        neg_count = tmp_path / "neg.pak"
        neg_count.write_bytes(struct.pack("<6si", _MAGIC, -5))
        with BinaryReader.open_file(neg_count) as reader:
            assert fmt.probe(reader) is False

        # Count exceeds possible index size in file
        huge_count = tmp_path / "huge.pak"
        huge_count.write_bytes(struct.pack("<6si", _MAGIC, 100) + b"\x00" * 20)
        with BinaryReader.open_file(huge_count) as reader:
            assert fmt.probe(reader) is False

        # Empty first entry name (length = 0)
        empty_len = tmp_path / "empty_len.pak"
        empty_len.write_bytes(
            struct.pack("<6si", _MAGIC, 1) + b"\x00" + struct.pack("<II", 19, 4) + b"abcd"
        )
        with BinaryReader.open_file(empty_len) as reader:
            assert fmt.probe(reader) is False

        # Truncated first entry name
        trunc_name = tmp_path / "trunc_name.pak"
        trunc_name.write_bytes(struct.pack("<6si", _MAGIC, 1) + b"\x10" + b"abc")
        with BinaryReader.open_file(trunc_name) as reader:
            assert fmt.probe(reader) is False

        # Whitespace-only first entry name
        ws_name = _xor_ff(b"   ")
        ws_path = tmp_path / "ws.pak"
        ws_path.write_bytes(
            struct.pack("<6si", _MAGIC, 1)
            + bytes([len(ws_name)])
            + ws_name
            + struct.pack("<II", 10 + 1 + len(ws_name) + 8, 4)
            + b"data"
        )
        with BinaryReader.open_file(ws_path) as reader:
            assert fmt.probe(reader) is False

        # First entry offset overlaps index/header
        good_name = _xor_ff(b"a.bin")
        overlap = tmp_path / "overlap.pak"
        overlap.write_bytes(
            struct.pack("<6si", _MAGIC, 1)
            + bytes([len(good_name)])
            + good_name
            + struct.pack("<II", 8, 4)
            + b"data"
        )
        with BinaryReader.open_file(overlap) as reader:
            assert fmt.probe(reader) is False

        # First entry payload extends past file end
        oob = tmp_path / "oob.pak"
        oob.write_bytes(
            struct.pack("<6si", _MAGIC, 1)
            + bytes([len(good_name)])
            + good_name
            + struct.pack("<II", 10 + 1 + len(good_name) + 8, 100)
            + b"data"
        )
        with BinaryReader.open_file(oob) as reader:
            assert fmt.probe(reader) is False

    def test_synthetic_open_list_read(self, tmp_path: Path) -> None:
        pga_data = b"PGA\x00" + bytes(range(32))
        ogg_data = b"OggS" + b"\x00" * 24
        wav_data = b"RIFF" + b"\x00" * 20
        jp_name = "背景/空.png"
        png_data = b"\x89PNG\r\n\x1a\n" + b"\x55" * 16

        arc_path = tmp_path / "data.pak"
        arc_path.write_bytes(
            _build_pack2(
                [
                    ("bg/title.pga", pga_data),
                    ("voice/ja.ogg", ogg_data),
                    ("se/click.wav", wav_data),
                    ("empty.bin", b""),
                    (jp_name, png_data),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "PACK2/Palette"
            assert len(arc) == 5
            entries = arc.entries()
            assert [e.name for e in entries] == [
                "bg/title.pga",
                "voice/ja.ogg",
                "se/click.wav",
                "empty.bin",
                jp_name,
            ]
            assert [e.type for e in entries] == [
                "image",
                "audio",
                "audio",
                "unknown",
                "image",
            ]
            assert arc.read("bg/title.pga") == pga_data
            assert arc.read("voice/ja.ogg") == ogg_data
            assert arc.read("se/click.wav") == wav_data
            assert arc.read("empty.bin") == b""
            assert arc.read(jp_name) == png_data

    def test_create_and_read_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        (src_dir / "bg").mkdir(parents=True)
        (src_dir / "se").mkdir(parents=True)

        a_data = b"Alpha payload 12345"
        b_data = b"Beta binary \x00\x01\x02\x03\xfe\xff"
        (src_dir / "bg" / "alpha.png").write_bytes(a_data)
        (src_dir / "se" / "beta.wav").write_bytes(b_data)

        arc_path = tmp_path / "created.pak"
        with garex.create_archive(
            arc_path,
            ["bg/alpha.png", "se/beta.wav"],
            base_dir=src_dir,
            format="PACK2",
            backend="native",
        ) as created:
            assert created.format == "PACK2/Palette"
            assert len(created) == 2

        raw = arc_path.read_bytes()
        assert raw[:6] == _MAGIC
        assert struct.unpack_from("<i", raw, 6)[0] == 2
        # Verify first entry name is XOR 0xFF encoded
        first_len = raw[10]
        assert _xor_ff(raw[11 : 11 + first_len]) == b"bg/alpha.png"

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "PACK2/Palette"
            assert arc.read("bg/alpha.png") == a_data
            assert arc.read("se/beta.wav") == b_data

    def test_create_rejects_invalid_inputs(self, tmp_path: Path) -> None:
        fmt = Pack2PaletteFormat()
        out_path = tmp_path / "out.pak"

        with pytest.raises(ValueError):
            with out_path.open("wb") as f:
                fmt.create(f, [], base_dir=tmp_path)

        with pytest.raises(ValueError):
            with out_path.open("wb") as f:
                fmt.create(f, ["   "], base_dir=tmp_path)

        long_name = "a" * 252 + ".txt"  # 256 bytes > 255
        with pytest.raises(ValueError):
            with out_path.open("wb") as f:
                fmt.create(f, [long_name], base_dir=tmp_path)

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = Pack2PaletteFormat()

        # Truncated header
        trunc_hdr = tmp_path / "trunc_hdr.pak"
        trunc_hdr.write_bytes(b"\x05PACK2")
        with BinaryReader.open_file(trunc_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_hdr)

        # Invalid magic
        bad_magic = tmp_path / "bad_magic.pak"
        bad_magic.write_bytes(struct.pack("<6si", b"NOPE12", 1) + b"\x00" * 16)
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Negative count
        neg_count = tmp_path / "neg_count.pak"
        neg_count.write_bytes(struct.pack("<6si", _MAGIC, -1))
        with BinaryReader.open_file(neg_count) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, neg_count)

        # Zero count
        zero_count = tmp_path / "zero_count.pak"
        zero_count.write_bytes(struct.pack("<6si", _MAGIC, 0))
        with BinaryReader.open_file(zero_count) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, zero_count)

        # Truncated index table (missing length byte)
        trunc_len = tmp_path / "trunc_len.pak"
        trunc_len.write_bytes(struct.pack("<6si", _MAGIC, 1))
        with BinaryReader.open_file(trunc_len) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_len)

        # Truncated index table (missing name bytes)
        trunc_name = tmp_path / "trunc_name.pak"
        trunc_name.write_bytes(struct.pack("<6si", _MAGIC, 1) + b"\x08" + b"\xff\xff")
        with BinaryReader.open_file(trunc_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_name)

        # Truncated index table (missing offset/size)
        xname = _xor_ff(b"a.bin")
        trunc_meta = tmp_path / "trunc_meta.pak"
        trunc_meta.write_bytes(
            struct.pack("<6si", _MAGIC, 1) + bytes([len(xname)]) + xname + b"\x00\x00"
        )
        with BinaryReader.open_file(trunc_meta) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_meta)

        # Empty name length (0)
        empty_name = tmp_path / "empty_name.pak"
        empty_name.write_bytes(
            struct.pack("<6si", _MAGIC, 1) + b"\x00" + struct.pack("<II", 19, 4) + b"abcd"
        )
        with BinaryReader.open_file(empty_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name)

        # Whitespace-only name
        ws_raw = _xor_ff(b"  \t")
        ws_name = tmp_path / "ws_name.pak"
        ws_name.write_bytes(
            struct.pack("<6si", _MAGIC, 1)
            + bytes([len(ws_raw)])
            + ws_raw
            + struct.pack("<II", 10 + 1 + len(ws_raw) + 8, 4)
            + b"abcd"
        )
        with BinaryReader.open_file(ws_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, ws_name)

        # Entry offset overlaps index table (second entry points into index of entry 1)
        x1 = _xor_ff(b"first.bin")
        x2 = _xor_ff(b"second.bin")
        index_end = 10 + (1 + len(x1) + 8) + (1 + len(x2) + 8)
        overlap_data = bytearray(10)
        struct.pack_into("<6si", overlap_data, 0, _MAGIC, 2)
        overlap_data += bytes([len(x1)]) + x1 + struct.pack("<II", index_end, 4)
        overlap_data += bytes([len(x2)]) + x2 + struct.pack("<II", index_end - 2, 4)
        overlap_data += b"12345678"
        overlap_path = tmp_path / "overlap.pak"
        overlap_path.write_bytes(bytes(overlap_data))
        with BinaryReader.open_file(overlap_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, overlap_path)

        # Entry payload extends beyond file length
        oob = tmp_path / "oob.pak"
        oob.write_bytes(
            struct.pack("<6si", _MAGIC, 1)
            + bytes([len(xname)])
            + xname
            + struct.pack("<II", 10 + 1 + len(xname) + 8, 100)
            + b"abcd"
        )
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # read_entry negative size / out of bounds
        valid_path = tmp_path / "valid_for_read.pak"
        valid_path.write_bytes(_build_pack2([("a.bin", b"1234")]))
        with BinaryReader.open_file(valid_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, Entry(name="a.bin", size=-1, offset=20))
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, Entry(name="a.bin", size=999, offset=20))
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, Entry(name="a.bin", size=4, offset=-1))

    @pytest.mark.bridge
    def test_bridge_parity(self, tmp_path: Path) -> None:
        payload = b"Bridge parity check data\x00\xaa\x55"
        arc_path = tmp_path / "parity.pak"
        arc_path.write_bytes(_build_pack2([("bg/test.bin", payload)]))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert len(native_arc) == len(bridge_arc) == 1
                assert (
                    hashlib.sha256(native_arc.read("bg/test.bin")).hexdigest()
                    == hashlib.sha256(bridge_arc.read("bg/test.bin")).hexdigest()
                )
