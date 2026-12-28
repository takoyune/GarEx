"""Native backend package for pure-Python format decoders.

Discovers and registers all format modules under `formats/` and provides
the BaseBackend implementation for native operations.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from garex.backends.base import BaseBackend
from garex.backends.native.base import (
    ensure_formats_loaded,
    get_native_format,
    list_native_formats,
    probe_native_format,
)
from garex.backends.native.audio_base import (
    ensure_audio_decoders_loaded,
    list_native_audio_decoders,
    probe_native_audio,
)
from garex.backends.native.script_base import (
    ensure_script_decoders_loaded,
    list_native_script_decoders,
    probe_native_script,
)
from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    encode_png,
    ensure_image_decoders_loaded,
    list_native_image_decoders,
    probe_native_image,
)
from garex.errors import UnsupportedFormatError
from garex.models import ArchiveInfo, Entry, FormatInfo
from garex.security import sanitize_entry_path


class NativeBackend(BaseBackend):
    """Pure Python backend dispatching to registered NativeFormat decoders."""

    def __init__(self) -> None:
        ensure_formats_loaded()
        ensure_image_decoders_loaded()
        ensure_audio_decoders_loaded()
        ensure_script_decoders_loaded()

    def probe(self, path: Path) -> dict[str, Any] | None:
        """Probe the file with native archive, image, and audio decoders."""
        abs_path = Path(path).resolve()
        if not abs_path.is_file():
            return None

        with BinaryReader.open_file(abs_path) as reader:
            fmt = probe_native_format(reader)
            if fmt is not None:
                return {
                    "recognized": True,
                    "format": fmt.tag,
                    "kind": fmt.kind,
                    "description": fmt.description,
                    "backend": "native",
                }
            img = probe_native_image(reader)
            if img is not None:
                return {
                    "recognized": True,
                    "format": img.tag,
                    "kind": img.kind,
                    "description": img.description,
                    "backend": "native",
                }
            aud = probe_native_audio(reader)
            if aud is not None:
                return {
                    "recognized": True,
                    "format": aud.tag,
                    "kind": aud.kind,
                    "description": aud.description,
                    "backend": "native",
                }
            scr = probe_native_script(reader)
            if scr is not None:
                return {
                    "recognized": True,
                    "format": scr.tag,
                    "kind": scr.kind,
                    "description": scr.description,
                    "backend": "native",
                }
        return None

    def list_entries(self, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """List entries using the matched native format."""
        abs_path = Path(path).resolve()
        with BinaryReader.open_file(abs_path) as reader:
            fmt = probe_native_format(reader)
            if fmt is None:
                raise UnsupportedFormatError(f"No native format recognized '{abs_path.name}'")
            return fmt.list_entries(reader, abs_path)

    def supported_formats(self) -> list[FormatInfo]:
        """Return all archive, image, audio, and script formats implemented natively."""
        ensure_formats_loaded()
        ensure_image_decoders_loaded()
        ensure_audio_decoders_loaded()
        ensure_script_decoders_loaded()
        items = [
            FormatInfo(
                tag=f.tag,
                kind=f.kind,
                description=f.description,
                extensions=f.extensions,
                can_create=f.can_write,
                status="native",
            )
            for f in list_native_formats()
        ]
        items.extend(
            FormatInfo(
                tag=d.tag,
                kind=d.kind,
                description=d.description,
                extensions=d.extensions,
                can_create=False,
                status="native",
            )
            for d in list_native_image_decoders()
        )
        items.extend(
            FormatInfo(
                tag=a.tag,
                kind=a.kind,
                description=a.description,
                extensions=a.extensions,
                can_create=False,
                status="native",
            )
            for a in list_native_audio_decoders()
        )
        items.extend(
            FormatInfo(
                tag=s.tag,
                kind=s.kind,
                description=s.description,
                extensions=s.extensions,
                can_create=False,
                status="native",
            )
            for s in list_native_script_decoders()
        )
        return items

    def read_entry(
        self,
        path: Path,
        entry: Entry | str,
        scheme: str | None = None,
    ) -> bytes:
        """Read a single entry directly into memory without touching the filesystem."""
        abs_path = Path(path).resolve()
        with BinaryReader.open_file(abs_path) as reader:
            fmt = probe_native_format(reader)
            if fmt is None:
                raise UnsupportedFormatError(f"No native format recognized '{abs_path.name}'")

            _, entries = fmt.list_entries(reader, abs_path)
            target_name = entry if isinstance(entry, str) else entry.name
            norm_entry = target_name.replace("\\", "/").lower()
            matched = next(
                (e for e in entries if e.name.replace("\\", "/").lower() == norm_entry),
                None,
            )
            if matched is None:
                raise KeyError(f"Entry '{target_name}' not found in archive '{abs_path.name}'")
            return fmt.read_entry(reader, matched)

    def extract(
        self,
        path: Path,
        destination: Path,
        entry: str | None = None,
        scheme: str | None = None,
        convert: bool = False,
        image_format: str = "PNG",
        audio_format: str = "WAV",
        progress_callback: Callable[[int, int, Entry], None] | None = None,
    ) -> dict[str, Any]:
        """Extract one or all entries using native format decoder."""
        abs_path = Path(path).resolve()
        dest_dir = Path(destination).resolve()
        dest_dir.mkdir(parents=True, exist_ok=True)

        with BinaryReader.open_file(abs_path) as reader:
            fmt = probe_native_format(reader)
            if fmt is None:
                raise UnsupportedFormatError(f"No native format recognized '{abs_path.name}'")

            _info, entries = fmt.list_entries(reader, abs_path)

            targets = entries
            if entry is not None:
                norm_entry = entry.replace("\\", "/").lower()
                targets = [e for e in entries if e.name.replace("\\", "/").lower() == norm_entry]
                if not targets:
                    raise KeyError(f"Entry '{entry}' not found in archive '{abs_path.name}'")

            extracted_count = 0
            total_bytes = 0
            extracted_names: list[str] = []
            total = len(targets)

            for idx, e in enumerate(targets, start=1):
                target_path = sanitize_entry_path(dest_dir, e.name)
                target_path.parent.mkdir(parents=True, exist_ok=True)

                data = fmt.read_entry(reader, e)
                target_path.write_bytes(data)

                extracted_count += 1
                total_bytes += len(data)
                extracted_names.append(e.name)

                if progress_callback is not None:
                    progress_callback(idx, total, e)

            return {
                "extracted_count": extracted_count,
                "total_bytes": total_bytes,
                "destination": str(dest_dir),
                "entries": extracted_names,
            }

    def convert_image(
        self,
        path: Path,
        destination: Path,
        format: str = "PNG",
    ) -> dict[str, Any]:
        """Convert a native image file to PNG (pure Python, zero dependencies)."""
        out_fmt = format.upper()
        if out_fmt != "PNG":
            raise UnsupportedFormatError(
                f"Native image conversion currently outputs PNG only (got {format!r})"
            )
        abs_path = Path(path).resolve()
        dest_path = Path(destination).resolve()
        with BinaryReader.open_file(abs_path) as reader:
            dec = probe_native_image(reader)
            if dec is None:
                raise UnsupportedFormatError(
                    f"No native image decoder recognized '{abs_path.name}'"
                )
            decoded = dec.decode(reader)
        png_bytes = encode_png(decoded)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(png_bytes)
        return {
            "source_format": dec.tag,
            "target_format": "PNG",
            "width": decoded.width,
            "height": decoded.height,
            "mode": decoded.mode,
            "path": str(dest_path),
            "bytes": len(png_bytes),
        }

    def convert_audio(
        self,
        path: Path,
        destination: Path,
        format: str = "WAV",
    ) -> dict[str, Any]:
        """Convert/unwrap a native audio file (pure Python, zero dependencies)."""
        abs_path = Path(path).resolve()
        dest_path = Path(destination).resolve()
        with BinaryReader.open_file(abs_path) as reader:
            dec = probe_native_audio(reader)
            if dec is None:
                raise UnsupportedFormatError(
                    f"No native audio decoder recognized '{abs_path.name}'"
                )
            decoded = dec.decode(reader)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(decoded.data)
        return {
            "source_format": dec.tag,
            "target_format": decoded.container.upper(),
            "sample_rate": decoded.sample_rate,
            "channels": decoded.channels,
            "bits_per_sample": decoded.bits_per_sample,
            "path": str(dest_path),
            "bytes": len(decoded.data),
        }

    def create_archive(
        self,
        path: Path,
        files: list[str],
        base_dir: Path | None = None,
        format: str | None = None,
    ) -> dict[str, Any]:
        if format is None:
            raise UnsupportedFormatError("Format tag must be specified for native creation")
        fmt = get_native_format(format)
        if fmt is None or not fmt.can_write:
            raise UnsupportedFormatError(f"Native creation not supported for format: {format}")

        dest_path = Path(path).resolve()
        dest_path.parent.mkdir(parents=True, exist_ok=True)

        with open(dest_path, "wb") as out_f:
            fmt.create(out_f, files, base_dir=base_dir)

        return {
            "format": fmt.tag,
            "path": str(dest_path),
            "entries_count": len(files),
        }
