"""UTAGE Unity engine `.dsm` script decoder."""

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
class UtageDsmScriptDecoder(NativeScriptDecoder):
    """UTAGE Unity engine `.dsm` script file decoder."""

    tag: ClassVar[str] = "DSM/UTAGE"
    description: ClassVar[str] = "UTAGE Unity engine script file"
    extensions: ClassVar[tuple[str, ...]] = ("dsm",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        if reader.length <= 0 or reader.length > MAX_SCRIPT_BYTES:
            return False
        return reader.path is not None and reader.path.suffix.lower() == ".dsm"

    def read_meta(self, reader: BinaryReader) -> ScriptMeta:
        if reader.length <= 0 or reader.length > MAX_SCRIPT_BYTES:
            raise CorruptArchiveError("DSM/UTAGE: invalid or oversized script")
        return ScriptMeta(format=self.tag, encoding="utf-8", byte_length=reader.length, is_binary=False)

    def decode(self, reader: BinaryReader) -> DecodedScript:
        if reader.length <= 0 or reader.length > MAX_SCRIPT_BYTES:
            raise CorruptArchiveError("DSM/UTAGE: invalid or oversized script")
        reader.seek(0)
        data = reader.read_bytes(reader.length)
        text = data.decode("utf-8", errors="replace")
        return DecodedScript(format=self.tag, data=data, encoding="utf-8", text=text)
