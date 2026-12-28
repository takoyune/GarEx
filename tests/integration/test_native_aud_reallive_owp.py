"""Integration tests for the pure-Python RealLive OWP audio decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.audio.reallive_owp import OwpAudioDecoder
from garex.backends.native.audio_base import (
    get_native_audio_decoder,
    probe_native_audio,
)
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

_XOR_KEY = 0x39


def _xor_encode(data: bytes) -> bytes:
    return bytes(b ^ _XOR_KEY for b in data)


def _make_ogg_vorbis_page(
    *,
    channels: int = 2,
    sample_rate: int = 44100,
    trailing: bytes = b"",
) -> bytes:
    """Build a minimal Ogg Vorbis BOS identification header page."""
    vorbis_id = struct.pack(
        "<B6sIBIiiiBB",
        0x01,
        b"vorbis",
        0,  # vorbis_version
        channels,
        sample_rate,
        0,  # bitrate_maximum
        128000,  # bitrate_nominal
        0,  # bitrate_minimum
        0x8B,  # blocksize
        0x01,  # framing_flag
    )
    page_header = struct.pack(
        "<4sBBQIIIBB",
        b"OggS",
        0,  # version
        0x02,  # BOS flag
        0,  # granule_position
        0x12345678,  # serial_number
        0,  # page_sequence_number
        0,  # crc (not checked by OWP wrapper)
        1,  # page_segments
        len(vorbis_id),
    )
    return page_header + vorbis_id + trailing


def test_registry_discovery_and_probe() -> None:
    dec = get_native_audio_decoder("OWP")
    assert dec is not None
    assert isinstance(dec, OwpAudioDecoder)
    assert dec.tag == "OWP"
    assert dec.aliases == ()

    owp_bytes = _xor_encode(_make_ogg_vorbis_page())
    reader = BinaryReader(owp_bytes, name="sample.owp")
    assert probe_native_audio(reader) is dec
    assert dec.probe(reader) is True


def test_invalid_signature_rejected() -> None:
    dec = OwpAudioDecoder()
    bad = BinaryReader(b"RIFF" + b"\x00" * 40, name="not_owp.wav")
    assert dec.probe(bad) is False
    with pytest.raises(CorruptArchiveError, match="Invalid OWP signature"):
        dec.read_meta(bad)
    with pytest.raises(CorruptArchiveError, match="Invalid OWP signature"):
        dec.decode(bad)


def test_truncated_and_corrupt_streams_raise() -> None:
    dec = OwpAudioDecoder()
    for payload in (b"", b"\x76\x5e", _xor_encode(b"OggS" + b"\x00" * 10)):
        reader = BinaryReader(payload, name="trunc.owp")
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(reader)
        with pytest.raises(CorruptArchiveError):
            dec.decode(reader)


def test_read_meta_and_decode_vorbis_roundtrip() -> None:
    ogg_bytes = _make_ogg_vorbis_page(
        channels=2,
        sample_rate=48000,
        trailing=b"OggS-fake-audio-payload",
    )
    owp_bytes = _xor_encode(ogg_bytes)
    reader = BinaryReader(owp_bytes, name="bgm01.owp")
    dec = OwpAudioDecoder()

    meta = dec.read_meta(reader)
    assert meta.format == "OWP"
    assert meta.container == "ogg"
    assert meta.sample_rate == 48000
    assert meta.channels == 2
    assert meta.bits_per_sample == 0

    decoded = dec.decode(reader)
    assert decoded.format == "OWP"
    assert decoded.container == "ogg"
    assert decoded.sample_rate == 48000
    assert decoded.channels == 2
    assert decoded.bits_per_sample == 0
    assert decoded.data == ogg_bytes


def test_non_vorbis_ogg_defaults_metadata_to_zero() -> None:
    opus_like = b"OggS" + b"\x00" * 22 + b"\x08OpusHead" + b"\x00" * 12
    reader = BinaryReader(_xor_encode(opus_like), name="voice.owp")
    dec = OwpAudioDecoder()

    meta = dec.read_meta(reader)
    assert meta.format == "OWP"
    assert meta.container == "ogg"
    assert meta.sample_rate == 0
    assert meta.channels == 0

    decoded = dec.decode(reader)
    assert decoded.data == opus_like
