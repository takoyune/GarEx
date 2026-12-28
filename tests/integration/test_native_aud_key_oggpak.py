"""Integration tests for the pure-Python Key OGGPAK native audio decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.audio.key_oggpak import KeyOggPakDecoder
from garex.backends.native.audio_base import (
    MAX_AUDIO_BYTES,
    get_native_audio_decoder,
    probe_native_audio,
)
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError


def _make_ogg_vorbis_id_page(
    *,
    channels: int = 2,
    sample_rate: int = 44100,
    trailing: bytes = b"\x00" * 16,
) -> bytes:
    """Build a minimal synthetic Ogg page containing a Vorbis identification header."""
    vorbis_id = (
        b"\x01vorbis"
        + struct.pack("<I", 0)  # vorbis_version
        + struct.pack("<B", channels)  # audio_channels
        + struct.pack("<I", sample_rate)  # audio_sample_rate
        + struct.pack("<iii", 0, 128000, 0)  # bitrate max/nom/min
        + struct.pack("<BB", 0xB8, 0x01)  # blocksize + framing flag
    )
    segment_table = bytes([len(vorbis_id)])
    page_header = (
        b"OggS"
        + struct.pack("<BB", 0, 0x02)  # version, BOS header_type
        + struct.pack("<Q", 0)  # granule_position
        + struct.pack("<I", 1)  # bitstream_serial_number
        + struct.pack("<I", 0)  # page_sequence_number
        + struct.pack("<I", 0)  # CRC placeholder
        + struct.pack("<B", len(segment_table))
        + segment_table
    )
    return page_header + vorbis_id + trailing


def _build_oggpak(payload: bytes, *, length_override: int | None = None, reserved: bytes = b"\x00" * 5) -> bytes:
    """Build a synthetic OGGPAK file with a 15-byte header."""
    assert len(reserved) == 5
    length = len(payload) if length_override is None else length_override
    return b"OGGPAK" + reserved + struct.pack("<I", length) + payload


class TestKeyOggPakRegistration:
    def test_registered_and_discoverable(self) -> None:
        decoder = get_native_audio_decoder("OGGPAK")
        assert isinstance(decoder, KeyOggPakDecoder)
        assert decoder.tag == "OGGPAK"
        assert decoder.kind == "audio"
        assert decoder.aliases == ()

    def test_probe_native_audio_matches(self) -> None:
        data = _build_oggpak(_make_ogg_vorbis_id_page())
        reader = BinaryReader(data, name="sample.oggpak")
        decoder = probe_native_audio(reader)
        assert isinstance(decoder, KeyOggPakDecoder)
        assert reader.tell() == 0


class TestKeyOggPakValidation:
    def test_probe_rejects_invalid_signature(self) -> None:
        decoder = KeyOggPakDecoder()
        reader = BinaryReader(b"NOTOGG" + b"\x00" * 32, name="bad.bin")
        assert decoder.probe(reader) is False

    def test_probe_rejects_truncated_header(self) -> None:
        decoder = KeyOggPakDecoder()
        reader = BinaryReader(b"OGGPAK\x00\x00", name="short.bin")
        assert decoder.probe(reader) is False

    def test_invalid_signature_raises(self) -> None:
        decoder = KeyOggPakDecoder()
        data = b"BADSIG" + b"\x00" * 5 + struct.pack("<I", 4) + b"OggS"
        with pytest.raises(CorruptArchiveError):
            decoder.read_meta(BinaryReader(data, name="bad.bin"))
        with pytest.raises(CorruptArchiveError):
            decoder.decode(BinaryReader(data, name="bad.bin"))

    def test_truncated_header_raises(self) -> None:
        decoder = KeyOggPakDecoder()
        with pytest.raises(CorruptArchiveError):
            decoder.read_meta(BinaryReader(b"OGGPAK\x00\x01\x02", name="trunc_hdr.bin"))
        with pytest.raises(CorruptArchiveError):
            decoder.decode(BinaryReader(b"OGGPAK\x00\x01\x02", name="trunc_hdr.bin"))

    def test_truncated_payload_raises(self) -> None:
        decoder = KeyOggPakDecoder()
        data = _build_oggpak(b"OggSshort", length_override=64)
        with pytest.raises(CorruptArchiveError):
            decoder.read_meta(BinaryReader(data, name="trunc_body.bin"))
        with pytest.raises(CorruptArchiveError):
            decoder.decode(BinaryReader(data, name="trunc_body.bin"))

    def test_zero_length_payload_raises(self) -> None:
        decoder = KeyOggPakDecoder()
        data = _build_oggpak(b"", length_override=0)
        with pytest.raises(CorruptArchiveError):
            decoder.read_meta(BinaryReader(data, name="empty.bin"))
        with pytest.raises(CorruptArchiveError):
            decoder.decode(BinaryReader(data, name="empty.bin"))

    def test_oversized_length_raises(self) -> None:
        decoder = KeyOggPakDecoder()
        data = _build_oggpak(b"OggS", length_override=MAX_AUDIO_BYTES + 1)
        with pytest.raises(CorruptArchiveError):
            decoder.read_meta(BinaryReader(data, name="huge.bin"))
        with pytest.raises(CorruptArchiveError):
            decoder.decode(BinaryReader(data, name="huge.bin"))


class TestKeyOggPakDecode:
    def test_read_meta_and_decode_synthetic_vorbis(self) -> None:
        ogg_payload = _make_ogg_vorbis_id_page(channels=2, sample_rate=48000)
        wrapped = _build_oggpak(ogg_payload, reserved=b"\x01\x02\x03\x04\x05")
        # Include trailing garbage after declared length to ensure exact slicing
        full_stream = wrapped + b"TRAILING_JUNK"

        decoder = KeyOggPakDecoder()
        reader = BinaryReader(full_stream, name="voice01.oggpak")

        meta = decoder.read_meta(reader)
        assert meta.format == "OGGPAK"
        assert meta.container == "ogg"
        assert meta.sample_rate == 48000
        assert meta.channels == 2
        assert meta.bits_per_sample == 0

        decoded = decoder.decode(reader)
        assert decoded.format == "OGGPAK"
        assert decoded.container == "ogg"
        assert decoded.data == ogg_payload
        assert decoded.sample_rate == 48000
        assert decoded.channels == 2
        assert decoded.bits_per_sample == 0

    def test_read_meta_and_decode_opaque_ogg_payload(self) -> None:
        payload = b"OggS" + b"\xAB" * 20
        wrapped = _build_oggpak(payload)

        decoder = KeyOggPakDecoder()
        reader = BinaryReader(wrapped, name="opaque.oggpak")

        meta = decoder.read_meta(reader)
        assert meta.format == "OGGPAK"
        assert meta.container == "ogg"
        assert meta.sample_rate == 0
        assert meta.channels == 0

        decoded = decoder.decode(reader)
        assert decoded.format == "OGGPAK"
        assert decoded.container == "ogg"
        assert decoded.data == payload
        assert decoded.sample_rate == 0
        assert decoded.channels == 0
