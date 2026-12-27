"""Abstract base backend interface for garex.

Both BridgeBackend and NativeBackend implement this contract.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
import io
from pathlib import Path
import tempfile
from typing import TYPE_CHECKING, Any, BinaryIO

if TYPE_CHECKING:
    from garex.models import ArchiveInfo, Entry, FormatInfo


class BaseBackend(ABC):
    """Abstract interface defining required backend capabilities."""

    @abstractmethod
    def probe(self, path: Path) -> dict[str, Any] | None:
        """Check whether the backend recognizes the format of the given path."""

    @abstractmethod
    def list_entries(self, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Open archive and list all entries."""

    @abstractmethod
    def supported_formats(self) -> list[FormatInfo]:
        """Return all resource formats supported by this backend."""

    @abstractmethod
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
        """Extract one or all entries from an archive into destination directory."""

    def read_entry(
        self,
        path: Path,
        entry: Entry | str,
        scheme: str | None = None,
    ) -> bytes:
        """Read a single entry's raw bytes.

        Default implementation extracts to a temporary directory. Backends
        supporting direct in-memory reads (such as NativeBackend) should override this.
        """
        entry_name = entry if isinstance(entry, str) else entry.name
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            res = self.extract(path, tmp_path, entry=entry_name, scheme=scheme)
            if res and res.get("entries"):
                target = tmp_path / res["entries"][0].replace("\\", "/")
            else:
                target = tmp_path / entry_name.replace("\\", "/")
            if not target.is_file():
                raise KeyError(f"Entry '{entry_name}' not found in archive '{path.name}'")
            return target.read_bytes()

    def open_entry(
        self,
        path: Path,
        entry: Entry | str,
        scheme: str | None = None,
    ) -> BinaryIO:
        """Return a readable binary stream for a single archive entry."""
        return io.BytesIO(self.read_entry(path, entry, scheme=scheme))

    @abstractmethod
    def convert_image(
        self,
        path: Path,
        destination: Path,
        format: str = "PNG",
    ) -> dict[str, Any]:
        """Convert a standalone visual novel image to standard format."""

    @abstractmethod
    def convert_audio(
        self,
        path: Path,
        destination: Path,
        format: str = "WAV",
    ) -> dict[str, Any]:
        """Convert a standalone visual novel audio track to standard format."""

    @abstractmethod
    def create_archive(
        self,
        path: Path,
        files: list[str],
        base_dir: Path | None = None,
        format: str | None = None,
    ) -> dict[str, Any]:
        """Create an archive from a list of files."""


