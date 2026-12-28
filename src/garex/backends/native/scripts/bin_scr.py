"""Generic binary script container reader."""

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
class BinScriptDecoder(NativeScriptDecoder):
    """Generic binary script format reader (`.scr`, `.bin`)."""

    tag: ClassVar[str] = "SCR"
    description: ClassVar[str] = "Binary script format"
    extensions: ClassVar[tuple[str, ...]] = ("scr", "bin")
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        if reader.length <= 0 or reader.length > MAX_SCRIPT_BYTES:
            return False
        if reader.path is None or reader.path.suffix.lower() != ".scr":
            return False
        return True

    def read_meta(self, reader: BinaryReader) -> ScriptMeta:
        if reader.length < 0 or reader.length > MAX_SCRIPT_BYTES:
            raise CorruptArchiveError("SCR: script exceeds size limit")
        return ScriptMeta(format=self.tag, encoding="binary", byte_length=reader.length, is_binary=True)

    def decode(self, reader: BinaryReader) -> DecodedScript:
        if reader.length < 0 or reader.length > MAX_SCRIPT_BYTES:
            raise CorruptArchiveError("SCR: script exceeds size limit")
        reader.seek(0)
        data = reader.read_bytes(reader.length)
        return DecodedScript(format=self.tag, data=data, encoding="binary", text=None)
