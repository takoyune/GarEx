"""Integration tests for the pure-Python BGM/SOFTPAL audio decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.audio_base import (
    get_native_audio_decoder,
    probe_native_audio,
)
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError


def _make_ogg_vorbis_stream(
    *,
    channels: int = 2,
    sample_rate: int = 44100,
    extra: bytes = b"\x00" * 16,
) -> bytes:
    """Build a minimal synthetic Ogg page containing a Vorbis identification header."""
    vorbis_id = struct.pack(
        "<7sIBIiiiBB",
        b"\x01vorbis",
        0,  # vorbis_version
        channels,
        sample_rate,
        0,  # bitrate_maximum
        128000,  # bitrate_nominal
        0,  # bitrate_minimum
        0xB8,  # blocksize_0/1
        1,  # framing_flag
    )
    segment_table = bytes([len(vorbis_id)])
    ogg_header = struct.pack(
        "<4sBBQIIIB",
        b"OggS",
        0,  # version
        0x02,  # BOS
        0,  # granule_position
        0x12345678,  # serial_number
        0,  # page_sequence
        0,  # crc (dummy)
        len(segment_table),
    )
    return ogg_header + segment_table + vorbis_id + extra


def _make_softpal_bgm(ogg_payload: bytes, loop_timing: bytes = b"\x01\x00\x00\x00\x02\x00\x00\x00") -> bytes:
    assert len(loop_timing) == 8
    return b"BGM " + loop_timing + ogg_payload


def test_registry_lookup_and_probe() -> None:
    dec = get_native_audio_decoder("BGM/SOFTPAL")
    assert dec is not None
    assert dec.tag == "BGM/SOFTPAL"
    assert dec.aliases == ()
    assert dec.extensions == ("ogg",)

    data = _make_softpal_bgm(_make_ogg_vorbis_stream())
    reader = BinaryReader(data, name="track01.ogg")
    assert dec.probe(reader) is True
    assert probe_native_audio(reader) is dec


def test_invalid_signature_rejected() -> None:
    dec = get_native_audio_decoder("BGM/SOFTPAL")
    assert dec is not None

    bad_sig = b"OGG " + b"\x00" * 8 + _make_ogg_vorbis_stream()
    reader = BinaryReader(bad_sig, name="bad_sig.ogg")
    assert dec.probe(reader) is False
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(reader)
    with pytest.raises(CorruptArchiveError):
        dec.decode(reader)


def test_missing_ogg_magic_rejected() -> None:
    dec = get_native_audio_decoder("BGM/SOFTPAL")
    assert dec is not None

    bad_ogg = b"BGM " + b"\x00" * 8 + b"NOPE" + b"\x00" * 32
    reader = BinaryReader(bad_ogg, name="bad_ogg.ogg")
    assert dec.probe(reader) is False
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(reader)
    with pytest.raises(CorruptArchiveError):
        dec.decode(reader)


@pytest.mark.parametrize("payload", [b"", b"BGM ", b"BGM " + b"\x00" * 8 + b"Ogg"])
def test_truncated_header_raises_corrupt(payload: bytes) -> None:
    dec = get_native_audio_decoder("BGM/SOFTPAL")
    assert dec is not None

    reader = BinaryReader(payload, name="trunc.ogg")
    assert dec.probe(reader) is False
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(reader)
    with pytest.raises(CorruptArchiveError):
        dec.decode(reader)


def test_read_meta_and_decode_vorbis() -> None:
    dec = get_native_audio_decoder("BGM/SOFTPAL")
    assert dec is not None

    ogg_stream = _make_ogg_vorbis_stream(channels=2, sample_rate=48000, extra=b"PAYLOAD!")
    bgm_data = _make_softpal_bgm(ogg_stream)
    reader = BinaryReader(bgm_data, name="bgm01.ogg")

    meta = dec.read_meta(reader)
    assert meta.format == "BGM/SOFTPAL"
    assert meta.container == "ogg"
    assert meta.channels == 2
    assert meta.sample_rate == 48000
    assert meta.bits_per_sample == 0
    assert meta.duration_seconds is None

    decoded = dec.decode(reader)
    assert decoded.format == "BGM/SOFTPAL"
    assert decoded.container == "ogg"
    assert decoded.data == ogg_stream
    assert decoded.channels == 2
    assert decoded.sample_rate == 48000
    assert decoded.bits_per_sample == 0


def test_minimal_ogg_without_vorbis_id() -> None:
    dec = get_native_audio_decoder("BGM/SOFTPAL")
    assert dec is not None

    ogg_stream = b"OggS" + b"\x01\x02\x03\x04"
    bgm_data = _make_softpal_bgm(ogg_stream)
    reader = BinaryReader(bgm_data, name="min.ogg")

    meta = dec.read_meta(reader)
    assert meta.container == "ogg"
    assert meta.sample_rate == 0
    assert meta.channels == 0

    decoded = dec.decode(reader)
    assert decoded.container == "ogg"
    assert decoded.data == ogg_stream
    assert decoded.sample_rate == 0
    assert decoded.channels == 0
