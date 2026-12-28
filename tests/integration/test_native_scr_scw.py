"""Integration tests for pure-Python GsWin/GsPack SCW script decoder."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.script_base import (
    MAX_SCRIPT_BYTES,
    get_native_script_decoder,
    list_native_script_decoders,
    probe_native_script,
)
from garex.errors import CorruptArchiveError


def test_scw_registered() -> None:
    tags = {d.tag for d in list_native_script_decoders()}
    assert "SCW" in tags
    dec = get_native_script_decoder("SCW")
    assert dec is not None
    assert dec.tag == "SCW"


@pytest.mark.parametrize("magic", [b"SCW ", b"Scw5", b"Scw4"])
def test_scw_synthetic_probe_meta_and_decode(tmp_path: Path, magic: bytes) -> None:
    dec = get_native_script_decoder("SCW")
    assert dec is not None
    payload = magic + b"\x01\x02\x03\x04TEST_SCW_PAYLOAD"
    path = tmp_path / "sample.scw"
    path.write_bytes(payload)

    with BinaryReader.open_file(path) as reader:
        assert dec.probe(reader) is True
        assert probe_native_script(reader) is dec

        meta = dec.read_meta(reader)
        assert meta.format == "SCW"
        assert meta.encoding == "binary"
        assert meta.byte_length == len(payload)
        assert meta.is_binary is True

        decoded = dec.decode(reader)
        assert decoded.format == "SCW"
        assert decoded.encoding == "binary"
        assert decoded.data == payload
        assert decoded.text is None


def test_scw_invalid_signature(tmp_path: Path) -> None:
    dec = get_native_script_decoder("SCW")
    assert dec is not None
    path = tmp_path / "bad.scw"
    path.write_bytes(b"NOPE\x00\x01\x02\x03")

    with BinaryReader.open_file(path) as reader:
        assert dec.probe(reader) is False
        with pytest.raises(CorruptArchiveError, match="invalid signature"):
            dec.read_meta(reader)
        with pytest.raises(CorruptArchiveError, match="invalid signature"):
            dec.decode(reader)


@pytest.mark.parametrize("data", [b"", b"SCW"])
def test_scw_corrupt_too_short(tmp_path: Path, data: bytes) -> None:
    dec = get_native_script_decoder("SCW")
    assert dec is not None
    path = tmp_path / "short.scw"
    path.write_bytes(data)

    with BinaryReader.open_file(path) as reader:
        assert dec.probe(reader) is False
        with pytest.raises(CorruptArchiveError, match="invalid or oversized"):
            dec.read_meta(reader)
        with pytest.raises(CorruptArchiveError, match="invalid or oversized"):
            dec.decode(reader)


def test_scw_corrupt_oversized(tmp_path: Path) -> None:
    dec = get_native_script_decoder("SCW")
    assert dec is not None
    path = tmp_path / "over.scw"
    path.write_bytes(b"SCW \x00\x00\x00\x00")

    with BinaryReader.open_file(path) as reader:
        with patch("garex.backends.native.scripts.gspack_scw.MAX_SCRIPT_BYTES", 4):
            assert MAX_SCRIPT_BYTES > 4
            assert dec.probe(reader) is False
            with pytest.raises(CorruptArchiveError, match="invalid or oversized"):
                dec.read_meta(reader)
            with pytest.raises(CorruptArchiveError, match="invalid or oversized"):
                dec.decode(reader)
