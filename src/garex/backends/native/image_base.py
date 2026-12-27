"""Base infrastructure for pure-Python native image decoders.

Provides:
- `ImageMeta` and `DecodedImage` immutable dataclasses.
- Strict dimension/memory guards (`validate_image_dimensions`).
- Zero-dependency stdlib PNG encoder (`encode_png`).
- Pixel conversion helpers (`bgra_to_rgba`, `bgr_to_rgb`, `flip_rows`,
  `apply_palette_indexed`).
- `NativeImageDecoder` base class and deduplicated auto-discovery registry.
"""

from __future__ import annotations

import abc
import importlib
import pkgutil
import struct
import zlib
from dataclasses import dataclass
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

MAX_IMAGE_DIM = 16384
MAX_IMAGE_PIXELS = 64_000_000

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_MODE_INFO: dict[str, tuple[int, int]] = {
    "L": (0, 1),     # grayscale, 1 byte/pixel
    "RGB": (2, 3),   # truecolor, 3 bytes/pixel
    "RGBA": (6, 4),  # truecolor with alpha, 4 bytes/pixel
}


@dataclass(frozen=True)
class ImageMeta:
    """Header metadata for a decoded image."""

    width: int
    height: int
    bpp: int
    format: str
    offset_x: int = 0
    offset_y: int = 0


@dataclass(frozen=True)
class DecodedImage:
    """Raw row-major top-down pixel buffer ready for encoding."""

    width: int
    height: int
    mode: str  # "L", "RGB", or "RGBA"
    pixels: bytes
    offset_x: int = 0
    offset_y: int = 0


def validate_image_dimensions(
    width: int,
    height: int,
    *,
    max_dim: int = MAX_IMAGE_DIM,
    max_pixels: int = MAX_IMAGE_PIXELS,
    fmt: str = "image",
) -> None:
    """Raise CorruptArchiveError on invalid or excessive image dimensions."""
    if width <= 0 or height <= 0:
        raise CorruptArchiveError(f"{fmt}: invalid dimensions {width}x{height}")
    if width > max_dim or height > max_dim:
        raise CorruptArchiveError(
            f"{fmt}: dimensions {width}x{height} exceed limit {max_dim}"
        )
    if width * height > max_pixels:
        raise CorruptArchiveError(
            f"{fmt}: pixel count {width * height} exceeds limit {max_pixels}"
        )


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type)
    crc = zlib.crc32(data, crc) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def encode_png(image: DecodedImage) -> bytes:
    """Encode a top-down DecodedImage as standard PNG bytes (stdlib only)."""
    if image.mode not in _MODE_INFO:
        raise ValueError(f"Unsupported image mode for PNG encoding: {image.mode!r}")
    color_type, channels = _MODE_INFO[image.mode]
    validate_image_dimensions(image.width, image.height, fmt="PNG")
    stride = image.width * channels
    expected_len = stride * image.height
    if len(image.pixels) != expected_len:
        raise CorruptArchiveError(
            f"PNG: pixel buffer length {len(image.pixels)} != expected {expected_len}"
        )

    raw = bytearray((stride + 1) * image.height)
    dst = 0
    src = 0
    pixels = image.pixels
    for _ in range(image.height):
        raw[dst] = 0  # filter type 0 (None)
        raw[dst + 1 : dst + 1 + stride] = pixels[src : src + stride]
        dst += stride + 1
        src += stride

    ihdr = struct.pack(">IIBBBBB", image.width, image.height, 8, color_type, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=6)
    return (
        _PNG_SIGNATURE
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


def bgra_to_rgba(data: bytes, *, force_opaque: bool = False) -> bytes:
    """Convert BGRA32 byte buffer to RGBA32."""
    n = len(data) - (len(data) % 4)
    out = bytearray(n)
    out[0:n:4] = data[2:n:4]
    out[1:n:4] = data[1:n:4]
    out[2:n:4] = data[0:n:4]
    if force_opaque:
        out[3:n:4] = b"\xff" * (n // 4)
    else:
        out[3:n:4] = data[3:n:4]
    return bytes(out)


def bgr_to_rgb(data: bytes) -> bytes:
    """Convert BGR24 byte buffer to RGB24."""
    n = len(data) - (len(data) % 3)
    out = bytearray(n)
    out[0:n:3] = data[2:n:3]
    out[1:n:3] = data[1:n:3]
    out[2:n:3] = data[0:n:3]
    return bytes(out)


def bgr555_to_rgb(data: bytes) -> bytes:
    """Convert little-endian BGR555 (16-bit) buffer to RGB24."""
    count = len(data) // 2
    out = bytearray(count * 3)
    j = 0
    for (val,) in struct.iter_unpack("<H", data[: count * 2]):
        b = (val & 0x1F) << 3
        g = ((val >> 5) & 0x1F) << 3
        r = ((val >> 10) & 0x1F) << 3
        out[j] = r | (r >> 5)
        out[j + 1] = g | (g >> 5)
        out[j + 2] = b | (b >> 5)
        j += 3
    return bytes(out)


def bgr565_to_rgb(data: bytes) -> bytes:
    """Convert little-endian BGR565 (16-bit) buffer to RGB24."""
    count = len(data) // 2
    out = bytearray(count * 3)
    j = 0
    for (val,) in struct.iter_unpack("<H", data[: count * 2]):
        b = (val & 0x1F) << 3
        g = ((val >> 5) & 0x3F) << 2
        r = ((val >> 11) & 0x1F) << 3
        out[j] = r | (r >> 5)
        out[j + 1] = g | (g >> 6)
        out[j + 2] = b | (b >> 5)
        j += 3
    return bytes(out)


def flip_rows(pixels: bytes, width: int, height: int, channels: int) -> bytes:
    """Flip a bottom-up pixel buffer into top-down row order."""
    stride = width * channels
    expected = stride * height
    if len(pixels) < expected:
        raise CorruptArchiveError(
            f"Image buffer too short for flip: {len(pixels)} < {expected}"
        )
    out = bytearray(expected)
    for y in range(height):
        src_row = (height - 1 - y) * stride
        dst_row = y * stride
        out[dst_row : dst_row + stride] = pixels[src_row : src_row + stride]
    return bytes(out)


def apply_palette_indexed(
    indices: bytes,
    palette_bgra: bytes,
    *,
    width: int,
    height: int,
    stride: int | None = None,
    has_alpha: bool = False,
) -> bytes:
    """Expand 8-bit paletted pixels using a 4-byte-per-entry BGRA palette."""
    row_stride = width if stride is None else stride
    channels = 4 if has_alpha else 3
    out = bytearray(width * height * channels)
    pal_count = len(palette_bgra) // 4
    if pal_count == 0:
        raise CorruptArchiveError("Palette is empty")

    dst = 0
    for y in range(height):
        src_row = y * row_stride
        for x in range(width):
            idx = indices[src_row + x]
            if idx >= pal_count:
                idx = 0
            p = idx * 4
            out[dst] = palette_bgra[p + 2]
            out[dst + 1] = palette_bgra[p + 1]
            out[dst + 2] = palette_bgra[p]
            if has_alpha:
                out[dst + 3] = palette_bgra[p + 3]
            dst += channels
    return bytes(out)


class NativeImageDecoder(abc.ABC):
    """Abstract base class for pure-Python native image decoders."""

    tag: ClassVar[str]
    kind: ClassVar[str] = "image"
    description: ClassVar[str] = ""
    extensions: ClassVar[tuple[str, ...]] = ()
    aliases: ClassVar[tuple[str, ...]] = ()

    @abc.abstractmethod
    def probe(self, reader: BinaryReader) -> bool:
        """Return True if this decoder recognizes the binary stream."""

    @abc.abstractmethod
    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Read image dimensions and metadata without decoding pixels."""

    @abc.abstractmethod
    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode image bytes into a top-down DecodedImage."""


_IMAGE_REGISTRY: dict[str, NativeImageDecoder] = {}
_PRIMARY_IMAGE_DECODERS: list[NativeImageDecoder] = []
_IMAGE_DECODERS_LOADED = False


def register_image_decoder(cls: type[NativeImageDecoder]) -> type[NativeImageDecoder]:
    """Decorator registering a NativeImageDecoder implementation."""
    instance = cls()
    key = instance.tag.upper()
    if key in _IMAGE_REGISTRY:
        existing = _IMAGE_REGISTRY[key]
        if type(existing) is not cls:
            raise ValueError(
                f"Duplicate image decoder tag {instance.tag!r}: "
                f"{type(existing).__name__} vs {cls.__name__}"
            )
        return cls
    _IMAGE_REGISTRY[key] = instance
    _PRIMARY_IMAGE_DECODERS.append(instance)
    for alias in instance.aliases:
        alias_key = alias.upper()
        if alias_key not in _IMAGE_REGISTRY:
            _IMAGE_REGISTRY[alias_key] = instance
    return cls


def ensure_image_decoders_loaded() -> None:
    """Auto-discover and import all modules under `garex.backends.native.images`."""
    global _IMAGE_DECODERS_LOADED
    if _IMAGE_DECODERS_LOADED:
        return
    import garex.backends.native.images as images_pkg

    for module_info in sorted(pkgutil.iter_modules(images_pkg.__path__), key=lambda m: m.name):
        if module_info.name.startswith("_"):
            continue
        importlib.import_module(f"garex.backends.native.images.{module_info.name}")
    _IMAGE_DECODERS_LOADED = True


def get_native_image_decoder(tag: str) -> NativeImageDecoder | None:
    """Look up a native image decoder by tag or alias (case-insensitive)."""
    ensure_image_decoders_loaded()
    return _IMAGE_REGISTRY.get(tag.upper())


def list_native_image_decoders() -> list[NativeImageDecoder]:
    """Return deduplicated list of registered native image decoders."""
    ensure_image_decoders_loaded()
    return list(_PRIMARY_IMAGE_DECODERS)


def probe_native_image(reader: BinaryReader) -> NativeImageDecoder | None:
    """Probe the reader against all registered native image decoders."""
    ensure_image_decoders_loaded()
    for dec in _PRIMARY_IMAGE_DECODERS:
        reader.seek(0)
        try:
            if dec.probe(reader):
                reader.seek(0)
                return dec
        except Exception:
            continue
    reader.seek(0)
    return None
