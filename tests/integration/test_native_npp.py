"""Integration and unit tests for pure-Python Nitro+ NPP (.npp) archive decoder."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError, UnsupportedFormatError

NPP_MAGIC = b"nitP"
NPP_HEADER_SIZE = 8
NPP_ENTRY_SIZE = 0x90


def _lzss_encode_literals(data: bytes) -> bytes:
    """Encode bytes as valid Okumura 1989 LZSS stream using literal chunks (flag = 0xFF)."""
    out = bytearray()
    for i in range(0, len(data), 8):
        chunk = data[i : i + 8]
        flag = (1 << len(chunk)) - 1
        out.append(flag)
        out.extend(chunk)
    return bytes(out)


def _lzss_encode_repeat(byte_val: int, count: int) -> bytes:
    """Encode a repeated-byte run using valid Okumura 1989 LZSS tokens."""
    if count == 0:
        return b""
    tokens: list[tuple[bool, bytes]] = [(True, bytes([byte_val]))]
    remaining = count - 1
    while remaining > 0:
        if remaining >= 3:
            run = min(remaining, 18)
            remaining -= run
            tokens.append((False, bytes((0xEE, 0xF0 | (run - 3)))))
        else:
            tokens.append((True, bytes([byte_val])))
            remaining -= 1

    out = bytearray()
    for i in range(0, len(tokens), 8):
        group = tokens[i : i + 8]
        flag = 0
        payload = bytearray()
        for bit_idx, (is_lit, tok_bytes) in enumerate(group):
            if is_lit:
                flag |= 1 << bit_idx
            payload.extend(tok_bytes)
        out.append(flag)
        out.extend(payload)
    return bytes(out)


def _build_npp(entries: list[tuple[str, str, bytes, bool]]) -> bytes:
    """Construct a synthetic Nitro+ .npp archive.

    Each entry tuple is ``(subdir, name, plain_data, is_packed)``.
    """
    count = len(entries)
    data_offset = NPP_HEADER_SIZE + count * NPP_ENTRY_SIZE
    header = bytearray(data_offset)
    header[0:4] = NPP_MAGIC
    struct.pack_into("<i", header, 4, count)

    payload = bytearray()
    cursor = data_offset
    index_pos = NPP_HEADER_SIZE

    for subdir, name, plain_data, is_packed in entries:
        stored = _lzss_encode_repeat(plain_data[0], len(plain_data)) if (
            is_packed and plain_data and len(set(plain_data)) == 1
        ) else (_lzss_encode_literals(plain_data) if is_packed else plain_data)

        struct.pack_into(
            "<IIIhH",
            header,
            index_pos,
            cursor,
            len(stored),
            len(plain_data),
            1 if is_packed else 0,
            0,
        )
        subdir_bytes = subdir.encode("cp932")
        name_bytes = name.encode("cp932")
        assert len(subdir_bytes) < 0x40
        assert len(name_bytes) < 0x40
        header[index_pos + 0x10 : index_pos + 0x10 + len(subdir_bytes)] = subdir_bytes
        header[index_pos + 0x50 : index_pos + 0x50 + len(name_bytes)] = name_bytes

        payload.extend(stored)
        cursor += len(stored)
        index_pos += NPP_ENTRY_SIZE

    return bytes(header + payload)


class TestNativeNpp:
    """Test suite for Nitro+ NPP native archive format."""

    def test_format_registration_and_aliases(self) -> None:
        fmt = get_native_format("NPP")
        assert fmt is not None
        assert fmt.tag == "NPP"
        assert "npp" in fmt.extensions
        assert fmt.can_write is False
        assert get_native_format("NITRO/NPP") is fmt

    def test_probe_rejects_invalid_headers(self, tmp_path: Path) -> None:
        fmt = get_native_format("NPP")
        assert fmt is not None

        # Wrong magic
        bad_magic = tmp_path / "bad.npp"
        bad_magic.write_bytes(b"NOPE" + struct.pack("<i", 1) + b"\x00" * NPP_ENTRY_SIZE)
        with BinaryReader.open_file(bad_magic) as reader:
            assert fmt.probe(reader) is False

        # Truncated header
        tiny = tmp_path / "tiny.npp"
        tiny.write_bytes(b"nitP\x01\x00")
        with BinaryReader.open_file(tiny) as reader:
            assert fmt.probe(reader) is False

        # Zero count
        zero = tmp_path / "zero.npp"
        zero.write_bytes(NPP_MAGIC + struct.pack("<i", 0))
        with BinaryReader.open_file(zero) as reader:
            assert fmt.probe(reader) is False

        # Count table extends beyond EOF
        short = tmp_path / "short.npp"
        short.write_bytes(NPP_MAGIC + struct.pack("<i", 5) + b"\x00" * 32)
        with BinaryReader.open_file(short) as reader:
            assert fmt.probe(reader) is False

        # Valid entry placement probes True
        valid = _build_npp([("script", "main.nss", b"hello", False)])
        with BinaryReader(valid, name="valid.npp") as reader:
            assert fmt.probe(reader) is True

    def test_synthetic_npp_open_list_read(self, tmp_path: Path) -> None:
        raw_script = b"// nitro+ script\r\nscene start {}\r\n"
        packed_blob = b"A" * 128
        packed_literals = b"Nitro+LZSS!"
        empty_data = b""

        arc_path = tmp_path / "data.npp"
        arc_path.write_bytes(
            _build_npp(
                [
                    ("script", "start.nss", raw_script, False),
                    ("cg\\bg", "white.bin", packed_blob, True),
                    ("", "root.txt", packed_literals, True),
                    ("misc", "empty.dat", empty_data, False),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "NPP"
            assert len(arc) == 4
            entries = arc.entries()
            assert [e.name for e in entries] == [
                "script/start.nss",
                "cg/bg/white.bin",
                "root.txt",
                "misc/empty.dat",
            ]
            assert entries[0].is_packed is False
            assert entries[0].packed_size is None
            assert entries[0].size == len(raw_script)

            assert entries[1].is_packed is True
            assert entries[1].size == len(packed_blob)
            assert entries[1].packed_size is not None
            assert entries[1].packed_size < len(packed_blob)

            assert entries[2].size == len(packed_literals)
            assert entries[2].packed_size is not None

            assert entries[3].size == 0

            assert arc.read("script/start.nss") == raw_script
            assert arc.read("cg/bg/white.bin") == packed_blob
            assert arc.read("root.txt") == packed_literals
            assert arc.read("misc/empty.dat") == b""

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = get_native_format("NPP")
        assert fmt is not None

        # Invalid signature
        bad_sig = tmp_path / "bad_sig.npp"
        bad_sig.write_bytes(b"XXXX" + struct.pack("<i", 1) + b"\x00" * NPP_ENTRY_SIZE)
        with BinaryReader.open_file(bad_sig) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_sig)

        # Negative count
        neg = tmp_path / "neg.npp"
        neg.write_bytes(NPP_MAGIC + struct.pack("<i", -1) + b"\x00" * NPP_ENTRY_SIZE)
        with BinaryReader.open_file(neg) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, neg)

        # Excessive count
        huge = tmp_path / "huge.npp"
        huge.write_bytes(NPP_MAGIC + struct.pack("<i", 0x50000) + b"\x00" * NPP_ENTRY_SIZE)
        with BinaryReader.open_file(huge) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, huge)

        # Index table truncated
        trunc = tmp_path / "trunc.npp"
        trunc.write_bytes(NPP_MAGIC + struct.pack("<i", 2) + b"\x00" * NPP_ENTRY_SIZE)
        with BinaryReader.open_file(trunc) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc)

        # Entry offset overlaps index table
        bad_off = bytearray(NPP_HEADER_SIZE + NPP_ENTRY_SIZE + 16)
        bad_off[0:4] = NPP_MAGIC
        struct.pack_into("<i", bad_off, 4, 1)
        struct.pack_into("<IIIhH", bad_off, NPP_HEADER_SIZE, 16, 4, 4, 0, 0)
        bad_off[NPP_HEADER_SIZE + 0x50 : NPP_HEADER_SIZE + 0x55] = b"a.bin"
        bad_off_path = tmp_path / "bad_off.npp"
        bad_off_path.write_bytes(bytes(bad_off))
        with BinaryReader.open_file(bad_off_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_off_path)

        # Entry extends beyond EOF
        bad_len = bytearray(NPP_HEADER_SIZE + NPP_ENTRY_SIZE + 4)
        bad_len[0:4] = NPP_MAGIC
        struct.pack_into("<i", bad_len, 4, 1)
        struct.pack_into(
            "<IIIhH", bad_len, NPP_HEADER_SIZE, NPP_HEADER_SIZE + NPP_ENTRY_SIZE, 64, 64, 0, 0
        )
        bad_len[NPP_HEADER_SIZE + 0x50 : NPP_HEADER_SIZE + 0x55] = b"b.bin"
        bad_len_path = tmp_path / "bad_len.npp"
        bad_len_path.write_bytes(bytes(bad_len))
        with BinaryReader.open_file(bad_len_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_len_path)

        # Empty filename
        no_name = bytearray(NPP_HEADER_SIZE + NPP_ENTRY_SIZE + 8)
        no_name[0:4] = NPP_MAGIC
        struct.pack_into("<i", no_name, 4, 1)
        struct.pack_into(
            "<IIIhH", no_name, NPP_HEADER_SIZE, NPP_HEADER_SIZE + NPP_ENTRY_SIZE, 4, 4, 0, 0
        )
        no_name_path = tmp_path / "no_name.npp"
        no_name_path.write_bytes(bytes(no_name))
        with BinaryReader.open_file(no_name_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, no_name_path)

    @pytest.mark.bridge
    def test_differential_bridge_match(self, tmp_path: Path) -> None:
        raw_script = b"// bridge differential check\r\n"
        packed_blob = b"Z" * 96
        arc_path = tmp_path / "diff.npp"
        arc_path.write_bytes(
            _build_npp(
                [
                    ("script", "diff.nss", raw_script, False),
                    ("cg", "solid.bin", packed_blob, True),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_names = [e.name for e in native_arc.entries()]
            native_payloads = {name: native_arc.read(name) for name in native_names}

        try:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert bridge_arc.format == "NPP"
                bridge_names = [e.name.replace("\\", "/") for e in bridge_arc.entries()]
                assert bridge_names == native_names
                for entry in bridge_arc.entries():
                    norm = entry.name.replace("\\", "/")
                    assert (
                        hashlib.sha256(bridge_arc.read(entry.name)).hexdigest()
                        == hashlib.sha256(native_payloads[norm]).hexdigest()
                    )
        except UnsupportedFormatError:
            pytest.skip("GARbro bridge does not expose NPP in this environment")
