"""Base infrastructure for pure-Python native audio decoders.

Provides:
- `AudioMeta` and `DecodedAudio` immutable dataclasses.
- Zero-dependency stdlib WAV header helper (`encode_wav_pcm`).
- `NativeAudioDecoder` base class and deduplicated auto-discovery registry.
- Clean passthrough for already-standard container formats (`.ogg`, `.wav`, `.mp3`, `.flac`).
"""

from __future__ import annotations

import abc
import importlib
import pkgutil
import struct
from dataclasses import dataclass
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

MAX_AUDIO_BYTES = 256 * 1024 * 1024  # 256 MiB safety cap


@dataclass(frozen=True)
class AudioMeta:
    """Header metadata for a decoded audio stream."""

    format: str
    container: str = "raw"  # "ogg", "wav", "mp3", "flac", "pcm", etc.
    sample_rate: int = 0
    channels: int = 0
    bits_per_sample: int = 0
    duration_seconds: float | None = None


@dataclass(frozen=True)
class DecodedAudio:
    """Decoded audio bytes ready to write or return.

    `container` identifies the encoded container in `data`:
    - `"ogg"`: Ogg Vorbis/Opus stream
    - `"wav"`: Standard RIFF/WAVE bytes
    - `"mp3"`: MPEG audio stream
    - `"flac"`: FLAC stream
    """

    format: str
    container: str
    data: bytes
    sample_rate: int = 0
    channels: int = 0
    bits_per_sample: int = 0


def encode_wav_pcm(
    pcm_data: bytes,
    *,
    sample_rate: int,
    channels: int,
    bits_per_sample: int = 16,
) -> bytes:
    """Wrap raw little-endian PCM bytes in a standard RIFF/WAVE header."""
    if sample_rate <= 0 or channels <= 0 or bits_per_sample not in (8, 16, 24, 32):
        raise CorruptArchiveError(
            f"Invalid PCM parameters: rate={sample_rate}, ch={channels}, bits={bits_per_sample}"
        )
    if len(pcm_data) > MAX_AUDIO_BYTES:
        raise CorruptArchiveError(f"PCM payload exceeds {MAX_AUDIO_BYTES} byte limit")
    block_align = channels * (bits_per_sample // 8)
    byte_rate = sample_rate * block_align
    data_size = len(pcm_data)
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,  # PCM
        channels,
        sample_rate,
        byte_rate,
        block_align,
        bits_per_sample,
        b"data",
        data_size,
    )
    return header + pcm_data


class NativeAudioDecoder(abc.ABC):
    """Abstract base class for pure-Python native audio decoders."""

    tag: ClassVar[str]
    kind: ClassVar[str] = "audio"
    description: ClassVar[str] = ""
    extensions: ClassVar[tuple[str, ...]] = ()
    aliases: ClassVar[tuple[str, ...]] = ()

    @abc.abstractmethod
    def probe(self, reader: BinaryReader) -> bool:
        """Return True if this decoder recognizes the binary stream."""

    @abc.abstractmethod
    def read_meta(self, reader: BinaryReader) -> AudioMeta:
        """Read audio metadata without fully decoding the payload."""

    @abc.abstractmethod
    def decode(self, reader: BinaryReader) -> DecodedAudio:
        """Decode/unwrap audio stream to a standard container (`ogg`, `wav`, etc.)."""


_AUDIO_REGISTRY: dict[str, NativeAudioDecoder] = {}
_PRIMARY_AUDIO_DECODERS: list[NativeAudioDecoder] = []
_AUDIO_DECODERS_LOADED = False


def register_audio_decoder(cls: type[NativeAudioDecoder]) -> type[NativeAudioDecoder]:
    """Decorator registering a NativeAudioDecoder implementation."""
    instance = cls()
    key = instance.tag.upper()
    if key in _AUDIO_REGISTRY:
        existing = _AUDIO_REGISTRY[key]
        if type(existing) is not cls:
            raise ValueError(
                f"Duplicate audio decoder tag {instance.tag!r}: "
                f"{type(existing).__name__} vs {cls.__name__}"
            )
        return cls
    _AUDIO_REGISTRY[key] = instance
    _PRIMARY_AUDIO_DECODERS.append(instance)
    for alias in instance.aliases:
        alias_key = alias.upper()
        if alias_key not in _AUDIO_REGISTRY:
            _AUDIO_REGISTRY[alias_key] = instance
    return cls


def ensure_audio_decoders_loaded() -> None:
    """Auto-discover and import all modules under `garex.backends.native.audio`."""
    global _AUDIO_DECODERS_LOADED
    if _AUDIO_DECODERS_LOADED:
        return
    import garex.backends.native.audio as audio_pkg

    for module_info in sorted(pkgutil.iter_modules(audio_pkg.__path__), key=lambda m: m.name):
        if module_info.name.startswith("_"):
            continue
        importlib.import_module(f"garex.backends.native.audio.{module_info.name}")
    _AUDIO_DECODERS_LOADED = True


def get_native_audio_decoder(tag: str) -> NativeAudioDecoder | None:
    """Look up a native audio decoder by tag or alias (case-insensitive)."""
    ensure_audio_decoders_loaded()
    return _AUDIO_REGISTRY.get(tag.upper())


def list_native_audio_decoders() -> list[NativeAudioDecoder]:
    """Return deduplicated list of registered native audio decoders."""
    ensure_audio_decoders_loaded()
    return list(_PRIMARY_AUDIO_DECODERS)


def probe_native_audio(reader: BinaryReader) -> NativeAudioDecoder | None:
    """Probe the reader against all registered native audio decoders."""
    ensure_audio_decoders_loaded()
    for dec in _PRIMARY_AUDIO_DECODERS:
        reader.seek(0)
        try:
            if dec.probe(reader):
                reader.seek(0)
                return dec
        except Exception:
            continue
    reader.seek(0)
    return None
