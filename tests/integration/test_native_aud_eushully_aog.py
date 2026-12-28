"""Integration tests for the pure-Python Eushully AOG/SYS3 audio decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.audio_base import (
    MAX_AUDIO_BYTES,
    get_native_audio_decoder,
    list_native_audio_decoders,
    probe_native_audio,
)
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError


def _make_ogg_vorbis_id_page(
    *,
    channels: int = 2,
    sample_rate: int = 44100,
    extra_bytes: bytes = b"",
) -> bytes:
    """Build a minimal synthetic Ogg page containing a Vorbis identification header."""
    vorbis_id = struct.pack(
        "<B6sIBIIIIBB",
        1,  # packet type: identification
        b"vorbis",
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
    page_header = struct.pack(
        "<4sBBQIIIB",
        b"OggS",
        0,  # capture version
        2,  # BOS flag
        0,  # granule position
        1,  # serial number
        0,  # page sequence
        0,  # CRC (not verified by wrapper)
        1,  # segment count
    )
    return page_header + segment_table + vorbis_id + extra_bytes


def _make_aog(ogg_payload: bytes, prefix: bytes = b"\x00" * 16) -> bytes:
    assert len(prefix) == 16
    return b"AOGG" + prefix + ogg_payload


class TestEushullyAogRegistration:
    def test_decoder_is_registered(self) -> None:
        decoder = get_native_audio_decoder("AOG/SYS3")
        assert decoder is not None
        assert decoder.tag == "AOG/SYS3"
        assert decoder.aliases == ()
        assert decoder in list_native_audio_decoders()

    def test_case_insensitive_lookup(self) -> None:
        decoder = get_native_audio_decoder("AOG/SYS3")
        assert decoder is not None
        assert get_native_audio_decoder("aog/sys3") is decoder


class TestEushullyAogProbe:
    def test_probe_valid_header(self) -> None:
        data = _make_aog(b"OggS\x00\x02rest-of-stream")
        reader = BinaryReader(data, name="sample.aog")
        decoder = probe_native_audio(reader)
        assert decoder is not None
        assert decoder.tag == "AOG/SYS3"
        assert reader.tell() == 0

    def test_probe_invalid_signature(self) -> None:
        data = b"NOPE" + (b"\x00" * 16) + b"OggS\x00\x00"
        decoder = get_native_audio_decoder("AOG/SYS3")
        assert decoder is not None
        assert decoder.probe(BinaryReader(data, name="bad.aog")) is False

    def test_probe_missing_ogg_magic(self) -> None:
        data = b"AOGG" + (b"\x00" * 16) + b"RIFF\x00\x00"
        decoder = get_native_audio_decoder("AOG/SYS3")
        assert decoder is not None
        assert decoder.probe(BinaryReader(data, name="not_ogg.aog")) is False

    def test_probe_truncated_header(self) -> None:
        decoder = get_native_audio_decoder("AOG/SYS3")
        assert decoder is not None
        for size in (0, 4, 20, 23):
            data = _make_aog(b"OggS")[:size]
            assert decoder.probe(BinaryReader(data, name="short.aog")) is False


class TestEushullyAogReadMetaAndDecode:
    def test_read_meta_with_vorbis_header(self) -> None:
        ogg = _make_ogg_vorbis_id_page(channels=2, sample_rate=48000)
        data = _make_aog(ogg)
        decoder = get_native_audio_decoder("AOG/SYS3")
        assert decoder is not None

        meta = decoder.read_meta(BinaryReader(data, name="bgm.aog"))
        assert meta.format == "AOG/SYS3"
        assert meta.container == "ogg"
        assert meta.channels == 2
        assert meta.sample_rate == 48000

    def test_read_meta_minimal_ogg_without_vorbis_id(self) -> None:
        ogg = b"OggS\x00\x02opaque-ogg-bytes"
        data = _make_aog(ogg)
        decoder = get_native_audio_decoder("AOG/SYS3")
        assert decoder is not None

        meta = decoder.read_meta(BinaryReader(data, name="fx.aog"))
        assert meta.format == "AOG/SYS3"
        assert meta.container == "ogg"
        assert meta.channels == 0
        assert meta.sample_rate == 0

    def test_decode_unwraps_exact_ogg_payload(self) -> None:
        ogg = _make_ogg_vorbis_id_page(channels=1, sample_rate=22050, extra_bytes=b"tail-data-123")
        header_meta = bytes(range(16))
        data = _make_aog(ogg, prefix=header_meta)
        decoder = get_native_audio_decoder("AOG/SYS3")
        assert decoder is not None

        reader = BinaryReader(data, name="voice.aog")
        decoded = decoder.decode(reader)
        assert decoded.format == "AOG/SYS3"
        assert decoded.container == "ogg"
        assert decoded.data == ogg
        assert decoded.channels == 1
        assert decoded.sample_rate == 22050

    def test_decode_non_zero_initial_offset(self) -> None:
        ogg = b"OggS\x00\x02payload"
        data = _make_aog(ogg)
        decoder = get_native_audio_decoder("AOG/SYS3")
        assert decoder is not None

        reader = BinaryReader(data, name="voice.aog")
        reader.seek(10)
        decoded = decoder.decode(reader)
        assert decoded.data == ogg

    @pytest.mark.parametrize(
        "data",
        [
            b"",
            b"AOGG",
            b"AOGG" + (b"\x00" * 16),
            b"AOGG" + (b"\x00" * 16) + b"Ogg",
            b"XXXX" + (b"\x00" * 16) + b"OggS\x00\x00",
            b"AOGG" + (b"\x00" * 16) + b"NOPE\x00\x00",
        ],
    )
    def test_corrupt_or_truncated_raises_on_read_meta_and_decode(self, data: bytes) -> None:
        decoder = get_native_audio_decoder("AOG/SYS3")
        assert decoder is not None

        with pytest.raises(CorruptArchiveError):
            decoder.read_meta(BinaryReader(data, name="bad.aog"))
        with pytest.raises(CorruptArchiveError):
            decoder.decode(BinaryReader(data, name="bad.aog"))

    def test_decode_enforces_max_audio_bytes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import garex.backends.native.audio.eushully_aog as mod

        monkeypatch.setattr(mod, "MAX_AUDIO_BYTES", 8)
        data = _make_aog(b"OggS12345")  # 9-byte payload > 8
        decoder = get_native_audio_decoder("AOG/SYS3")
        assert decoder is not None

        with pytest.raises(CorruptArchiveError):
            decoder.decode(BinaryReader(data, name="too_big.aog"))
