"""Integration tests for the pure-Python SYSD DWV audio decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.audio.sysd_dwv import DwvAudioDecoder
from garex.backends.native.audio_base import (
    get_native_audio_decoder,
    probe_native_audio,
)
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError


def _make_dwv(
    pcm: bytes,
    *,
    format_tag: int = 1,
    channels: int = 2,
    sample_rate: int = 44100,
    bits_per_sample: int = 16,
    byte_rate: int | None = None,
    declared_size: int | None = None,
    pcm_size: int | None = None,
    signature: bytes = b"DW",
) -> bytes:
    block_align = channels * (bits_per_sample // 8)
    actual_byte_rate = sample_rate * block_align if byte_rate is None else byte_rate
    actual_pcm_size = len(pcm) if pcm_size is None else pcm_size
    total_size = 0x1C + len(pcm) if declared_size is None else declared_size
    header = struct.pack(
        "<2sHIHHIIHHI",
        signature,
        0,
        total_size,
        format_tag,
        channels,
        sample_rate,
        actual_byte_rate,
        block_align,
        0,
        actual_pcm_size,
    )
    return header + pcm


def test_registry_discovery_and_probe() -> None:
    dec = get_native_audio_decoder("DWV")
    assert dec is not None
    assert isinstance(dec, DwvAudioDecoder)
    assert dec.tag == "DWV"
    assert dec.aliases == ()

    payload = _make_dwv(b"\x01\x02\x03\x04" * 4)
    reader = BinaryReader(payload, name="voice01.dwv")
    assert probe_native_audio(reader) is dec
    assert dec.probe(reader) is True


def test_invalid_signature_rejected() -> None:
    dec = DwvAudioDecoder()
    bad = BinaryReader(_make_dwv(b"\x00" * 16, signature=b"XX"), name="bad.dwv")
    assert dec.probe(bad) is False
    with pytest.raises(CorruptArchiveError, match="Invalid DWV signature"):
        dec.read_meta(bad)
    with pytest.raises(CorruptArchiveError, match="Invalid DWV signature"):
        dec.decode(bad)


def test_truncated_and_corrupt_streams_raise() -> None:
    dec = DwvAudioDecoder()
    cases = [
        b"",
        b"DW",
        b"DW" + b"\x00" * 10,
        _make_dwv(b"\x00" * 16, declared_size=0x1C + 32),  # size mismatch
        _make_dwv(b"\x00" * 16, pcm_size=32),  # pcm_size past EOF
        _make_dwv(b"\x00" * 16, format_tag=2),  # non-PCM format tag
        _make_dwv(b"\x00" * 16, channels=0),  # zero channels
        _make_dwv(b"\x00" * 16, sample_rate=0),  # zero sample rate
        _make_dwv(b"\x00" * 16, byte_rate=44100 * 3),  # yields 12 bits per sample
    ]
    for payload in cases:
        reader = BinaryReader(payload, name="corrupt.dwv")
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(reader)
        with pytest.raises(CorruptArchiveError):
            dec.decode(reader)


def test_read_meta_and_decode_roundtrip() -> None:
    pcm = struct.pack("<8h", 0, 1000, -1000, 2000, -2000, 3000, -3000, 0)
    dwv_bytes = _make_dwv(pcm, channels=2, sample_rate=22050, bits_per_sample=16)
    reader = BinaryReader(dwv_bytes, name="se01.dwv")
    dec = DwvAudioDecoder()

    meta = dec.read_meta(reader)
    assert meta.format == "DWV"
    assert meta.container == "wav"
    assert meta.sample_rate == 22050
    assert meta.channels == 2
    assert meta.bits_per_sample == 16
    assert meta.duration_seconds == pytest.approx(len(pcm) / (22050 * 4))

    decoded = dec.decode(reader)
    assert decoded.format == "DWV"
    assert decoded.container == "wav"
    assert decoded.sample_rate == 22050
    assert decoded.channels == 2
    assert decoded.bits_per_sample == 16
    assert decoded.data[:4] == b"RIFF"
    assert decoded.data[8:12] == b"WAVE"
    assert decoded.data[44:] == pcm
    (data_size,) = struct.unpack_from("<I", decoded.data, 40)
    assert data_size == len(pcm)
