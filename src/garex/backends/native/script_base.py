"""Base infrastructure for pure-Python native script decoders/recognizers.

Provides:
- `ScriptMeta` and `DecodedScript` immutable dataclasses.
- `NativeScriptDecoder` base class and deduplicated auto-discovery registry.
"""

from __future__ import annotations

import abc
import importlib
import pkgutil
from dataclasses import dataclass
from typing import ClassVar

from garex.backends.native.binary import BinaryReader

MAX_SCRIPT_BYTES = 64 * 1024 * 1024  # 64 MiB safety cap


@dataclass(frozen=True)
class ScriptMeta:
    """Header metadata for a script file."""

    format: str
    encoding: str = "utf-8"
    byte_length: int = 0
    is_binary: bool = False


@dataclass(frozen=True)
class DecodedScript:
    """Decoded script payload (raw bytes and optional text representation)."""

    format: str
    data: bytes
    encoding: str = "utf-8"
    text: str | None = None


class NativeScriptDecoder(abc.ABC):
    """Abstract base class for pure-Python native script decoders."""

    tag: ClassVar[str]
    kind: ClassVar[str] = "script"
    description: ClassVar[str] = ""
    extensions: ClassVar[tuple[str, ...]] = ()
    aliases: ClassVar[tuple[str, ...]] = ()

    @abc.abstractmethod
    def probe(self, reader: BinaryReader) -> bool:
        """Return True if this decoder recognizes the binary stream."""

    @abc.abstractmethod
    def read_meta(self, reader: BinaryReader) -> ScriptMeta:
        """Read script metadata without decoding the full file."""

    @abc.abstractmethod
    def decode(self, reader: BinaryReader) -> DecodedScript:
        """Decode script stream into normalized bytes/text."""


_SCRIPT_REGISTRY: dict[str, NativeScriptDecoder] = {}
_PRIMARY_SCRIPT_DECODERS: list[NativeScriptDecoder] = []
_SCRIPT_DECODERS_LOADED = False


def register_script_decoder(cls: type[NativeScriptDecoder]) -> type[NativeScriptDecoder]:
    """Decorator registering a NativeScriptDecoder implementation."""
    instance = cls()
    key = instance.tag.upper()
    if key in _SCRIPT_REGISTRY:
        existing = _SCRIPT_REGISTRY[key]
        if type(existing) is not cls:
            raise ValueError(
                f"Duplicate script decoder tag {instance.tag!r}: "
                f"{type(existing).__name__} vs {cls.__name__}"
            )
        return cls
    _SCRIPT_REGISTRY[key] = instance
    _PRIMARY_SCRIPT_DECODERS.append(instance)
    for alias in instance.aliases:
        alias_key = alias.upper()
        if alias_key not in _SCRIPT_REGISTRY:
            _SCRIPT_REGISTRY[alias_key] = instance
    return cls


def ensure_script_decoders_loaded() -> None:
    """Auto-discover and import all modules under `garex.backends.native.scripts`."""
    global _SCRIPT_DECODERS_LOADED
    if _SCRIPT_DECODERS_LOADED:
        return
    import garex.backends.native.scripts as scripts_pkg

    for module_info in sorted(pkgutil.iter_modules(scripts_pkg.__path__), key=lambda m: m.name):
        if module_info.name.startswith("_"):
            continue
        importlib.import_module(f"garex.backends.native.scripts.{module_info.name}")
    _SCRIPT_DECODERS_LOADED = True


def get_native_script_decoder(tag: str) -> NativeScriptDecoder | None:
    """Look up a native script decoder by tag or alias (case-insensitive)."""
    ensure_script_decoders_loaded()
    return _SCRIPT_REGISTRY.get(tag.upper())


def list_native_script_decoders() -> list[NativeScriptDecoder]:
    """Return deduplicated list of registered native script decoders."""
    ensure_script_decoders_loaded()
    return list(_PRIMARY_SCRIPT_DECODERS)


def probe_native_script(reader: BinaryReader) -> NativeScriptDecoder | None:
    """Probe the reader against all registered native script decoders."""
    ensure_script_decoders_loaded()
    for dec in _PRIMARY_SCRIPT_DECODERS:
        reader.seek(0)
        try:
            if dec.probe(reader):
                reader.seek(0)
                return dec
        except Exception:
            continue
    reader.seek(0)
    return None
