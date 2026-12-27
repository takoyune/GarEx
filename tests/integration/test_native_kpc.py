"""Integration and unit tests for pure-Python KScript KPC (SCRPACK1) archive format."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError, UnsupportedFormatError

KPC_MAGIC = b"SCRPACK1"
HEADER_SIZE = 0x20
ENTRY_SIZE = 0x20
NAME_SIZE = 0x18
INDEX_XOR_KEY = 0x45


def _xor_bytes(data: bytes, key: int = INDEX_XOR_KEY) -> bytes:
    return bytes(b ^ key for b in data)


def _build_kpc(
    entries: list[tuple[str, bytes]],
    *,
    extra_index_pad: int = 0,
) -> bytes:
    """Construct a synthetic KScript KPC (SCRPACK1) archive."""
    count = len(entries)
    index_size = count * ENTRY_SIZE + extra_index_pad
    data_offset = HEADER_SIZE + index_size

    index_buf = bytearray(index_size)
    payload = bytearray()
    offset = data_offset

    for i, (name, data) in enumerate(entries):
        raw_name = name.encode("cp932")
        if not raw_name or len(raw_name) > NAME_SIZE:
            raise ValueError(f"KPC name must be 1..{NAME_SIZE} bytes, got {name!r}")
        struct.pack_into(
            "<24sII",
            index_buf,
            i * ENTRY_SIZE,
            raw_name.ljust(NAME_SIZE, b"\x00"),
            offset,
            len(data),
        )
        payload.extend(data)
        offset += len(data)

    header = struct.pack("<8siI16s", KPC_MAGIC, count, index_size, b"\x00" * 16)
    return header + _xor_bytes(bytes(index_buf)) + bytes(payload)


class TestNativeKpc:
    """Test suite for KScript KPC (SCRPACK1) native archive format."""

    def test_format_registration_and_aliases(self) -> None:
        fmt = get_native_format("KPC")
        assert fmt is not None
        assert fmt.tag == "KPC"
        assert fmt.extensions == ("kpc",)
        assert fmt.aliases == ("KSCRIPT/KPC",)
        assert fmt.can_write is True
        assert get_native_format("KSCRIPT/KPC") is fmt
        assert get_native_format("kscript/kpc") is fmt
        assert get_native_format("kpc") is fmt

    def test_probe_valid_and_invalid(self, tmp_path: Path) -> None:
        fmt = get_native_format("KPC")
        assert fmt is not None

        valid = _build_kpc([("script01.ks", b"hello kscript")])
        with BinaryReader(valid) as reader:
            assert fmt.probe(reader) is True

        # Wrong magic
        with BinaryReader(b"SCRPACK0" + valid[8:]) as reader:
            assert fmt.probe(reader) is False

        # Truncated header
        with BinaryReader(b"SCRPACK1\x01\x00\x00\x00") as reader:
            assert fmt.probe(reader) is False

        # Un-XORed index fails tight probe (empty/garbage name check)
        raw_header = struct.pack("<8siI16s", KPC_MAGIC, 1, ENTRY_SIZE, b"\x00" * 16)
        unxored_idx = struct.pack("<24sII", b"a.txt".ljust(NAME_SIZE, b"\x00"), 0x40, 4)
        with BinaryReader(raw_header + unxored_idx + b"data") as reader:
            assert fmt.probe(reader) is False

        # Random bytes
        rand_path = tmp_path / "random.kpc"
        rand_path.write_bytes(bytes((i * 37) % 256 for i in range(128)))
        with BinaryReader.open_file(rand_path) as reader:
            assert fmt.probe(reader) is False

    def test_synthetic_kpc_open_list_read(self, tmp_path: Path) -> None:
        data1 = b"first-script-payload"
        data2 = b"\x89PNG\r\n\x1a\nfake-image"
        data3 = b""
        arc_path = tmp_path / "sample.kpc"
        arc_path.write_bytes(
            _build_kpc(
                [
                    ("start.ks", data1),
                    ("title.png", data2),
                    ("empty.bin", data3),
                ],
                extra_index_pad=8,
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "KPC"
            assert len(arc) == 3
            entries = arc.entries()
            assert [e.name for e in entries] == ["start.ks", "title.png", "empty.bin"]
            assert all(e.packed_size is None for e in entries)
            assert entries[0].offset == HEADER_SIZE + 3 * ENTRY_SIZE + 8
            assert entries[0].size == len(data1)
            assert entries[1].size == len(data2)
            assert entries[2].size == 0

            assert arc.read("start.ks") == data1
            assert arc.read("title.png") == data2
            assert arc.read("empty.bin") == data3

    def test_create_and_read_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        a_bytes = b"alpha KScript text"
        b_bytes = b"OggS\x00\x02fake-audio"
        (src_dir / "alpha.txt").write_bytes(a_bytes)
        (src_dir / "voice.ogg").write_bytes(b_bytes)

        arc_path = tmp_path / "created.kpc"
        with garex.create_archive(
            arc_path,
            ["alpha.txt", "voice.ogg"],
            base_dir=src_dir,
            format="KPC",
            backend="native",
        ) as created:
            assert created.format == "KPC"
            assert len(created) == 2

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "KPC"
            assert [e.name for e in arc.entries()] == ["alpha.txt", "voice.ogg"]
            assert arc.read("alpha.txt") == a_bytes
            assert arc.read("voice.ogg") == b_bytes

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = get_native_format("KPC")
        assert fmt is not None

        # Empty file list
        with pytest.raises(ValueError):
            with open(tmp_path / "empty.kpc", "wb") as out:
                fmt.create(out, [], base_dir=tmp_path)

        # Name longer than 24 bytes
        long_name = "a" * 25 + ".txt"
        (tmp_path / long_name).write_bytes(b"data")
        with pytest.raises(ValueError):
            with open(tmp_path / "long.kpc", "wb") as out:
                fmt.create(out, [long_name], base_dir=tmp_path)

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = get_native_format("KPC")
        assert fmt is not None

        # Truncated header
        p_trunc = tmp_path / "trunc.kpc"
        p_trunc.write_bytes(b"SCRPACK1\x01")
        with BinaryReader.open_file(p_trunc) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_trunc)

        # Invalid magic
        p_magic = tmp_path / "bad_magic.kpc"
        p_magic.write_bytes(struct.pack("<8siI16s", b"BADMAGIC", 1, ENTRY_SIZE, b"\x00" * 16) + b"\x00" * 40)
        with BinaryReader.open_file(p_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_magic)

        # Invalid counts
        for label, count in (("zero", 0), ("neg", -1), ("huge", 0x40000)):
            p = tmp_path / f"{label}.kpc"
            p.write_bytes(struct.pack("<8siI16s", KPC_MAGIC, count, ENTRY_SIZE, b"\x00" * 16) + b"\x00" * 40)
            with BinaryReader.open_file(p) as reader:
                with pytest.raises(CorruptArchiveError):
                    fmt.list_entries(reader, p)

        # index_size smaller than count * ENTRY_SIZE
        p_small_idx = tmp_path / "small_idx.kpc"
        p_small_idx.write_bytes(
            struct.pack("<8siI16s", KPC_MAGIC, 2, ENTRY_SIZE, b"\x00" * 16) + b"\x00" * 40
        )
        with BinaryReader.open_file(p_small_idx) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_small_idx)

        # Index truncated past EOF
        p_idx_eof = tmp_path / "idx_eof.kpc"
        p_idx_eof.write_bytes(
            struct.pack("<8siI16s", KPC_MAGIC, 1, ENTRY_SIZE + 100, b"\x00" * 16) + b"\x00" * ENTRY_SIZE
        )
        with BinaryReader.open_file(p_idx_eof) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_idx_eof)

        # Empty / whitespace name in XORed index
        for label, bad_name in (("empty", b"\x00" * NAME_SIZE), ("spaces", b"   ".ljust(NAME_SIZE, b"\x00"))):
            idx = struct.pack("<24sII", bad_name, HEADER_SIZE + ENTRY_SIZE, 4)
            p_name = tmp_path / f"bad_name_{label}.kpc"
            p_name.write_bytes(
                struct.pack("<8siI16s", KPC_MAGIC, 1, ENTRY_SIZE, b"\x00" * 16) + _xor_bytes(idx) + b"abcd"
            )
            with BinaryReader.open_file(p_name) as reader:
                with pytest.raises(CorruptArchiveError):
                    fmt.list_entries(reader, p_name)

        # Entry overlapping index
        idx_overlap = struct.pack("<24sII", b"ok.bin".ljust(NAME_SIZE, b"\x00"), 0x10, 4)
        p_ov = tmp_path / "overlap.kpc"
        p_ov.write_bytes(
            struct.pack("<8siI16s", KPC_MAGIC, 1, ENTRY_SIZE, b"\x00" * 16) + _xor_bytes(idx_overlap) + b"abcd"
        )
        with BinaryReader.open_file(p_ov) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_ov)

        # Entry extending past EOF
        idx_past = struct.pack("<24sII", b"ok.bin".ljust(NAME_SIZE, b"\x00"), HEADER_SIZE + ENTRY_SIZE, 100)
        p_past = tmp_path / "past_eof.kpc"
        p_past.write_bytes(
            struct.pack("<8siI16s", KPC_MAGIC, 1, ENTRY_SIZE, b"\x00" * 16) + _xor_bytes(idx_past) + b"abcd"
        )
        with BinaryReader.open_file(p_past) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_past)

    @pytest.mark.bridge
    def test_bridge_parity_kpc(self, tmp_path: Path) -> None:
        data1 = b"bridge-kpc-entry-1"
        data2 = b"bridge-kpc-entry-2"
        arc_path = tmp_path / "parity.kpc"
        arc_path.write_bytes(
            _build_kpc(
                [
                    ("scene01.ks", data1),
                    ("bgm01.ogg", data2),
                ]
            )
        )

        try:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert bridge_arc.format == "KPC"
                assert [e.name for e in bridge_arc.entries()] == [
                    "scene01.ks",
                    "bgm01.ogg",
                ]
                assert (
                    hashlib.sha256(bridge_arc.read("scene01.ks")).hexdigest()
                    == hashlib.sha256(data1).hexdigest()
                )
                assert (
                    hashlib.sha256(bridge_arc.read("bgm01.ogg")).hexdigest()
                    == hashlib.sha256(data2).hexdigest()
                )
        except UnsupportedFormatError:
            pytest.skip("GARbro bridge does not support KPC in this environment")
