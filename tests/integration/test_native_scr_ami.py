"""Integration tests for pure-Python SCR/AMI script decoder."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.script_base import (
    get_native_script_decoder,
    list_native_script_decoders,
    probe_native_script,
)
from garex.errors import CorruptArchiveError

_SCR_MAGIC = b"SCR\x00"


def _build_scr_ami(lines: list[tuple[int, str]], script_type: int = 1) -> bytes:
    """Build a synthetic SCR/AMI binary script matching GARbro ScrFormat.Write."""
    header = struct.pack("<III", 0x00524353, script_type, len(lines))
    index_size = len(lines) * 12
    data_start = len(header) + index_size
    index_parts: list[bytes] = []
    payload_parts: list[bytes] = []
    cursor = data_start
    for line_id, text in lines:
        encoded = text.encode("cp932")
        index_parts.append(struct.pack("<IiI", cursor, len(encoded), line_id))
        payload_parts.append(encoded + b"\x00")
        cursor += len(encoded) + 1
    return header + b"".join(index_parts) + b"".join(payload_parts)


def test_scr_ami_registered() -> None:
    tags = {d.tag for d in list_native_script_decoders()}
    assert "SCR/AMI" in tags
    dec = get_native_script_decoder("SCR/AMI")
    assert dec is not None
    assert dec.tag == "SCR/AMI"


def test_scr_ami_synthetic_read_meta_and_decode(tmp_path: Path) -> None:
    lines = [
        (0x00000001, "こんにちは、世界！"),
        (0x0000002A, "マブラヴ"),
        (0x00000100, "Hello, AMI!"),
    ]
    payload = _build_scr_ami(lines, script_type=7)
    path = tmp_path / "00000001.scr"
    path.write_bytes(payload)

    dec = get_native_script_decoder("SCR/AMI")
    assert dec is not None

    with BinaryReader.open_file(path) as reader:
        assert dec.probe(reader) is True
        probed = probe_native_script(reader)
        assert probed is not None
        assert probed.tag == "SCR/AMI"

        meta = dec.read_meta(reader)
        assert meta.format == "SCR/AMI"
        assert meta.encoding == "cp932"
        assert meta.byte_length == len(payload)
        assert meta.is_binary is True

        decoded = dec.decode(reader)
        assert decoded.format == "SCR/AMI"
        assert decoded.encoding == "cp932"
        assert decoded.data == payload
        assert decoded.text is not None
        assert decoded.text == (
            "00000001: こんにちは、世界！\n"
            "0000002a: マブラヴ\n"
            "00000100: Hello, AMI!"
        )


def test_scr_ami_empty_lines(tmp_path: Path) -> None:
    payload = _build_scr_ami([], script_type=0)
    path = tmp_path / "empty.scr"
    path.write_bytes(payload)

    dec = get_native_script_decoder("SCR/AMI")
    assert dec is not None
    with BinaryReader.open_file(path) as reader:
        assert dec.probe(reader) is True
        meta = dec.read_meta(reader)
        assert meta.byte_length == 12
        decoded = dec.decode(reader)
        assert decoded.text == ""
        assert decoded.data == payload


def test_scr_ami_invalid_signature_rejected(tmp_path: Path) -> None:
    bad = b"BAD\x00" + struct.pack("<II", 0, 0)
    path = tmp_path / "bad.scr"
    path.write_bytes(bad)

    dec = get_native_script_decoder("SCR/AMI")
    assert dec is not None
    with BinaryReader.open_file(path) as reader:
        assert dec.probe(reader) is False
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(reader)
        with pytest.raises(CorruptArchiveError):
            dec.decode(reader)


def test_scr_ami_truncated_header_rejected(tmp_path: Path) -> None:
    path = tmp_path / "short.scr"
    path.write_bytes(_SCR_MAGIC + b"\x00\x00")

    dec = get_native_script_decoder("SCR/AMI")
    assert dec is not None
    with BinaryReader.open_file(path) as reader:
        assert dec.probe(reader) is False
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(reader)
        with pytest.raises(CorruptArchiveError):
            dec.decode(reader)


def test_scr_ami_index_overflow_rejected(tmp_path: Path) -> None:
    # Claims 100 entries (1200 bytes) in a 12-byte file
    bad = struct.pack("<III", 0x00524353, 0, 100)
    path = tmp_path / "overflow.scr"
    path.write_bytes(bad)

    dec = get_native_script_decoder("SCR/AMI")
    assert dec is not None
    with BinaryReader.open_file(path) as reader:
        assert dec.probe(reader) is False
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(reader)
        with pytest.raises(CorruptArchiveError):
            dec.decode(reader)


@pytest.mark.parametrize(
    ("offset", "size"),
    [
        (999, 4),   # offset >= file_length
        (24, -1),   # negative size
        (24, 100),  # offset + size > file_length
    ],
)
def test_scr_ami_corrupt_entry_bounds_rejected(
    tmp_path: Path, offset: int, size: int
) -> None:
    header = struct.pack("<III", 0x00524353, 0, 1)
    entry = struct.pack("<IiI", offset, size, 1)
    body = b"abcd\x00"
    path = tmp_path / "corrupt_entry.scr"
    path.write_bytes(header + entry + body)

    dec = get_native_script_decoder("SCR/AMI")
    assert dec is not None
    with BinaryReader.open_file(path) as reader:
        with pytest.raises(CorruptArchiveError):
            dec.decode(reader)
