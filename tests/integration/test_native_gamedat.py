"""Integration and unit tests for pure-Python Pajamas GAMEDAT (.dat/.pak) decoder & creator."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.gamedat import GamedatFormat
from garex.errors import CorruptArchiveError

GAMEDAT_PREFIX = b"GAMEDAT PAC"
GAMEDAT_HEADER_SIZE = 0x10
PJADV_PLAIN_MAGIC = b"PJADV"
PJADV_CRYPT_MAGIC = b"\x95\x6b\x3c\x9d\x63"


def _pjadv_crypt(data: bytes) -> bytes:
    """Apply the symmetric Pajamas PJADV XOR stream cipher."""
    out = bytearray(data)
    key = 0xC5
    for idx in range(len(out)):
        out[idx] ^= key
        key = (key + 0x5C) & 0xFF
    return bytes(out)


def _build_gamedat(
    entries: list[tuple[str, bytes]],
    *,
    version: int = 1,
) -> bytes:
    """Construct a synthetic GAMEDAT PACK (v1) or GAMEDAT PAC2 (v2) archive."""
    assert version in (1, 2)
    ver_byte = b"K" if version == 1 else b"2"
    name_length = 16 if version == 1 else 32
    count = len(entries)

    name_table_size = name_length * count
    index_table_size = 8 * count
    base_offset = GAMEDAT_HEADER_SIZE + name_table_size + index_table_size

    buf = bytearray(base_offset)
    buf[0:11] = GAMEDAT_PREFIX
    buf[11:12] = ver_byte
    struct.pack_into("<i", buf, 0x0C, count)

    name_off = GAMEDAT_HEADER_SIZE
    idx_off = GAMEDAT_HEADER_SIZE + name_table_size
    for name, data in entries:
        raw_name = name.encode("cp932")
        assert 1 <= len(raw_name) <= name_length
        rel_offset = len(buf) - base_offset
        size = len(data)
        buf.extend(data)

        buf[name_off : name_off + len(raw_name)] = raw_name
        struct.pack_into("<II", buf, idx_off, rel_offset, size)
        name_off += name_length
        idx_off += 8

    return bytes(buf)


class TestNativeGamedat:
    """Test suite for Pajamas GAMEDAT native format."""

    def test_alias_registered(self) -> None:
        fmt = get_native_format("PAJAMAS/GAMEDAT")
        assert fmt is not None
        assert fmt.tag == "GAMEDAT"
        assert fmt.can_write is True
        assert fmt.extensions == ("dat", "pak")

    def test_probe_invalid_and_edge_cases(self, tmp_path: Path) -> None:
        fmt = GamedatFormat()

        # Wrong magic
        bad = tmp_path / "bad.dat"
        bad.write_bytes(b"NOPE" + b"\x00" * 64)
        with BinaryReader.open_file(bad) as reader:
            assert fmt.probe(reader) is False

        # Truncated header
        short = tmp_path / "short.dat"
        short.write_bytes(b"GAMEDAT PACK")
        with BinaryReader.open_file(short) as reader:
            assert fmt.probe(reader) is False

        # Unknown version byte
        bad_ver = tmp_path / "bad_ver.dat"
        bad_ver.write_bytes(b"GAMEDAT PAC3" + struct.pack("<i", 1) + b"\x00" * 64)
        with BinaryReader.open_file(bad_ver) as reader:
            assert fmt.probe(reader) is False

        # Zero count
        zero_count = tmp_path / "zero.dat"
        zero_count.write_bytes(b"GAMEDAT PACK" + struct.pack("<i", 0))
        with BinaryReader.open_file(zero_count) as reader:
            assert fmt.probe(reader) is False

        # Count exceeds max
        huge_count = tmp_path / "huge.dat"
        huge_count.write_bytes(b"GAMEDAT PACK" + struct.pack("<i", 0x100000))
        with BinaryReader.open_file(huge_count) as reader:
            assert fmt.probe(reader) is False

        # Valid magic + count, but directory truncated
        trunc_dir = tmp_path / "trunc_dir.dat"
        trunc_dir.write_bytes(b"GAMEDAT PACK" + struct.pack("<i", 10))
        with BinaryReader.open_file(trunc_dir) as reader:
            assert fmt.probe(reader) is False

        # Out-of-bounds entry payload rejected by tight probe
        bad_entry = bytearray(GAMEDAT_HEADER_SIZE + 16 + 8)
        bad_entry[0:12] = b"GAMEDAT PACK"
        struct.pack_into("<i", bad_entry, 0x0C, 1)
        bad_entry[0x10:0x15] = b"a.bin"
        struct.pack_into("<II", bad_entry, 0x20, 0, 50)
        bad_entry_path = tmp_path / "bad_entry.dat"
        bad_entry_path.write_bytes(bytes(bad_entry))
        with BinaryReader.open_file(bad_entry_path) as reader:
            assert fmt.probe(reader) is False

    def test_synthetic_open_list_read_v1_pack(self, tmp_path: Path) -> None:
        txt_data = b"Pajamas GAMEDAT PACK v1 test\r\n"
        png_data = b"\x89PNG\r\n\x1a\n" + bytes(range(32))
        name_jp = "序章.txt"
        jp_data = "こんにちは".encode("cp932")

        arc_path = tmp_path / "sample_v1.dat"
        arc_path.write_bytes(
            _build_gamedat(
                [
                    ("script.txt", txt_data),
                    ("title.png", png_data),
                    (name_jp, jp_data),
                ],
                version=1,
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "GAMEDAT"
            assert len(arc) == 3
            assert [e.name for e in arc.entries()] == ["script.txt", "title.png", name_jp]
            assert arc.read("script.txt") == txt_data
            assert arc.read("title.png") == png_data
            assert arc.read(name_jp) == jp_data

    def test_synthetic_open_list_read_v2_pac2_and_pak_ext(self, tmp_path: Path) -> None:
        long_name = "long_filename_over_16b.bin"
        payload = b"GAMEDAT PAC2 v2 payload \x00\xff"
        arc_path = tmp_path / "sample_v2.pak"
        arc_path.write_bytes(_build_gamedat([(long_name, payload)], version=2))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "GAMEDAT"
            assert len(arc) == 1
            assert arc.read(long_name) == payload

    def test_textdata_bin_pjadv_decryption(self, tmp_path: Path) -> None:
        plain = PJADV_PLAIN_MAGIC + b" decrypted script payload 0123456789\x00\xab\xcd"
        encrypted = _pjadv_crypt(plain)
        assert encrypted.startswith(PJADV_CRYPT_MAGIC)

        unencrypted_text = b"PLAIN textdata without PJADV header"
        short_text = b"hi"

        arc_path = tmp_path / "textdata.dat"
        arc_path.write_bytes(
            _build_gamedat(
                [
                    ("textdata.bin", encrypted),
                    ("sub_textdata.bin", unencrypted_text),
                    ("empty_textdata.bin", b""),
                    ("short_textdata.bin", short_text),
                ],
                version=2,
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.read("textdata.bin") == plain
            assert arc.read("sub_textdata.bin") == unencrypted_text
            assert arc.read("empty_textdata.bin") == b""
            assert arc.read("short_textdata.bin") == short_text

    def test_create_and_read_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir(parents=True)

        a_data = b"Alpha payload 12345"
        b_data = b"Beta binary \x00\x01\x02\x03\xfe\xff"
        pjadv_data = PJADV_PLAIN_MAGIC + b" scenario text for roundtrip"
        (src_dir / "alpha.txt").write_bytes(a_data)
        (src_dir / "long_beta_entry_name.bin").write_bytes(b_data)
        (src_dir / "textdata.bin").write_bytes(pjadv_data)

        arc_path = tmp_path / "created.dat"
        with garex.create_archive(
            arc_path,
            ["alpha.txt", "long_beta_entry_name.bin", "textdata.bin"],
            base_dir=src_dir,
            format="PAJAMAS/GAMEDAT",
            backend="native",
        ) as created:
            assert created.format == "GAMEDAT"
            assert len(created) == 3

        # Confirm on-disk magic is GAMEDAT PAC2 and textdata.bin is stored encrypted
        raw = arc_path.read_bytes()
        assert raw.startswith(b"GAMEDAT PAC2")
        assert PJADV_CRYPT_MAGIC in raw

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "GAMEDAT"
            assert arc.read("alpha.txt") == a_data
            assert arc.read("long_beta_entry_name.bin") == b_data
            assert arc.read("textdata.bin") == pjadv_data

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = GamedatFormat()

        # Truncated header
        trunc_hdr = tmp_path / "trunc_hdr.dat"
        trunc_hdr.write_bytes(b"GAMEDAT")
        with BinaryReader.open_file(trunc_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_hdr)

        # Invalid version byte
        bad_ver = tmp_path / "bad_ver.dat"
        bad_ver.write_bytes(b"GAMEDAT PACX" + struct.pack("<i", 1))
        with BinaryReader.open_file(bad_ver) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_ver)

        # Negative count
        neg_count = tmp_path / "neg.dat"
        neg_count.write_bytes(b"GAMEDAT PACK" + struct.pack("<i", -1))
        with BinaryReader.open_file(neg_count) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, neg_count)

        # Directory extends beyond EOF
        trunc_dir = tmp_path / "trunc_dir.dat"
        trunc_dir.write_bytes(b"GAMEDAT PACK" + struct.pack("<i", 5))
        with BinaryReader.open_file(trunc_dir) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_dir)

        # Entry payload extends beyond EOF
        bad_payload = bytearray(GAMEDAT_HEADER_SIZE + 16 + 8)
        bad_payload[0:12] = b"GAMEDAT PACK"
        struct.pack_into("<i", bad_payload, 0x0C, 1)
        bad_payload[0x10:0x15] = b"a.txt"
        struct.pack_into("<II", bad_payload, 0x20, 0, 100)
        bad_payload_path = tmp_path / "bad_payload.dat"
        bad_payload_path.write_bytes(bytes(bad_payload))
        with BinaryReader.open_file(bad_payload_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_payload_path)

    def test_empty_entry_read(self, tmp_path: Path) -> None:
        arc_path = tmp_path / "empty_entry.dat"
        arc_path.write_bytes(_build_gamedat([("empty.dat", b"")]))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert len(arc) == 1
            assert arc.read("empty.dat") == b""

    @pytest.mark.bridge
    def test_bridge_parity(self, tmp_path: Path) -> None:
        payload = b"Bridge parity check data\x00\xaa\x55"
        plain_text = PJADV_PLAIN_MAGIC + b" encrypted bridge parity test"
        arc_path = tmp_path / "parity.dat"
        arc_path.write_bytes(
            _build_gamedat(
                [
                    ("test.bin", payload),
                    ("textdata.bin", _pjadv_crypt(plain_text)),
                ],
                version=2,
            )
        )

        with garex.open_archive(arc_path, backend="native") as native_arc:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert len(native_arc) == len(bridge_arc) == 2
                for name in ("test.bin", "textdata.bin"):
                    assert (
                        hashlib.sha256(native_arc.read(name)).hexdigest()
                        == hashlib.sha256(bridge_arc.read(name)).hexdigest()
                    )
