"""Integration tests for core pure-Python script decoders."""

from __future__ import annotations

from pathlib import Path

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.script_base import (
    get_native_script_decoder,
    list_native_script_decoders,
)
from garex.errors import CorruptArchiveError


def test_core_scripts_registered() -> None:
    tags = {d.tag for d in list_native_script_decoders()}
    for tag in ("TXT", "SCR", "DAT/GENERIC", "ISD", "NScripter", "DSM/UTAGE"):
        assert tag in tags


def test_txt_script_utf8_and_cp932(tmp_path: Path) -> None:
    dec = get_native_script_decoder("TXT")
    assert dec is not None
    p = tmp_path / "story.txt"
    p.write_text("こんにちは、世界！\n", encoding="utf-8", newline="\n")
    with BinaryReader.open_file(p) as r:
        assert dec.probe(r) is True
        meta = dec.read_meta(r)
        assert meta.encoding == "utf-8"
        out = dec.decode(r)
        assert out.text == "こんにちは、世界！\n"


def test_nscripter_xor_84_decode(tmp_path: Path) -> None:
    dec = get_native_script_decoder("NScripter")
    assert dec is not None
    plain = "*define\ncaption \"テスト\"\n".encode("cp932")
    encrypted = bytes(b ^ 0x84 for b in plain)
    p = tmp_path / "nscript.dat"
    p.write_bytes(encrypted)
    with BinaryReader.open_file(p) as r:
        assert dec.probe(r) is True
        out = dec.decode(r)
        assert out.data == plain
        assert out.text is not None and "テスト" in out.text


def test_scr_isd_dsm_dat_generic_roundtrip(tmp_path: Path) -> None:
    for tag, fname, payload in [
        ("SCR", "a.scr", b"\x01\x02\x03\x04"),
        ("ISD", "b.isd", b"ISD\x00hello"),
        ("DSM/UTAGE", "c.dsm", b"*start\nhello\n"),
        ("DAT/GENERIC", "d.dat", b"rawdata"),
    ]:
        dec = get_native_script_decoder(tag)
        assert dec is not None
        p = tmp_path / fname
        p.write_bytes(payload)
        with BinaryReader.open_file(p) as r:
            meta = dec.read_meta(r)
            assert meta.byte_length == len(payload)
            out = dec.decode(r)
            assert out.data == payload


def test_empty_nscripter_raises_corrupt(tmp_path: Path) -> None:
    dec = get_native_script_decoder("NScripter")
    assert dec is not None
    p = tmp_path / "nscript.dat"
    p.write_bytes(b"")
    with BinaryReader.open_file(p) as r:
        with pytest.raises(CorruptArchiveError):
            dec.decode(r)
