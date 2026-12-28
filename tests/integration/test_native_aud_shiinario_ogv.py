"""Integration tests for the ShiinaRio OGV native audio decoder."""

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


def _make_ogg_vorbis_packet(
    *,
    channels: int = 2,
    sample_rate: int = 44100,
    extra: bytes = b"\x00" * 16,
) -> bytes:
    """Build a minimal synthetic Ogg page carrying a Vorbis identification header."""
    vorbis_id = struct.pack(
        "<B6sIBIIIIBB",
        1,  # packet type: identification
        b"vorbis",
        0,  # vorbis version
        channels,
        sample_rate,
        0,  # bitrate max
        0,  # bitrate nominal
        0,  # bitrate min
        0,  # blocksize
        1,  # framing flag
    )
    segment_table = bytes([len(vorbis_id)])
    ogg_header = struct.pack(
        "<4sBBQIIIB",
        b"OggS",
        0,  # version
        0x02,  # BOS (beginning of stream)
        0,  # granule position
        1,  # serial number
        0,  # page sequence
        0,  # CRC (not verified by wrapper decoder)
        len(segment_table),
    )
    return ogg_header + segment_table + vorbis_id + extra


def _make_ogv(
    ogg_payload: bytes,
    *,
    fmt_body: bytes = b"\x00" * 16,
    header_tail: bytes = b"\x00" * 8,
    data_size_field: int | None = None,
) -> bytes:
    size_val = len(ogg_payload) if data_size_field is None else data_size_field
    return (
        b"OGV\x00"
        + header_tail
        + b"fmt "
        + struct.pack("<I", len(fmt_body))
        + fmt_body
        + b"data"
        + struct.pack("<I", size_val)
        + ogg_payload
    )


class TestShiinaRioOgvDecoder:
    def test_registry_discovery(self) -> None:
        decoder = get_native_audio_decoder("OGV")
        assert decoder is not None
        assert decoder.tag == "OGV"
        assert decoder.kind == "audio"
        assert decoder.extensions == ("ogv",)
        assert decoder.aliases == ()

    def test_probe_matches_valid_ogv_without_moving_cursor(self) -> None:
        payload = _make_ogg_vorbis_packet()
        reader = BinaryReader(_make_ogv(payload))
        decoder = get_native_audio_decoder("OGV")
        assert decoder is not None

        assert decoder.probe(reader) is True
        assert reader.tell() == 0

        probed = probe_native_audio(reader)
        assert probed is decoder
        assert reader.tell() == 0

    def test_invalid_signature_rejected(self) -> None:
        bad = b"NOPE" + _make_ogv(_make_ogg_vorbis_packet())[4:]
        decoder = get_native_audio_decoder("OGV")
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
            b"OGV",
            b"OGV\x00" + b"\x00" * 8,  # missing fmt chunk
            b"OGV\x00" + b"\x00" * 8 + b"fmt ",  # truncated fmt header
            b"OGV\x00" + b"\x00" * 8 + b"JUNK" + struct.pack("<I", 0),  # bad fmt tag
            b"OGV\x00" + b"\x00" * 8 + b"fmt " + struct.pack("<I", 100) + b"\x00" * 8,  # fmt overflows
            b"OGV\x00" + b"\x00" * 8 + b"fmt " + struct.pack("<I", 0) + b"data",  # truncated data header
            b"OGV\x00" + b"\x00" * 8 + b"fmt " + struct.pack("<I", 0) + b"LIST\x00\x00\x00\x00",  # bad data tag
            b"OGV\x00" + b"\x00" * 8 + b"fmt " + struct.pack("<I", 0) + b"data\x00\x00\x00\x00",  # empty payload
            b"OGV\x00" + b"\x00" * 8 + b"fmt " + struct.pack("<I", 0) + b"data\x00\x00\x00\x00Ogg",  # truncated magic
            b"OGV\x00" + b"\x00" * 8 + b"fmt " + struct.pack("<I", 0) + b"data\x00\x00\x00\x00RIFFxxxxWAVE",  # non-Ogg
        ],
    )
    def test_corrupt_or_truncated_raises(self, data: bytes) -> None:
        decoder = get_native_audio_decoder("OGV")
        assert decoder is not None

        with pytest.raises(CorruptArchiveError):
            decoder.read_meta(BinaryReader(data))
        with pytest.raises(CorruptArchiveError):
            decoder.decode(BinaryReader(data))

    def test_read_meta_and_decode_vorbis_stream(self) -> None:
        ogg = _make_ogg_vorbis_packet(channels=2, sample_rate=48000, extra=b"PAYLOAD123")
        raw = _make_ogv(ogg, fmt_body=b"\xAA" * 24, header_tail=b"\x12\x34\x56\x78\x9A\xBC\xDE\xF0")
        decoder = get_native_audio_decoder("OGV")
        assert decoder is not None

        meta = decoder.read_meta(BinaryReader(raw))
        assert isinstance(meta, AudioMeta)
        assert meta.format == "OGV"
        assert meta.container == "ogg"
        assert meta.sample_rate == 48000
        assert meta.channels == 2
        assert meta.bits_per_sample == 0
        assert meta.duration_seconds is None

        decoded = decoder.decode(BinaryReader(raw))
        assert isinstance(decoded, DecodedAudio)
        assert decoded.format == "OGV"
        assert decoded.container == "ogg"
        assert decoded.data == ogg
        assert decoded.sample_rate == 48000
        assert decoded.channels == 2
        assert decoded.bits_per_sample == 0

    def test_zero_length_fmt_chunk_and_minimal_ogg(self) -> None:
        ogg = b"OggS\x00\x02minimal-stream"
        raw = _make_ogv(ogg, fmt_body=b"")
        decoder = get_native_audio_decoder("OGV")
        assert decoder is not None

        meta = decoder.read_meta(BinaryReader(raw))
        assert meta.format == "OGV"
        assert meta.container == "ogg"
        assert meta.sample_rate == 0
        assert meta.channels == 0

        decoded = decoder.decode(BinaryReader(raw))
        assert decoded.data == ogg
        assert decoded.sample_rate == 0
        assert decoded.channels == 0

    def test_payload_exceeding_max_audio_bytes_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import garex.backends.native.audio.shiinario_ogv as shiinario_ogv

        monkeypatch.setattr(shiinario_ogv, "MAX_AUDIO_BYTES", 8)
        raw = _make_ogv(_make_ogg_vorbis_packet())
        decoder = get_native_audio_decoder("OGV")
        assert decoder is not None

        with pytest.raises(CorruptArchiveError):
            decoder.decode(BinaryReader(raw))
