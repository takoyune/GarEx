"""Integration, round-trip, and hardening tests for pure-Python MAIKA DAT/MIK01 decoder."""

from __future__ import annotations

import hashlib
import os
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

MIK01_MAGIC = b"MIK0"
USG01_MAGIC = b"USG0"
HEADER_TRAILER = b"1\x1A\x00"
HEADER_SIZE = 0x10
ENTRY_RECORD_SIZE = 0x10
NAME_FIELD_SIZE = 0x0C


def _lzss_encode_literals(data: bytes) -> bytes:
    """Encode bytes as a valid Okumura LZSS stream using literal-only 8-byte blocks."""
    out = bytearray()
    for i in range(0, len(data), 8):
        chunk = data[i : i + 8]
        ctl = (1 << len(chunk)) - 1
        out.append(ctl)
        out.extend(chunk)
    return bytes(out)


def _bpr_encode(data: bytes, rle_code: int) -> bytes:
    """Encode bytes into a simple BPR01/BPR02 stream mixing literal and RLE packets."""
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        run_end = i + 1
        while run_end < n and data[run_end] == data[i] and run_end - i < 0x10000:
            run_end += 1
        run_len = run_end - i
        if run_len >= 6:
            out.append(rle_code)
            out.extend(struct.pack("<i", run_len))
            out.append(data[i])
            i = run_end
        else:
            lit_code = 0 if rle_code != 0 else 2
            out.append(lit_code)
            out.extend(struct.pack("<i", run_len))
            out.extend(data[i:run_end])
            i = run_end
    out.append(0xFF)
    return bytes(out)


def _wrap_mk2(
    payload: bytes,
    *,
    signature: int = 0x3143,
    scramble_map: tuple[tuple[int, int], ...] = (),
    bpr_version: str | None = None,
) -> bytes:
    """Wrap payload in a 10-byte MK2 container with LZSS, optional scramble, and optional BPR."""
    inner = payload
    if bpr_version == "BPR01":
        inner = b"BPR01" + _bpr_encode(payload, rle_code=1)
    elif bpr_version == "BPR02":
        inner = b"BPR02" + _bpr_encode(payload, rle_code=3)

    packed = bytearray(_lzss_encode_literals(inner))
    if scramble_map and len(packed) >= max(max(a, b) for a, b in scramble_map) + 1:
        for a, b in scramble_map:
            packed[a], packed[b] = packed[b], packed[a]

    header = struct.pack("<HII", signature, len(packed), len(payload))
    return header + bytes(packed)


def _build_mik01(
    entries: list[tuple[str, bytes]],
    *,
    magic: bytes = MIK01_MAGIC,
) -> bytes:
    """Build a synthetic MIK01 or USG01 archive."""
    count = len(entries)
    payloads = bytearray()
    index = bytearray()

    for name, data in entries:
        encoded = name.encode("cp932")
        assert len(encoded) <= NAME_FIELD_SIZE
        rec = bytearray(ENTRY_RECORD_SIZE)
        rec[: len(encoded)] = encoded
        struct.pack_into("<I", rec, NAME_FIELD_SIZE, len(data))
        index.extend(rec)
        payloads.extend(data)

    index_offset = HEADER_SIZE + len(payloads)
    header = bytearray(HEADER_SIZE)
    header[0:4] = magic
    header[4:7] = HEADER_TRAILER
    struct.pack_into("<hIH", header, 0x08, count, index_offset, 0)

    return bytes(header + payloads + index)


class TestNativeMik01:
    """Test suite for MAIKA DAT/MIK01 native archive format."""

    def test_registry_and_metadata(self) -> None:
        fmt = get_native_format("DAT/MIK01")
        assert fmt is not None
        assert fmt.tag == "DAT/MIK01"
        assert fmt.extensions == ("dat",)
        assert fmt.aliases == ()
        assert fmt.can_write is True

    def test_probe_invalid_and_valid(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/MIK01")
        assert fmt is not None
        backend = NativeBackend()

        # Random bytes
        rand_file = tmp_path / "random.dat"
        rand_file.write_bytes(os.urandom(512))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(rand_file) is None

        # Wrong magic
        bad_magic = bytearray(_build_mik01([("a.txt", b"hello")]))
        bad_magic[0:4] = b"NOPE"
        bad_magic_file = tmp_path / "bad_magic.dat"
        bad_magic_file.write_bytes(bytes(bad_magic))
        with BinaryReader.open_file(bad_magic_file) as reader:
            assert not fmt.probe(reader)

        # Bad trailer
        bad_trailer = bytearray(_build_mik01([("a.txt", b"hello")]))
        bad_trailer[4:7] = b"1\x00\x00"
        bad_trailer_file = tmp_path / "bad_trailer.dat"
        bad_trailer_file.write_bytes(bytes(bad_trailer))
        with BinaryReader.open_file(bad_trailer_file) as reader:
            assert not fmt.probe(reader)

        # Truncated file
        tiny_file = tmp_path / "tiny.dat"
        tiny_file.write_bytes(MIK01_MAGIC + HEADER_TRAILER)
        with BinaryReader.open_file(tiny_file) as reader:
            assert not fmt.probe(reader)

        # Valid MIK01 and USG01
        valid_mik = tmp_path / "valid.dat"
        valid_mik.write_bytes(_build_mik01([("a.txt", b"hello")], magic=MIK01_MAGIC))
        with BinaryReader.open_file(valid_mik) as reader:
            assert fmt.probe(reader)
        probe_info = backend.probe(valid_mik)
        assert probe_info is not None
        assert probe_info["format"] == "DAT/MIK01"

        valid_usg = tmp_path / "valid_usg.dat"
        valid_usg.write_bytes(_build_mik01([("b.txt", b"world")], magic=USG01_MAGIC))
        with BinaryReader.open_file(valid_usg) as reader:
            assert fmt.probe(reader)

    def test_open_and_read_raw_lzss_bpr_and_scrambled(self, tmp_path: Path) -> None:
        raw_payload = b"Plain raw payload!"
        tiny_payload = b"tiny"
        empty_payload = b""
        c1_payload = b"C1 LZSS payload with some bytes 0123456789ABCDEF"
        e1_mik_payload = b"E1 scrambled MIK01 payload AAAAAAAAAABBBBBBBBBB"
        bpr01_payload = b"HEADER" + b"X" * 32 + b"MID" + b"Y" * 20 + b"END"
        bpr02_payload = b"START!" + b"Z" * 40 + b"TAIL"

        arc_mik = tmp_path / "mik_combos.dat"
        arc_mik.write_bytes(
            _build_mik01(
                [
                    ("raw.txt", raw_payload),
                    ("tiny.bin", tiny_payload),
                    ("empty.bin", empty_payload),
                    ("c1.txt", _wrap_mk2(c1_payload, signature=0x3143)),
                    ("e1.txt", _wrap_mk2(e1_mik_payload, signature=0x3145, scramble_map=((7, 11), (9, 12)))),
                    ("bpr1.bin", _wrap_mk2(bpr01_payload, signature=0x3144, bpr_version="BPR01")),
                    ("bpr2.bin", _wrap_mk2(bpr02_payload, signature=0x3146, bpr_version="BPR02")),
                ],
                magic=MIK01_MAGIC,
            )
        )

        with garex.open_archive(arc_mik, backend="native") as arc:
            assert arc.format == "DAT/MIK01"
            assert [e.name for e in arc.entries()] == [
                "raw.txt",
                "tiny.bin",
                "empty.bin",
                "c1.txt",
                "e1.txt",
                "bpr1.bin",
                "bpr2.bin",
            ]
            assert arc.read("raw.txt") == raw_payload
            assert arc.read("tiny.bin") == tiny_payload
            assert arc.read("empty.bin") == empty_payload
            assert arc.read("c1.txt") == c1_payload
            assert arc.read("e1.txt") == e1_mik_payload
            assert arc.read("bpr1.bin") == bpr01_payload
            assert arc.read("bpr2.bin") == bpr02_payload

        # USG01 uses ArScheme: swap (7, 13) and (9, 14)
        e1_usg_payload = b"E1 scrambled USG01 payload 11111111112222222222"
        arc_usg = tmp_path / "usg_combos.dat"
        arc_usg.write_bytes(
            _build_mik01(
                [
                    ("usg.txt", _wrap_mk2(e1_usg_payload, signature=0x3145, scramble_map=((7, 13), (9, 14)))),
                ],
                magic=USG01_MAGIC,
            )
        )
        with garex.open_archive(arc_usg, backend="native") as arc:
            assert arc.format == "DAT/MIK01"
            assert arc.read("usg.txt") == e1_usg_payload

    def test_corrupt_header_and_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/MIK01")
        assert fmt is not None

        # Zero count
        zero_hdr = bytearray(HEADER_SIZE)
        zero_hdr[0:4] = MIK01_MAGIC
        zero_hdr[4:7] = HEADER_TRAILER
        struct.pack_into("<hI", zero_hdr, 0x08, 0, HEADER_SIZE)
        zero_file = tmp_path / "zero.dat"
        zero_file.write_bytes(bytes(zero_hdr))
        with BinaryReader.open_file(zero_file) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, zero_file)

        # Negative count
        neg_hdr = bytearray(HEADER_SIZE)
        neg_hdr[0:4] = MIK01_MAGIC
        neg_hdr[4:7] = HEADER_TRAILER
        struct.pack_into("<hI", neg_hdr, 0x08, -5, HEADER_SIZE)
        neg_file = tmp_path / "neg.dat"
        neg_file.write_bytes(bytes(neg_hdr))
        with BinaryReader.open_file(neg_file) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, neg_file)

        # Index offset before header end
        bad_idx_hdr = bytearray(HEADER_SIZE)
        bad_idx_hdr[0:4] = MIK01_MAGIC
        bad_idx_hdr[4:7] = HEADER_TRAILER
        struct.pack_into("<hI", bad_idx_hdr, 0x08, 1, 4)
        bad_idx_file = tmp_path / "bad_idx.dat"
        bad_idx_file.write_bytes(bytes(bad_idx_hdr) + b"a.txt\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00")
        with BinaryReader.open_file(bad_idx_file) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_idx_file)

        # Index offset past EOF
        eof_idx_hdr = bytearray(HEADER_SIZE)
        eof_idx_hdr[0:4] = MIK01_MAGIC
        eof_idx_hdr[4:7] = HEADER_TRAILER
        struct.pack_into("<hI", eof_idx_hdr, 0x08, 1, 9999)
        eof_idx_file = tmp_path / "eof_idx.dat"
        eof_idx_file.write_bytes(bytes(eof_idx_hdr))
        with BinaryReader.open_file(eof_idx_file) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, eof_idx_file)

        # Entry size extends past EOF
        oob_arc = bytearray(_build_mik01([("a.txt", b"hi")]))
        struct.pack_into("<I", oob_arc, HEADER_SIZE + 2 + NAME_FIELD_SIZE, 9999)
        oob_file = tmp_path / "oob.dat"
        oob_file.write_bytes(bytes(oob_arc))
        with BinaryReader.open_file(oob_file) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_file)

        # Empty entry name
        empty_name_arc = bytearray(_build_mik01([("a.txt", b"hi")]))
        empty_name_arc[HEADER_SIZE + 2 : HEADER_SIZE + 2 + NAME_FIELD_SIZE] = b"\x00" * NAME_FIELD_SIZE
        empty_name_file = tmp_path / "empty_name.dat"
        empty_name_file.write_bytes(bytes(empty_name_arc))
        with BinaryReader.open_file(empty_name_file) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name_file)

    def test_create_roundtrip_sha256(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        files_map = {
            "hello.txt": b"Hello MAIKA MIK01!\n",
            "data.bin": bytes(range(256)) * 4,
            "zero.dat": b"",
            "テスト.txt": b"shift-jis name ok",
        }
        for name, content in files_map.items():
            (src_dir / name).write_bytes(content)

        out_arc = tmp_path / "created.dat"
        backend = NativeBackend()
        res = backend.create_archive(
            out_arc,
            list(files_map.keys()),
            base_dir=src_dir,
            format="DAT/MIK01",
        )
        assert res["format"] == "DAT/MIK01"
        assert res["entries_count"] == len(files_map)

        raw = out_arc.read_bytes()
        assert raw[:7] == MIK01_MAGIC + HEADER_TRAILER

        with garex.open_archive(out_arc, backend="native") as arc:
            assert arc.format == "DAT/MIK01"
            for name, content in files_map.items():
                got = arc.read(name)
                assert hashlib.sha256(got).hexdigest() == hashlib.sha256(content).hexdigest()

        ext_dir = tmp_path / "ext"
        backend.extract(out_arc, ext_dir)
        for name, content in files_map.items():
            assert (ext_dir / name).read_bytes() == content

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        arc_path = tmp_path / "parity.dat"
        arc_path.write_bytes(
            _build_mik01(
                [
                    ("alpha.txt", b"bridge parity plain"),
                    ("beta.bin", _wrap_mk2(b"bridge parity compressed " * 4, signature=0x3143)),
                ],
                magic=MIK01_MAGIC,
            )
        )

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "DAT/MIK01"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert bridge_arc.read(be.name) == native_data[ne.name]
