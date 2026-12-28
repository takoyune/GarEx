"""Integration tests for the IPAC WST native audio decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.audio_base import (
    AudioMeta,
    DecodedAudio,
    get_native_audio_decoder,
    probe_native_audio,
)
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError


def _make_wst(
    adpcm_tail: bytes = bytes(range(0x1C)),
    payload: bytes = b"\xAA\xBB\xCC\xDD" * 8,
    header_pad: bytes = b"\x00" * 8,
) -> bytes:
    """Build a synthetic IPAC WST2 stream matching AudioWST.cs."""
    return b"WST2" + header_pad + adpcm_tail + payload


class TestIpacWstDecoder:
    def test_registry_discovery(self) -> None:
        decoder = get_native_audio_decoder("WST")
        assert decoder is not None
        assert decoder.tag == "WST"
        assert decoder.kind == "audio"
        assert decoder.extensions == ("wst",)
        assert decoder.aliases == ()

    def test_probe_matches_valid_wst_without_moving_cursor(self) -> None:
        reader = BinaryReader(_make_wst())
        decoder = get_native_audio_decoder("WST")
        assert decoder is not None

        assert decoder.probe(reader) is True
        assert reader.tell() == 0

        probed = probe_native_audio(reader)
        assert probed is decoder
        assert reader.tell() == 0

    def test_invalid_signature_rejected(self) -> None:
        bad = b"NOPE" + b"\x00" * 8 + bytes(0x1C) + b"\x11\x22\x33\x44"
        decoder = get_native_audio_decoder("WST")
        assert decoder is not None

        assert decoder.probe(BinaryReader(bad)) is False
        with pytest.raises(CorruptArchiveError):
            decoder.read_meta(BinaryReader(bad))
        with pytest.raises(CorruptArchiveError):
            decoder.decode(BinaryReader(bad))

    @pytest.mark.parametrize(
        "data",
        [
            b"",
            b"WS",
            b"WST2",
            b"WST2" + b"\x00" * 8,
            b"WST2" + b"\x00" * 8 + b"\x01" * 0x1B,
        ],
    )
    def test_corrupt_or_truncated_raises(self, data: bytes) -> None:
        decoder = get_native_audio_decoder("WST")
        assert decoder is not None

        with pytest.raises(CorruptArchiveError):
            decoder.read_meta(BinaryReader(data))
        with pytest.raises(CorruptArchiveError):
            decoder.decode(BinaryReader(data))

    def test_read_meta_and_decode_synthetic_stream(self) -> None:
        adpcm_tail = bytes(i ^ 0x5A for i in range(0x1C))
        payload = b"ADPCM_BLOCK_DATA" * 4
        raw = _make_wst(adpcm_tail=adpcm_tail, payload=payload, header_pad=b"\x11" * 8)

        decoder = get_native_audio_decoder("WST")
        assert decoder is not None

        meta = decoder.read_meta(BinaryReader(raw))
        assert isinstance(meta, AudioMeta)
        assert meta.format == "WST"
        assert meta.container == "wav"
        assert meta.sample_rate == 44100
        assert meta.channels == 2
        assert meta.bits_per_sample == 4
        assert meta.duration_seconds is None

        decoded = decoder.decode(BinaryReader(raw))
        assert isinstance(decoded, DecodedAudio)
        assert decoded.format == "WST"
        assert decoded.container == "wav"
        assert decoded.sample_rate == 44100
        assert decoded.channels == 2
        assert decoded.bits_per_sample == 4

        wav = decoded.data
        assert len(wav) == 0x4E + len(payload)

        riff, total_size, wave, fmt, fmt_size = struct.unpack_from("<4sI4s4sI", wav, 0)
        assert riff == b"RIFF"
        assert total_size == 0x4E - 8 + len(payload)
        assert wave == b"WAVE"
        assert fmt == b"fmt "
        assert fmt_size == 0x32

        (
            audio_format,
            channels,
            sample_rate,
            byte_rate,
            block_align,
            bits_per_sample,
            extra_size,
        ) = struct.unpack_from("<HHIIHHH", wav, 0x14)
        assert audio_format == 2
        assert channels == 2
        assert sample_rate == 0xAC44
        assert byte_rate == 0xAC44
        assert block_align == 0x0800
        assert bits_per_sample == 4
        assert extra_size == 0x20

        adpcm_data = wav[0x26:0x46]
        assert adpcm_data[:4] == bytes((0xF4, 0x07, 0x07, 0x00))
        assert adpcm_data[4:] == adpcm_tail

        data_tag, data_length = struct.unpack_from("<4sI", wav, 0x46)
        assert data_tag == b"data"
        assert data_length == len(payload)
        assert wav[0x4E:] == payload

    def test_empty_payload_produces_valid_wav_header(self) -> None:
        adpcm_tail = b"\x00" * 0x1C
        raw = _make_wst(adpcm_tail=adpcm_tail, payload=b"")
        decoder = get_native_audio_decoder("WST")
        assert decoder is not None

        decoded = decoder.decode(BinaryReader(raw))
        assert len(decoded.data) == 0x4E
        assert decoded.data[:4] == b"RIFF"
        assert struct.unpack_from("<I", decoded.data, 4)[0] == 0x4E - 8
        assert decoded.data[0x46:0x4A] == b"data"
        assert struct.unpack_from("<I", decoded.data, 0x4A)[0] == 0

    def test_payload_exceeding_max_audio_bytes_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import garex.backends.native.audio.ipac_wst as ipac_wst

        monkeypatch.setattr(ipac_wst, "MAX_AUDIO_BYTES", 8)
        raw = _make_wst(payload=b"\x00" * 16)
        decoder = get_native_audio_decoder("WST")
        assert decoder is not None

        with pytest.raises(CorruptArchiveError):
            decoder.read_meta(BinaryReader(raw))
        with pytest.raises(CorruptArchiveError):
            decoder.decode(BinaryReader(raw))
