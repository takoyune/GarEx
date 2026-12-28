"""Tests for pure-Python Aoi AOG audio decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.audio_base import (
    get_native_audio_decoder,
    list_native_audio_decoders,
    probe_native_audio,
)
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError


def _make_ogg_vorbis_page(
    *,
    channels: int = 2,
    sample_rate: int = 44100,
    extra_payload: bytes = b"",
) -> bytes:
    """Build a minimal synthetic Ogg Vorbis identification page."""
    vorbis_id = (
        b"\x01vorbis"
        + struct.pack("<I", 0)  # version
        + struct.pack("<B", channels)
        + struct.pack("<I", sample_rate)
        + struct.pack("<iii", 0, 128000, 0)  # bitrate min/nom/max
        + b"\xb8\x01"  # blocksize + framing flag
    )
    segment_table = bytes([len(vorbis_id)])
    page_header = (
        b"OggS"
        + b"\x00"  # stream structure version
        + b"\x02"  # BOS flag
        + struct.pack("<q", 0)  # granule position
        + struct.pack("<I", 1)  # bitstream serial number
        + struct.pack("<I", 0)  # page sequence number
        + struct.pack("<I", 0)  # CRC placeholder
        + bytes([len(segment_table)])
        + segment_table
    )
    return page_header + vorbis_id + extra_payload


def _make_aog_standard(ogg_payload: bytes) -> bytes:
    """Build a Layout A AOG stream (OggS at offset 0x2C)."""
    header = bytearray(0x2C)
    header[0:6] = b"AoiOgg"
    return bytes(header) + ogg_payload


def _make_aog_decode(ogg_payload: bytes) -> bytes:
    """Build a Layout B AOG stream ('Decode' at 0x0C, OggS at 0x38)."""
    header = bytearray(0x38)
    header[0:6] = b"AoiOgg"
    header[0x0C:0x12] = b"Decode"
    return bytes(header) + ogg_payload


def test_registry_discovers_aog_decoder() -> None:
    dec = get_native_audio_decoder("AOG")
    assert dec is not None
    assert dec.tag == "AOG"
    assert dec.kind == "audio"
    assert dec.aliases == ()
    assert dec.extensions == ("aog",)
    assert dec in list_native_audio_decoders()


def test_probe_matches_valid_layouts_and_rejects_invalid() -> None:
    dec = get_native_audio_decoder("AOG")
    assert dec is not None

    ogg = _make_ogg_vorbis_page()
    std_data = _make_aog_standard(ogg)
    decode_data = _make_aog_decode(ogg)

    assert dec.probe(BinaryReader(std_data)) is True
    assert probe_native_audio(BinaryReader(std_data)) is dec
    assert dec.probe(BinaryReader(decode_data)) is True
    assert probe_native_audio(BinaryReader(decode_data)) is dec

    # Too short
    assert dec.probe(BinaryReader(b"AoiOgg" + b"\x00" * 10)) is False
    # Wrong magic
    bad_magic = bytearray(std_data)
    bad_magic[0:6] = b"NotOgg"
    assert dec.probe(BinaryReader(bytes(bad_magic))) is False
    # Right magic, missing OggS at 0x2C and no Decode marker
    missing_ogg = bytearray(0x40)
    missing_ogg[0:6] = b"AoiOgg"
    assert dec.probe(BinaryReader(bytes(missing_ogg))) is False
    # OggS at 0x38 without Decode marker at 0x0C
    no_decode_marker = bytearray(0x38)
    no_decode_marker[0:6] = b"AoiOgg"
    assert dec.probe(BinaryReader(bytes(no_decode_marker) + ogg)) is False


def test_decode_and_read_meta_standard_layout() -> None:
    dec = get_native_audio_decoder("AOG")
    assert dec is not None

    ogg = _make_ogg_vorbis_page(channels=2, sample_rate=48000, extra_payload=b"TAIL")
    raw = _make_aog_standard(ogg)

    meta = dec.read_meta(BinaryReader(raw))
    assert meta.format == "AOG"
    assert meta.container == "ogg"
    assert meta.channels == 2
    assert meta.sample_rate == 48000
    assert meta.bits_per_sample == 0

    decoded = dec.decode(BinaryReader(raw))
    assert decoded.format == "AOG"
    assert decoded.container == "ogg"
    assert decoded.channels == 2
    assert decoded.sample_rate == 48000
    assert decoded.bits_per_sample == 0
    assert decoded.data == ogg


def test_decode_and_read_meta_decode_layout() -> None:
    dec = get_native_audio_decoder("AOG")
    assert dec is not None

    ogg = _make_ogg_vorbis_page(channels=1, sample_rate=22050, extra_payload=b"\x01\x02\x03")
    raw = _make_aog_decode(ogg)

    meta = dec.read_meta(BinaryReader(raw))
    assert meta.format == "AOG"
    assert meta.container == "ogg"
    assert meta.channels == 1
    assert meta.sample_rate == 22050

    decoded = dec.decode(BinaryReader(raw))
    assert decoded.format == "AOG"
    assert decoded.container == "ogg"
    assert decoded.data == ogg


def test_decode_minimal_ogg_marker_without_vorbis_id() -> None:
    dec = get_native_audio_decoder("AOG")
    assert dec is not None

    minimal_ogg = b"OggS" + b"\x00" * 16
    raw = _make_aog_standard(minimal_ogg)

    meta = dec.read_meta(BinaryReader(raw))
    assert meta.format == "AOG"
    assert meta.container == "ogg"
    assert meta.channels == 0
    assert meta.sample_rate == 0

    decoded = dec.decode(BinaryReader(raw))
    assert decoded.data == minimal_ogg


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"AoiOgg",
        b"AoiOgg" + b"\x00" * 0x35,  # 0x3B bytes (1 byte short of 0x3C)
        b"BADSIG" + b"\x00" * 0x40,
        b"AoiOgg" + b"\x00" * 0x40,  # missing OggS
        b"AoiOgg" + b"\x00" * 0x06 + b"Decode" + b"\x00" * 0x30,  # Decode present, no OggS at 0x38
    ],
)
def test_invalid_or_truncated_raises_corrupt_archive_error(bad_data: bytes) -> None:
    dec = get_native_audio_decoder("AOG")
    assert dec is not None

    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(bad_data))

    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(bad_data))
