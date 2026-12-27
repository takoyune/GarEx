"""Integration, round-trip, and hardening tests for pure-Python Noesis IGA decoder."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

IGA_MAGIC = b"IGA0"
HEADER_SIZE = 0x10


def _encode_packed_uint(value: int) -> bytes:
    """Encode an unsigned 32-bit integer in IGA's 7-bit LSB-terminated varint format."""
    if value < 0 or value > 0xFFFFFFFF:
        raise ValueError(f"Value out of uint32 range: {value}")
    if value == 0:
        return b"\x01"
    chunks: list[int] = []
    remaining = value
    while remaining > 0:
        chunks.append(remaining & 0x7F)
        remaining >>= 7
    chunks.reverse()
    out = bytearray()
    for idx, chunk in enumerate(chunks):
        terminator = 1 if idx == len(chunks) - 1 else 0
        out.append((chunk << 1) | terminator)
    return bytes(out)


def _encode_packed_string(text: str) -> bytes:
    """Encode an ASCII/CP932 string as a sequence of packed uint bytes."""
    raw = text.encode("cp932")
    out = bytearray()
    for byte in raw:
        out.extend(_encode_packed_uint(byte))
    return bytes(out)


def _xor_payload(data: bytes, name: str) -> bytes:
    """Apply Noesis IGA symmetric XOR transform to entry payload."""
    key = 0xFF if name.lower().endswith(".s") else 0x00
    return bytes(byte ^ ((idx + 2) ^ key) & 0xFF for idx, byte in enumerate(data))


def _build_iga(
    entries: list[tuple[str, bytes]],
    *,
    header_reserved: bytes = b"\x00" * 12,
) -> bytes:
    """Build a synthetic Noesis IGA0 archive."""
    if len(header_reserved) != 12:
        raise ValueError("header_reserved must be exactly 12 bytes")

    index = bytearray()
    names = bytearray()
    payloads = bytearray()

    for name, plain in entries:
        encoded_name = _encode_packed_string(name)
        name_offset = len(names)
        data_offset = len(payloads)
        transformed = _xor_payload(plain, name)
        index.extend(_encode_packed_uint(name_offset))
        index.extend(_encode_packed_uint(data_offset))
        index.extend(_encode_packed_uint(len(transformed)))
        names.extend(encoded_name)
        payloads.extend(transformed)

    header = IGA_MAGIC + header_reserved
    return bytes(
        header
        + _encode_packed_uint(len(index))
        + index
        + _encode_packed_uint(len(names))
        + names
        + payloads
    )


class TestNativeIga:
    """Test suite for Noesis IGA (.iga) native format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("IGA")
        assert fmt is not None
        assert fmt.tag == "IGA"
        assert fmt.extensions == ("iga",)
        assert fmt.can_write is True
        assert get_native_format("NOESIS/IGA") is fmt
        assert get_native_format("IGA0") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("IGA")
        assert fmt is not None
        backend = NativeBackend()

        # Random bytes
        rand_file = tmp_path / "random.iga"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(rand_file) is None

        # Wrong magic
        wrong_magic = tmp_path / "wrong.iga"
        wrong_magic.write_bytes(b"NOPE" + _build_iga([("a.txt", b"hi")])[4:])
        with BinaryReader.open_file(wrong_magic) as reader:
            assert not fmt.probe(reader)

        # Truncated header (< 16 bytes)
        tiny_file = tmp_path / "tiny.iga"
        tiny_file.write_bytes(b"IGA0\x00\x00\x00\x00")
        with BinaryReader.open_file(tiny_file) as reader:
            assert not fmt.probe(reader)

        # Zero index length
        zero_idx = tmp_path / "zero_idx.iga"
        zero_idx.write_bytes(IGA_MAGIC + b"\x00" * 12 + _encode_packed_uint(0) + _encode_packed_uint(0))
        with BinaryReader.open_file(zero_idx) as reader:
            assert not fmt.probe(reader)

        # Unterminated packed uint at index_length
        bad_varint = tmp_path / "bad_varint.iga"
        bad_varint.write_bytes(IGA_MAGIC + b"\x00" * 12 + b"\x00" * 16)
        with BinaryReader.open_file(bad_varint) as reader:
            assert not fmt.probe(reader)

        # index_length exceeds file size
        oob_idx = tmp_path / "oob_idx.iga"
        oob_idx.write_bytes(IGA_MAGIC + b"\x00" * 12 + _encode_packed_uint(9999) + b"\x01\x01\x01")
        with BinaryReader.open_file(oob_idx) as reader:
            assert not fmt.probe(reader)

        # First entry payload extends beyond file
        oob_entry = tmp_path / "oob_entry.iga"
        idx_blob = (
            _encode_packed_uint(0)
            + _encode_packed_uint(0)
            + _encode_packed_uint(500)
        )
        names_blob = _encode_packed_string("a.txt")
        oob_entry.write_bytes(
            IGA_MAGIC
            + b"\x00" * 12
            + _encode_packed_uint(len(idx_blob))
            + idx_blob
            + _encode_packed_uint(len(names_blob))
            + names_blob
            + b"tiny"
        )
        with BinaryReader.open_file(oob_entry) as reader:
            assert not fmt.probe(reader)

        # Valid archive passes probe
        valid_file = tmp_path / "valid.iga"
        valid_file.write_bytes(_build_iga([("test.txt", b"hello")]))
        with BinaryReader.open_file(valid_file) as reader:
            assert fmt.probe(reader)
        probe_info = backend.probe(valid_file)
        assert probe_info is not None
        assert probe_info["format"] == "IGA"

    def test_open_list_read_normal_and_script_xor(self, tmp_path: Path) -> None:
        text_data = b"Noesis IGA normal text payload\n" * 4
        script_data = b"Noesis IGA script payload with 0xFF XOR key!\n" * 5
        upper_script_data = b"Uppercase .S extension uses 0xFF XOR key too."
        empty_data = b""

        arc_path = tmp_path / "mixed.iga"
        arc_path.write_bytes(
            _build_iga(
                [
                    ("readme.txt", text_data),
                    ("main.s", script_data),
                    ("SCENE.S", upper_script_data),
                    ("empty.bin", empty_data),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "IGA"
            entries = arc.entries()
            assert [e.name for e in entries] == ["readme.txt", "main.s", "SCENE.S", "empty.bin"]
            assert entries[0].size == len(text_data)
            assert entries[1].size == len(script_data)
            assert entries[2].size == len(upper_script_data)
            assert entries[3].size == 0

            assert arc.read("readme.txt") == text_data
            assert arc.read("main.s") == script_data
            assert arc.read("SCENE.S") == upper_script_data
            assert arc.read("empty.bin") == empty_data

    def test_create_roundtrip_and_extract(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        files_map = {
            "readme.txt": b"hello noesis iga\n",
            "script.s": b"var x = 1; // encrypted with 0xFF\n" * 4,
            "data.bin": bytes(range(256)),
            "zero.dat": b"",
        }
        for rel, content in files_map.items():
            full = src_dir / rel
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_bytes(content)

        out_arc = tmp_path / "created.iga"
        backend = NativeBackend()
        res = backend.create_archive(
            out_arc,
            list(files_map.keys()),
            base_dir=src_dir,
            format="IGA",
        )
        assert res["format"] == "IGA"
        assert res["entries_count"] == len(files_map)

        # Ensure payloads on disk are actually XOR-encoded, not plaintext
        raw_archive = out_arc.read_bytes()
        assert raw_archive[:4] == IGA_MAGIC
        assert files_map["readme.txt"] not in raw_archive
        assert files_map["script.s"] not in raw_archive

        with garex.open_archive(out_arc, backend="native") as arc:
            assert arc.format == "IGA"
            for rel, content in files_map.items():
                assert arc.read(rel) == content

        ext_dir = tmp_path / "ext"
        backend.extract(out_arc, ext_dir)
        for rel, content in files_map.items():
            assert (ext_dir / rel).read_bytes() == content

    def test_corrupt_bounds_and_packed_uint_errors_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("IGA")
        assert fmt is not None

        # Truncated header
        short = tmp_path / "short.iga"
        short.write_bytes(b"IGA0\x00\x00")
        with BinaryReader.open_file(short) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short)

        # Invalid magic
        bad_magic = tmp_path / "bad_magic.iga"
        bad_magic.write_bytes(b"XXXX" + b"\x00" * 32)
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Unterminated packed uint
        unterm = tmp_path / "unterm.iga"
        unterm.write_bytes(IGA_MAGIC + b"\x00" * 12 + b"\x00" * 10)
        with BinaryReader.open_file(unterm) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, unterm)

        # Packed uint exceeding uint32 (5 continuation bytes + terminator)
        overflow = tmp_path / "overflow.iga"
        overflow.write_bytes(IGA_MAGIC + b"\x00" * 12 + b"\xfe\xfe\xfe\xfe\xfe\xff")
        with BinaryReader.open_file(overflow) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, overflow)

        # index_length == 0
        zero_idx = tmp_path / "zero_idx.iga"
        zero_idx.write_bytes(IGA_MAGIC + b"\x00" * 12 + _encode_packed_uint(0) + _encode_packed_uint(0))
        with BinaryReader.open_file(zero_idx) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, zero_idx)

        # index_length exceeds file size
        oob_idx = tmp_path / "oob_idx.iga"
        oob_idx.write_bytes(IGA_MAGIC + b"\x00" * 12 + _encode_packed_uint(9999) + b"\x01\x01\x01")
        with BinaryReader.open_file(oob_idx) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_idx)

        # names_length exceeds file size
        idx_blob = _encode_packed_uint(0) + _encode_packed_uint(0) + _encode_packed_uint(0)
        oob_names = tmp_path / "oob_names.iga"
        oob_names.write_bytes(
            IGA_MAGIC
            + b"\x00" * 12
            + _encode_packed_uint(len(idx_blob))
            + idx_blob
            + _encode_packed_uint(9999)
            + b"a"
        )
        with BinaryReader.open_file(oob_names) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_names)

        # Non-monotonic name_offset
        bad_name_off_idx = (
            _encode_packed_uint(5)
            + _encode_packed_uint(0)
            + _encode_packed_uint(0)
            + _encode_packed_uint(2)
            + _encode_packed_uint(0)
            + _encode_packed_uint(0)
        )
        names_blob = _encode_packed_string("abcdef")
        bad_name_off = tmp_path / "bad_name_off.iga"
        bad_name_off.write_bytes(
            IGA_MAGIC
            + b"\x00" * 12
            + _encode_packed_uint(len(bad_name_off_idx))
            + bad_name_off_idx
            + _encode_packed_uint(len(names_blob))
            + names_blob
        )
        with BinaryReader.open_file(bad_name_off) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_name_off)

        # Empty entry name (name_length == 0)
        empty_name_idx = _encode_packed_uint(0) + _encode_packed_uint(0) + _encode_packed_uint(0)
        empty_name = tmp_path / "empty_name.iga"
        empty_name.write_bytes(
            IGA_MAGIC
            + b"\x00" * 12
            + _encode_packed_uint(len(empty_name_idx))
            + empty_name_idx
            + _encode_packed_uint(0)
        )
        with BinaryReader.open_file(empty_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name)

        # Entry payload extends past EOF
        oob_pay_idx = _encode_packed_uint(0) + _encode_packed_uint(0) + _encode_packed_uint(999)
        oob_pay_names = _encode_packed_string("a.txt")
        oob_pay = tmp_path / "oob_pay.iga"
        oob_pay.write_bytes(
            IGA_MAGIC
            + b"\x00" * 12
            + _encode_packed_uint(len(oob_pay_idx))
            + oob_pay_idx
            + _encode_packed_uint(len(oob_pay_names))
            + oob_pay_names
            + b"tiny"
        )
        with BinaryReader.open_file(oob_pay) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_pay)

        # Create validation: non-ASCII name rejected
        src_dir = tmp_path / "bad_src"
        src_dir.mkdir()
        jp_file = src_dir / "画像.txt"
        jp_file.write_bytes(b"data")
        backend = NativeBackend()
        with pytest.raises(ValueError):
            backend.create_archive(
                tmp_path / "bad_jp.iga",
                ["画像.txt"],
                base_dir=src_dir,
                format="IGA",
            )

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        entries_data = [
            ("alpha.txt", b"bridge parity payload alpha"),
            ("beta.s", b"bridge parity script payload with 0xFF xor key"),
        ]
        arc_path = tmp_path / "parity.iga"
        arc_path.write_bytes(_build_iga(entries_data))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "IGA"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert be.size == ne.size
                assert bridge_arc.read(be.name) == native_data[ne.name]
