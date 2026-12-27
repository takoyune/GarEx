"""Unit tests for security hardening and stateless native decoders (P1)."""

from __future__ import annotations

import bz2
import io
import os
import pickle
import struct
import zlib
from pathlib import Path

import pytest

from garex.backends.native.binary import (
    BinaryReader,
    safe_bz2_decompress,
    safe_zlib_decompress,
)
from garex.backends.native.formats.nscripter import NsaFormat
from garex.backends.native.formats.rpa import RpaFormat
from garex.backends.native.formats.xp3 import (
    SEC_ADLR,
    SEC_FILE,
    SEC_INFO,
    SEC_SEGM,
    XP3_MAGIC,
    Xp3Format,
)
from garex.errors import CorruptArchiveError, EncryptedArchiveError
from garex.models import Entry


class _MaliciousPickle:
    def __reduce__(self):
        return (os.system, ("echo pwned",))


def test_rpa_rejects_malicious_pickle_payload(tmp_path: Path) -> None:
    """_SafeRpaUnpickler must reject GLOBAL/REDUCE opcodes with CorruptArchiveError."""
    payload = pickle.dumps({"evil.txt": _MaliciousPickle()}, protocol=2)
    compressed = zlib.compress(payload)
    key = 0x42424242
    header = f"RPA-3.0 {34:016x} {key:08x}\n".encode("ascii")
    assert len(header) == 34

    rpa_path = tmp_path / "malicious.rpa"
    rpa_path.write_bytes(header + compressed)

    fmt = RpaFormat()
    with BinaryReader.open_file(rpa_path) as reader:
        with pytest.raises(CorruptArchiveError):
            fmt.list_entries(reader, rpa_path)


def test_safe_zlib_decompress_rejects_bomb_and_corrupt() -> None:
    bomb = zlib.compress(b"A" * 4096)
    with pytest.raises(CorruptArchiveError, match="exceeds"):
        safe_zlib_decompress(bomb, max_size=1024)

    with pytest.raises(CorruptArchiveError, match="max_size"):
        safe_zlib_decompress(bomb, max_size=0)

    with pytest.raises(CorruptArchiveError):
        safe_zlib_decompress(b"not valid zlib data")


def test_safe_bz2_decompress_rejects_bomb_and_corrupt() -> None:
    bomb = bz2.compress(b"B" * 4096)
    with pytest.raises(CorruptArchiveError, match="exceeds"):
        safe_bz2_decompress(bomb, max_size=1024)

    with pytest.raises(CorruptArchiveError, match="max_size"):
        safe_bz2_decompress(bomb, max_size=0)

    with pytest.raises(CorruptArchiveError):
        safe_bz2_decompress(b"not valid bz2 data")


def test_xp3_encrypted_flag_raises_encrypted_error(tmp_path: Path) -> None:
    name = "secret.txt"
    encoded_name = name.encode("utf-16le")
    info_payload = struct.pack("<IqqH", 0x80000000, 10, 10, len(name)) + encoded_name
    info_sec = struct.pack("<Iq", SEC_INFO, len(info_payload)) + info_payload
    segm_payload = struct.pack("<Iqqq", 0, 19, 10, 10)
    segm_sec = struct.pack("<Iq", SEC_SEGM, len(segm_payload)) + segm_payload
    adlr_payload = struct.pack("<I", 0)
    adlr_sec = struct.pack("<Iq", SEC_ADLR, len(adlr_payload)) + adlr_payload
    file_payload = info_sec + segm_sec + adlr_sec
    raw_index = struct.pack("<Iq", SEC_FILE, len(file_payload)) + file_payload
    comp_index = zlib.compress(raw_index)

    buf = bytearray()
    buf.extend(XP3_MAGIC)
    index_offset = 19 + 10
    buf.extend(struct.pack("<q", index_offset))
    buf.extend(b"0123456789")
    buf.append(1)
    buf.extend(struct.pack("<qq", len(comp_index), len(raw_index)))
    buf.extend(comp_index)

    xp3_path = tmp_path / "encrypted.xp3"
    xp3_path.write_bytes(bytes(buf))

    fmt = Xp3Format()
    with BinaryReader.open_file(xp3_path) as reader:
        with pytest.raises(EncryptedArchiveError):
            fmt.list_entries(reader, xp3_path)


def test_xp3_interleaved_open_read_has_no_cache_collision(tmp_path: Path) -> None:
    f1 = tmp_path / "a.txt"
    f2 = tmp_path / "b.txt"
    f1.write_bytes(b"ALPHA_CONTENT_" * 20)
    f2.write_bytes(b"BETA_CONTENT__" * 20)

    fmt = Xp3Format()
    arc1 = tmp_path / "arc1.xp3"
    arc2 = tmp_path / "arc2.xp3"
    with open(arc1, "wb") as out:
        fmt.create(out, ["a.txt"], base_dir=tmp_path)
    # Use identical entry name in arc2 with different content
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "a.txt").write_bytes(b"SECOND_ARCHIVE_" * 20)
    with open(arc2, "wb") as out:
        fmt.create(out, ["a.txt"], base_dir=sub)

    with BinaryReader.open_file(arc1) as r1, BinaryReader.open_file(arc2) as r2:
        _, e1 = fmt.list_entries(r1, arc1)
        _, e2 = fmt.list_entries(r2, arc2)
        assert fmt.read_entry(r1, e1[0]) == b"ALPHA_CONTENT_" * 20
        assert fmt.read_entry(r2, e2[0]) == b"SECOND_ARCHIVE_" * 20
        assert fmt.read_entry(r1, e1[0]) == b"ALPHA_CONTENT_" * 20
        assert "xp3_segments" in r1.cache
        assert "xp3_segments" in r2.cache
        assert not hasattr(fmt, "_segments_cache")


def test_nsa_interleaved_open_read_is_stateless(tmp_path: Path) -> None:
    d1 = tmp_path / "d1"
    d2 = tmp_path / "d2"
    d1.mkdir()
    d2.mkdir()
    (d1 / "test.txt").write_bytes(b"first nsa archive data")
    (d2 / "test.txt").write_bytes(b"second nsa archive data!")

    fmt = NsaFormat()
    arc1 = tmp_path / "n1.nsa"
    arc2 = tmp_path / "n2.nsa"
    with open(arc1, "wb") as out:
        fmt.create(out, ["test.txt"], base_dir=d1)
    with open(arc2, "wb") as out:
        fmt.create(out, ["test.txt"], base_dir=d2)

    with BinaryReader.open_file(arc1) as r1, BinaryReader.open_file(arc2) as r2:
        _, e1 = fmt.list_entries(r1, arc1)
        _, e2 = fmt.list_entries(r2, arc2)
        assert fmt.read_entry(r1, e1[0]) == b"first nsa archive data"
        assert fmt.read_entry(r2, e2[0]) == b"second nsa archive data!"
        assert "nsa_comp" in r1.cache
        assert "nsa_comp" in r2.cache
        assert not hasattr(fmt, "_compression_map")
