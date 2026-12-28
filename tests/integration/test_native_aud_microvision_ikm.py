"""Integration tests for the pure-Python MicroVision IKM audio decoder."""

from __future__ import annotations

import io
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


def _make_ogg_vorbis_page(channels: int = 2, sample_rate: int = 44100) -> bytes:
    """Build a minimal Ogg page containing a Vorbis identification header."""
    vorbis_packet = struct.pack(
        "<B6sIBIiiiBB",
        0x01,  # packet type: identification header
        b"vorbis",
        0,  # vorbis_version
        channels,
        sample_rate,
        0,  # bitrate_maximum
        128000,  # bitrate_nominal
        0,  # bitrate_minimum
        0xB8,  # blocksize_0/1
        0x01,  # framing_flag
    )
    page_header = struct.pack(
        "<4sBBQIIIBB",
        b"OggS",
        0,  # stream_structure_version
        0x02,  # header_type_flag: BOS
        0,  # granule_position
        1,  # bitstream_serial_number
        0,  # page_sequence_number
        0,  # checksum (unused by wrapper)
        1,  # page_segments
        len(vorbis_packet),
    )
    return page_header + vorbis_packet


def _build_ikm(
    ogg_payload: bytes,
    *,
    magic: bytes = b"IKM\x00",
    length_override: int | None = None,
    padding: bytes = b"",
) -> bytes:
    """Construct a synthetic MicroVision IKM file."""
    header = bytearray(0x40)
    header[0:4] = magic
    declared_length = len(ogg_payload) if length_override is None else length_override
    struct.pack_into("<I", header, 0x24, declared_length)
    return bytes(header) + padding + ogg_payload


class _UnseekableStream(io.RawIOBase):
    """Minimal non-seekable stream wrapping bytes."""

    def __init__(self, data: bytes) -> None:
        self._buf = io.BytesIO(data)

    def read(self, size: int = -1) -> bytes:
        return self._buf.read(size)

    def seekable(self) -> bool:
        return False

    def tell(self) -> int:
        raise io.UnsupportedOperation("not seekable")

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        raise io.UnsupportedOperation("not seekable")


def test_registry_discovers_ikm_decoder() -> None:
    dec = get_native_audio_decoder("IKM")
    assert dec is not None
    assert dec.tag == "IKM"
    assert dec.kind == "audio"
    assert dec.extensions == (".ikm",)
    assert dec.aliases == ()
    assert dec in list_native_audio_decoders()


def test_probe_and_decode_minimal_ogg() -> None:
    ogg = b"OggS" + b"\x00\x02" + b"synthetic-vorbis-data"
    data = _build_ikm(ogg)
    reader = BinaryReader(data, name="sample.ikm")

    dec = probe_native_audio(reader)
    assert dec is not None
    assert dec.tag == "IKM"
    assert dec.probe(reader) is True

    meta = dec.read_meta(reader)
    assert meta.format == "IKM"
    assert meta.container == "ogg"
    assert meta.sample_rate == 0
    assert meta.channels == 0

    decoded = dec.decode(reader)
    assert decoded.format == "IKM"
    assert decoded.container == "ogg"
    assert decoded.data == ogg
    assert decoded.sample_rate == 0
    assert decoded.channels == 0


def test_read_meta_and_decode_extract_vorbis_params() -> None:
    ogg = _make_ogg_vorbis_page(channels=2, sample_rate=48000) + b"\xaa\xbb\xcc"
    padding = b"\x00" * 16
    data = _build_ikm(ogg, padding=padding)
    reader = BinaryReader(data, name="voice.ikm")

    dec = get_native_audio_decoder("IKM")
    assert dec is not None
    assert dec.probe(reader) is True

    meta = dec.read_meta(reader)
    assert meta.format == "IKM"
    assert meta.container == "ogg"
    assert meta.sample_rate == 48000
    assert meta.channels == 2

    decoded = dec.decode(reader)
    assert decoded.format == "IKM"
    assert decoded.container == "ogg"
    assert decoded.data == ogg
    assert decoded.sample_rate == 48000
    assert decoded.channels == 2


def test_invalid_signature_rejected() -> None:
    ogg = _make_ogg_vorbis_page()
    data = _build_ikm(ogg, magic=b"BAD\x00")
    reader = BinaryReader(data, name="bad.ikm")

    dec = get_native_audio_decoder("IKM")
    assert dec is not None
    assert dec.probe(reader) is False

    with pytest.raises(CorruptArchiveError, match="signature"):
        dec.read_meta(reader)
    with pytest.raises(CorruptArchiveError, match="signature"):
        dec.decode(reader)


@pytest.mark.parametrize(
    "payload,name",
    [
        (b"", "empty.ikm"),
        (b"IKM\x00" + b"\x00" * 0x20, "truncated_header.ikm"),
        (_build_ikm(b"OggS1234", length_override=0), "zero_length.ikm"),
        (_build_ikm(b"OggS1234", length_override=100), "truncated_payload.ikm"),
        (_build_ikm(b"OggS1234", length_override=MAX_AUDIO_BYTES + 1), "oversized.ikm"),
        (_build_ikm(b"RIFF1234"), "non_ogg_payload.ikm"),
    ],
)
def test_corrupt_and_truncated_rejected(payload: bytes, name: str) -> None:
    reader = BinaryReader(payload, name=name)
    dec = get_native_audio_decoder("IKM")
    assert dec is not None
    assert dec.probe(reader) is False

    with pytest.raises(CorruptArchiveError):
        dec.read_meta(reader)
    with pytest.raises(CorruptArchiveError):
        dec.decode(reader)


def test_unseekable_stream_rejected() -> None:
    ogg = _make_ogg_vorbis_page()
    reader = BinaryReader(_UnseekableStream(_build_ikm(ogg)), name="pipe.ikm")
    dec = get_native_audio_decoder("IKM")
    assert dec is not None
    assert dec.probe(reader) is False

    with pytest.raises(CorruptArchiveError, match="seekable"):
        dec.read_meta(reader)
    with pytest.raises(CorruptArchiveError, match="seekable"):
        dec.decode(reader)
