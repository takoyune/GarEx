"""Integration tests for the pure-Python Bruns UM3 audio decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.audio.bruns_um3 import Um3AudioDecoder
from garex.backends.native.audio_base import (
    get_native_audio_decoder,
    probe_native_audio,
)
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

_XOR_KEY = 0xFF
_XOR_LIMIT = 0x800


def _um3_encode(data: bytes) -> bytes:
    head = bytes(b ^ _XOR_KEY for b in data[:_XOR_LIMIT])
    return head + data[_XOR_LIMIT:]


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
        0,  # crc (not checked by UM3 wrapper)
        1,  # page_segments
        len(vorbis_id),
    )
    return page_header + vorbis_id + trailing


def test_registry_discovery_and_probe() -> None:
    dec = get_native_audio_decoder("UM3")
    assert dec is not None
    assert isinstance(dec, Um3AudioDecoder)
    assert dec.tag == "UM3"
    assert dec.aliases == ()

    um3_bytes = _um3_encode(_make_ogg_vorbis_page())
    reader = BinaryReader(um3_bytes, name="sample.um3")
    assert probe_native_audio(reader) is dec
    assert dec.probe(reader) is True


def test_invalid_signature_rejected() -> None:
    dec = Um3AudioDecoder()
    bad = BinaryReader(b"RIFF" + b"\x00" * 40, name="not_um3.wav")
    assert dec.probe(bad) is False
    with pytest.raises(CorruptArchiveError, match="Invalid UM3 signature"):
        dec.read_meta(bad)
    with pytest.raises(CorruptArchiveError, match="Invalid UM3 signature"):
        dec.decode(bad)


def test_truncated_and_corrupt_streams_raise() -> None:
    dec = Um3AudioDecoder()
    for payload in (b"", b"\xb0\x98", _um3_encode(b"OggS" + b"\x00" * 10)):
        reader = BinaryReader(payload, name="trunc.um3")
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(reader)
        with pytest.raises(CorruptArchiveError):
            dec.decode(reader)


def test_read_meta_and_decode_vorbis_short_roundtrip() -> None:
    ogg_bytes = _make_ogg_vorbis_page(
        channels=2,
        sample_rate=48000,
        trailing=b"OggS-fake-audio-payload",
    )
    assert len(ogg_bytes) < _XOR_LIMIT
    reader = BinaryReader(_um3_encode(ogg_bytes), name="bgm01.um3")
    dec = Um3AudioDecoder()

    meta = dec.read_meta(reader)
    assert meta.format == "UM3"
    assert meta.container == "ogg"
    assert meta.sample_rate == 48000
    assert meta.channels == 2
    assert meta.bits_per_sample == 0

    decoded = dec.decode(reader)
    assert decoded.format == "UM3"
    assert decoded.container == "ogg"
    assert decoded.sample_rate == 48000
    assert decoded.channels == 2
    assert decoded.bits_per_sample == 0
    assert decoded.data == ogg_bytes


def test_decode_only_xors_first_0x800_bytes() -> None:
    header_page = _make_ogg_vorbis_page(channels=1, sample_rate=22050)
    encrypted_region_pad = bytes(range(256)) * 8
    tail_plain = b"UNENCRYPTED-TAIL-AFTER-0x800" + bytes(range(64))
    ogg_bytes = (header_page + encrypted_region_pad)[:_XOR_LIMIT] + tail_plain
    um3_bytes = _um3_encode(ogg_bytes)

    assert um3_bytes[_XOR_LIMIT:] == tail_plain
    assert um3_bytes[0:4] == b"\xb0\x98\x98\xac"

    reader = BinaryReader(um3_bytes, name="long.um3")
    dec = Um3AudioDecoder()
    decoded = dec.decode(reader)
    assert decoded.data == ogg_bytes
    assert decoded.sample_rate == 22050
    assert decoded.channels == 1


def test_non_vorbis_ogg_defaults_metadata_to_zero() -> None:
    opus_like = b"OggS" + b"\x00" * 22 + b"\x08OpusHead" + b"\x00" * 12
    reader = BinaryReader(_um3_encode(opus_like), name="voice.um3")
    dec = Um3AudioDecoder()

    meta = dec.read_meta(reader)
    assert meta.format == "UM3"
    assert meta.container == "ogg"
    assert meta.sample_rate == 0
    assert meta.channels == 0

    decoded = dec.decode(reader)
    assert decoded.data == opus_like
