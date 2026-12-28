"""Integration tests for pure-Python AMP/LEAF script decoder."""

from __future__ import annotations

from pathlib import Path

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.script_base import (
    MAX_SCRIPT_BYTES,
    get_native_script_decoder,
    list_native_script_decoders,
)
from garex.errors import CorruptArchiveError


def test_leaf_amp_registered() -> None:
    tags = {d.tag for d in list_native_script_decoders()}
    assert "AMP/LEAF" in tags
    dec = get_native_script_decoder("AMP/LEAF")
    assert dec is not None
    assert dec.description == "Leaf engine internal file"
    assert "amp" in dec.extensions


def test_leaf_amp_probe_rejects_invalid_extension_and_empty(tmp_path: Path) -> None:
    dec = get_native_script_decoder("AMP/LEAF")
    assert dec is not None

    other = tmp_path / "notes.bin"
    other.write_bytes(b"NOT_AMP\x00\x01\x02")
    with BinaryReader.open_file(other) as r:
        assert dec.probe(r) is False

    empty_amp = tmp_path / "empty.amp"
    empty_amp.write_bytes(b"")
    with BinaryReader.open_file(empty_amp) as r:
        assert dec.probe(r) is False

    with BinaryReader(b"\x01\x02\x03\x04") as r:
        assert dec.probe(r) is False


def test_leaf_amp_corrupt_bounds_raise(tmp_path: Path) -> None:
    dec = get_native_script_decoder("AMP/LEAF")
    assert dec is not None

    empty_amp = tmp_path / "empty.amp"
    empty_amp.write_bytes(b"")
    with BinaryReader.open_file(empty_amp) as r:
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(r)
        with pytest.raises(CorruptArchiveError):
            dec.decode(r)

    class _OversizedReader:
        length = MAX_SCRIPT_BYTES + 1
        path = Path("huge.amp")

    with pytest.raises(CorruptArchiveError):
        dec.read_meta(_OversizedReader())  # type: ignore[arg-type]
    with pytest.raises(CorruptArchiveError):
        dec.decode(_OversizedReader())  # type: ignore[arg-type]


def test_leaf_amp_synthetic_read_meta_and_decode(tmp_path: Path) -> None:
    dec = get_native_script_decoder("AMP/LEAF")
    assert dec is not None

    payload = b"AMP_SYNTH\x00\x01\x02\x03\xff"
    amp_file = tmp_path / "internal.amp"
    amp_file.write_bytes(payload)

    with BinaryReader.open_file(amp_file) as r:
        assert dec.probe(r) is True
        meta = dec.read_meta(r)
        assert meta.format == "AMP/LEAF"
        assert meta.encoding == "binary"
        assert meta.byte_length == len(payload)
        assert meta.is_binary is True

        decoded = dec.decode(r)
        assert decoded.format == "AMP/LEAF"
        assert decoded.encoding == "binary"
        assert decoded.data == payload
        assert decoded.text is None
