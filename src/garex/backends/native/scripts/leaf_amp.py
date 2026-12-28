"""Leaf engine internal file (`AMP/LEAF`) script reader."""

from __future__ import annotations

from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.script_base import (
    MAX_SCRIPT_BYTES,
    DecodedScript,
    NativeScriptDecoder,
    ScriptMeta,
    register_script_decoder,
)
from garex.errors import CorruptArchiveError


@register_script_decoder
class LeafAmpScriptDecoder(NativeScriptDecoder):
    """Leaf engine internal file format (`AMP/LEAF`)."""

    tag: ClassVar[str] = "AMP/LEAF"
    description: ClassVar[str] = "Leaf engine internal file"
    extensions: ClassVar[tuple[str, ...]] = ("amp",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        if reader.length <= 0 or reader.length > MAX_SCRIPT_BYTES:
            return False
        if reader.path is None or reader.path.suffix.lower() != ".amp":
            return False
        return True

    def read_meta(self, reader: BinaryReader) -> ScriptMeta:
        if reader.length <= 0 or reader.length > MAX_SCRIPT_BYTES:
            raise CorruptArchiveError("AMP/LEAF: empty or oversized file")
        return ScriptMeta(
            format=self.tag,
            encoding="binary",
            byte_length=reader.length,
            is_binary=True,
        )

    def decode(self, reader: BinaryReader) -> DecodedScript:
        if reader.length <= 0 or reader.length > MAX_SCRIPT_BYTES:
            raise CorruptArchiveError("AMP/LEAF: empty or oversized file")
        reader.seek(0)
        data = reader.read_bytes(reader.length)
        return DecodedScript(
            format=self.tag,
            data=data,
            encoding="binary",
            text=None,
        )
