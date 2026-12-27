"""Tests for Native QLIE PACK/QLIE archive format decoder."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE, BinaryReader
from garex.backends.native.formats.qlie import decompress_qlie_1pc
from garex.errors import CorruptArchiveError, EncryptedArchiveError, UnsupportedFormatError


def _encrypt_qlie_name(name: str, *, version: int = 2, name_key: int = 0xC4) -> bytes:
    raw = bytearray(name.encode("cp932"))
    if version == 1:
        key = name_key ^ 0x3E
    else:
        key = len(raw) + (name_key ^ 0x3E)
    for k in range(len(raw)):
        raw[k] ^= (((k + 1) ^ key) + k + 1) & 0xFF
    return bytes(raw)


def _encode_1pc_literal_block(payload: bytes, *, is_16bit: bool = False) -> bytes:
    """Encode raw bytes as a valid 1PC\\xff literal-only stream (no pair substitutions)."""
    out = bytearray(b"1PC\xff")
    flags = 1 if is_16bit else 0
    out.extend(struct.pack("<II", flags, len(payload)))
    # Skip entries 0..127 (255 -> step 128), emit literal entry 128,
    # then skip 129..255 (254 -> step 127 => i=256, break).
    out.append(255)
    out.append(128)
    out.append(254)
    if is_16bit:
        out.extend(struct.pack("<H", len(payload)))
    else:
        out.extend(struct.pack("<I", len(payload)))
    out.extend(payload)
    return bytes(out)


def _encode_1pc_pair_stream(payload: bytes) -> bytes:
    """Encode a stream using a simple byte-pair dictionary entry (0xFE -> 0x41, 0x42)."""
    # Replace b"AB" with b"\xfe"
    compressed = payload.replace(b"AB", b"\xfe")
    out = bytearray(b"1PC\xff")
    out.extend(struct.pack("<II", 0, len(payload)))
    # Skip 0..127 (255 -> i=128), emit literal 128 (i=129),
    # skip 129..253 (252 -> step 125 => i=254=0xFE), then emit node 0xFE = ('A', 'B') (i=255).
    out.append(255)
    out.append(128)
    out.append(252)
    out.append(ord("A"))
    out.append(ord("B"))
    # Skip remaining 1 entry (0xFF): 128 -> step 1 => i=256, break.
    out.append(128)
    out.extend(struct.pack("<I", len(compressed)))
    out.extend(compressed)
    return bytes(out)


def _build_qlie_archive(
    entries: list[tuple[str, bytes, int, bool, int]],
    *,
    major: int = 2,
    minor: int = 0,
    index_version: int = 2,
    with_hash: bool = True,
) -> bytes:
    """Build a synthetic QLIE archive.

    Each entry tuple is (name, stored_bytes, unpacked_size, is_packed, encryption_method).
    """
    blob = bytearray()
    index = bytearray()

    for name, data, unpacked_size, is_packed, enc_method in entries:
        offset = len(blob)
        blob.extend(data)
        enc_name = _encrypt_qlie_name(name, version=index_version)
        index.extend(struct.pack("<H", len(enc_name)))
        index.extend(enc_name)
        index.extend(struct.pack("<QIIIi", offset, len(data), unpacked_size, int(is_packed), enc_method))
        if with_hash:
            index.extend(struct.pack("<I", 0))

    index_offset = len(blob)
    blob.extend(index)
    sig = f"FilePackVer{major}.{minor}".encode("ascii")
    assert len(sig) == 14
    blob.extend(sig)
    blob.extend(b"\x00\x00")
    blob.extend(struct.pack("<iQ", len(entries), index_offset))
    return bytes(blob)


def test_qlie_registry_and_aliases() -> None:
    fmt = get_native_format("PACK/QLIE")
    assert fmt is not None
    assert fmt.tag == "PACK/QLIE"
    assert get_native_format("QLIE") is fmt
    assert get_native_format("QLIE/PACK") is fmt


def test_qlie_probe_rejects_invalid_and_random_data(tmp_path: Path) -> None:
    native = NativeBackend()
    for idx, payload in enumerate([
        b"",
        b"short",
        b"\x00" * 0x1C,
        b"NOT_QLIE_SIGNATURE_PADDING_0",
        b"FilePackVer2X0\x00\x00\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00",
        b"FilePackVerA.B\x00\x00\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00",
        bytes(range(128)),
    ]):
        path = tmp_path / f"bad_{idx}.pack"
        path.write_bytes(payload)
        assert native.probe(path) is None

    with pytest.raises(UnsupportedFormatError):
        garex.open_archive(tmp_path / "bad_6.pack", backend="native")


def test_qlie_v2_unencrypted_list_and_read_with_1pc(tmp_path: Path) -> None:
    raw_script = b"script_line_1\r\nscript_line_2\r\n"
    pair_payload = b"AB" * 20 + b"XYZ"
    packed_literal = _encode_1pc_literal_block(raw_script, is_16bit=True)
    packed_pair = _encode_1pc_pair_stream(pair_payload)
    plain_data = b"hello unencrypted qlie"

    archive_bytes = _build_qlie_archive([
        ("plain.txt", plain_data, len(plain_data), False, 0),
        ("script\\intro.s", packed_literal, len(raw_script), True, 0),
        ("data\\pairs.bin", packed_pair, len(pair_payload), True, 0),
    ], major=2, minor=0, index_version=2, with_hash=True)

    arc_path = tmp_path / "sample_v2.pack"
    arc_path.write_bytes(archive_bytes)

    with garex.open_archive(arc_path, backend="native") as arc:
        assert arc.format == "PACK/QLIE"
        entries = arc.entries()
        assert len(entries) == 3
        names = [e.name for e in entries]
        assert names == ["plain.txt", "script\\intro.s", "data\\pairs.bin"]
        assert arc.read("plain.txt") == plain_data
        assert arc.read("script\\intro.s") == raw_script
        assert arc.read("data\\pairs.bin") == pair_payload


def test_qlie_v1_unencrypted_without_hash(tmp_path: Path) -> None:
    data = b"v1 plain payload bytes"
    archive_bytes = _build_qlie_archive([
        ("notes.txt", data, len(data), False, 0),
    ], major=1, minor=0, index_version=1, with_hash=False)

    arc_path = tmp_path / "sample_v1.pack"
    arc_path.write_bytes(archive_bytes)

    with garex.open_archive(arc_path, backend="native") as arc:
        assert arc.format == "PACK/QLIE"
        assert arc.read("notes.txt") == data


def test_qlie_v1_with_v2_index_layout_fallback(tmp_path: Path) -> None:
    data = b"v1 archive with v2 hash layout"
    archive_bytes = _build_qlie_archive([
        ("dir\\file.dat", data, len(data), False, 0),
    ], major=1, minor=0, index_version=2, with_hash=True)

    arc_path = tmp_path / "sample_v1_v2layout.pack"
    arc_path.write_bytes(archive_bytes)

    with garex.open_archive(arc_path, backend="native") as arc:
        assert arc.format == "PACK/QLIE"
        assert arc.read("dir\\file.dat") == data


def test_qlie_v3_raises_encrypted_archive_error(tmp_path: Path) -> None:
    data = b"encrypted placeholder"
    archive_bytes = _build_qlie_archive([
        ("secret.bin", data, len(data), False, 1),
    ], major=3, minor=0, index_version=2, with_hash=True)

    arc_path = tmp_path / "sample_v3.pack"
    arc_path.write_bytes(archive_bytes)

    with pytest.raises(EncryptedArchiveError, match=r"key\.fkey"):
        garex.open_archive(arc_path, backend="native")


def test_qlie_encrypted_entry_flag_raises_encrypted_archive_error(tmp_path: Path) -> None:
    data = b"encrypted entry bytes"
    archive_bytes = _build_qlie_archive([
        ("plain.txt", b"ok", 2, False, 0),
        ("locked.bin", data, len(data), False, 1),
    ], major=2, minor=0, index_version=2, with_hash=True)

    arc_path = tmp_path / "partial_enc.pack"
    arc_path.write_bytes(archive_bytes)

    with garex.open_archive(arc_path, backend="native") as arc:
        assert arc.read("plain.txt") == b"ok"
        with pytest.raises(EncryptedArchiveError, match=r"key\.fkey|bridge"):
            arc.read("locked.bin")


def test_qlie_corrupt_bounds_raise_corrupt_archive_error(tmp_path: Path) -> None:
    # Valid tail signature but bogus index offset past end of file
    bad_tail = b"\x00" * 16 + b"FilePackVer2.0\x00\x00" + struct.pack("<iQ", 1, 999999)
    arc_path = tmp_path / "bad_offset.pack"
    arc_path.write_bytes(bad_tail)

    with pytest.raises(CorruptArchiveError):
        fmt = get_native_format("PACK/QLIE")
        assert fmt is not None
        with open(arc_path, "rb") as f:
            fmt.list_entries(BinaryReader(f, name=arc_path.name), arc_path)


def test_qlie_1pc_rejects_bomb_and_malformed_streams() -> None:
    # Bad magic
    with pytest.raises(CorruptArchiveError):
        decompress_qlie_1pc(b"NOPE\x00\x00\x00\x00\x00\x00\x00\x00")

    # Truncated header
    with pytest.raises(CorruptArchiveError):
        decompress_qlie_1pc(b"1PC\xff\x00\x00")

    # Decompression bomb (declared output_length exceeds max_size)
    bomb_header = b"1PC\xff" + struct.pack("<II", 0, DEFAULT_MAX_DECOMPRESS_SIZE + 1)
    with pytest.raises(CorruptArchiveError):
        decompress_qlie_1pc(bomb_header)

    # Negative output_length
    neg_header = b"1PC\xff" + struct.pack("<Ii", 0, -10)
    with pytest.raises(CorruptArchiveError):
        decompress_qlie_1pc(neg_header)

    # Truncated dictionary stream
    trunc_dict = b"1PC\xff" + struct.pack("<II", 0, 4) + b"\x00"
    with pytest.raises(CorruptArchiveError):
        decompress_qlie_1pc(trunc_dict)

    # Self-referential node causing stack overflow (node0[0] = 0? No: node0[1] = 1 is leaf;
    # set node0[0] = 1, node1[0] = 0, node0[1] = 0, node1[1] = 1 to force cycle)
    cycle = bytearray(b"1PC\xff")
    cycle.extend(struct.pack("<II", 0, 8))
    cycle.append(1)  # count=1 -> read 2 entries (i=0, i=1)
    cycle.extend(bytes([1, 0, 0, 1]))  # node0[0]=1, node1[0]=0, node0[1]=0, node1[1]=1
    cycle.append(255)  # skip 128 -> i=130
    cycle.append(253)  # skip 126 -> i=256
    cycle.extend(struct.pack("<I", 1))
    cycle.append(0)  # expand node 0 forever until stack overflow
    with pytest.raises(CorruptArchiveError):
        decompress_qlie_1pc(bytes(cycle))
