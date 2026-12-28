"""Integration tests for the pure-Python TamaSoft ESD audio decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.audio_base import (
    get_native_audio_decoder,
    probe_native_audio,
)
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError


def _make_esd(
    pcm_data: bytes = b"\x00\x00" * 16,
    *,
    signature: bytes = b"ESD ",
    sample_rate: int = 44100,
    bits_per_sample: int = 16,
    channels: int = 2,
    reserved0: bytes = b"\x00" * 4,
    reserved1: bytes = b"\x00" * 2,
    reserved2: bytes = b"\x00" * 14,
) -> bytes:
    """Build a synthetic TamaSoft ESD stream."""
    header = (
        signature
        + reserved0
        + struct.pack("<IH", sample_rate, bits_per_sample)
        + reserved1
        + struct.pack("<H", channels)
        + reserved2
    )
    assert len(header) == 0x20
    return header + pcm_data


def test_registry_lookup_and_probe() -> None:
    dec = get_native_audio_decoder("ESD")
    assert dec is not None
    assert dec.tag == "ESD"
    assert dec.aliases == ()
    assert dec.extensions == ("esd",)

    data = _make_esd()
    reader = BinaryReader(data, name="voice01.esd")
    assert dec.probe(reader) is True
    assert probe_native_audio(reader) is dec


def test_invalid_signature_rejected() -> None:
    dec = get_native_audio_decoder("ESD")
    assert dec is not None

    bad_sig = _make_esd(signature=b"WAV ")
    reader = BinaryReader(bad_sig, name="bad_sig.esd")
    assert dec.probe(reader) is False
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(reader)
    with pytest.raises(CorruptArchiveError):
        dec.decode(reader)


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"ESD ",
        b"ESD " + b"\x00" * 27,  # 31 bytes (one byte short of 0x20)
    ],
)
def test_truncated_header_raises_corrupt(payload: bytes) -> None:
    dec = get_native_audio_decoder("ESD")
    assert dec is not None

    reader = BinaryReader(payload, name="trunc.esd")
    assert dec.probe(reader) is False
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(reader)
    with pytest.raises(CorruptArchiveError):
        dec.decode(reader)


@pytest.mark.parametrize(
    ("sample_rate", "bits_per_sample", "channels"),
    [
        (0, 16, 2),
        (44100, 12, 2),
        (44100, 16, 0),
    ],
)
def test_invalid_pcm_params_raise_corrupt(
    sample_rate: int,
    bits_per_sample: int,
    channels: int,
) -> None:
    dec = get_native_audio_decoder("ESD")
    assert dec is not None

    data = _make_esd(
        sample_rate=sample_rate,
        bits_per_sample=bits_per_sample,
        channels=channels,
    )
    reader = BinaryReader(data, name="bad_params.esd")
    assert dec.probe(reader) is False
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(reader)
    with pytest.raises(CorruptArchiveError):
        dec.decode(reader)


def test_read_meta_and_decode_stereo_16bit() -> None:
    dec = get_native_audio_decoder("ESD")
    assert dec is not None

    # 1 second of stereo 16-bit PCM at 8000 Hz = 8000 * 2 * 2 = 32000 bytes
    # Use a small exact fraction: 4000 bytes -> 0.125 s
    pcm = struct.pack("<2000h", *[(i * 13) % 32767 - 16384 for i in range(2000)])
    data = _make_esd(pcm, sample_rate=8000, bits_per_sample=16, channels=2)
    reader = BinaryReader(data, name="bgm.esd")

    meta = dec.read_meta(reader)
    assert meta.format == "ESD"
    assert meta.container == "wav"
    assert meta.sample_rate == 8000
    assert meta.channels == 2
    assert meta.bits_per_sample == 16
    assert meta.duration_seconds == pytest.approx(0.125)

    decoded = dec.decode(reader)
    assert decoded.format == "ESD"
    assert decoded.container == "wav"
    assert decoded.sample_rate == 8000
    assert decoded.channels == 2
    assert decoded.bits_per_sample == 16

    wav = decoded.data
    assert len(wav) == 44 + len(pcm)
    assert wav[:4] == b"RIFF"
    assert struct.unpack_from("<I", wav, 4)[0] == 36 + len(pcm)
    assert wav[8:12] == b"WAVE"
    assert wav[12:16] == b"fmt "
    fmt_size, audio_fmt, ch, rate, byte_rate, block_align, bits = struct.unpack_from("<IHHIIHH", wav, 16)
    assert fmt_size == 16
    assert audio_fmt == 1
    assert ch == 2
    assert rate == 8000
    assert block_align == 4
    assert byte_rate == 32000
    assert bits == 16
    assert wav[36:40] == b"data"
    assert struct.unpack_from("<I", wav, 40)[0] == len(pcm)
    assert wav[44:] == pcm


def test_read_meta_and_decode_empty_pcm_mono_8bit() -> None:
    dec = get_native_audio_decoder("ESD")
    assert dec is not None

    data = _make_esd(b"", sample_rate=22050, bits_per_sample=8, channels=1)
    reader = BinaryReader(data, name="empty.esd")

    meta = dec.read_meta(reader)
    assert meta.format == "ESD"
    assert meta.container == "wav"
    assert meta.sample_rate == 22050
    assert meta.channels == 1
    assert meta.bits_per_sample == 8
    assert meta.duration_seconds == 0.0

    decoded = dec.decode(reader)
    assert decoded.container == "wav"
    assert len(decoded.data) == 44
    assert decoded.data[44:] == b""
