"""NScripter script decoder (`nscript.dat` XOR 0x84 & plaintext scripts)."""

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

_XOR_84_TABLE = bytes(b ^ 0x84 for b in range(256))


@register_script_decoder
class NScripterScriptDecoder(NativeScriptDecoder):
    """NScripter engine script file decoder (`nscript.dat` XOR 0x84)."""

    tag: ClassVar[str] = "NScripter"
    description: ClassVar[str] = "NScripter engine script file"
    extensions: ClassVar[tuple[str, ...]] = ("nscripter",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        if reader.length <= 0 or reader.length > MAX_SCRIPT_BYTES:
            return False
        if reader.path is None:
            return False
        return reader.path.name.lower() == "nscript.dat" or reader.path.suffix.lower() == ".nscripter"

    def read_meta(self, reader: BinaryReader) -> ScriptMeta:
        if reader.length <= 0 or reader.length > MAX_SCRIPT_BYTES:
            raise CorruptArchiveError("NScripter: invalid or oversized script")
        return ScriptMeta(format=self.tag, encoding="cp932", byte_length=reader.length, is_binary=False)

    def decode(self, reader: BinaryReader) -> DecodedScript:
        if reader.length <= 0 or reader.length > MAX_SCRIPT_BYTES:
            raise CorruptArchiveError("NScripter: invalid or oversized script")
        reader.seek(0)
        raw = reader.read_bytes(reader.length)
        decoded = raw.translate(_XOR_84_TABLE)
        text = decoded.decode("cp932", errors="replace")
        return DecodedScript(format=self.tag, data=decoded, encoding="cp932", text=text)
