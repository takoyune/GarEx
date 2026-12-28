"""Generic unidentified `.dat` script/data file reader."""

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
class DatGenericScriptDecoder(NativeScriptDecoder):
    """Fallback reader for generic binary `.dat` files."""

    tag: ClassVar[str] = "DAT/GENERIC"
    description: ClassVar[str] = "Unidentified data file"
    extensions: ClassVar[tuple[str, ...]] = ("dat",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        # Never hijack unknown archives during automatic probing; lookup by tag only.
        return False

    def read_meta(self, reader: BinaryReader) -> ScriptMeta:
        if reader.length < 0 or reader.length > MAX_SCRIPT_BYTES:
            raise CorruptArchiveError("DAT/GENERIC: file exceeds size limit")
        return ScriptMeta(format=self.tag, encoding="binary", byte_length=reader.length, is_binary=True)

    def decode(self, reader: BinaryReader) -> DecodedScript:
        if reader.length < 0 or reader.length > MAX_SCRIPT_BYTES:
            raise CorruptArchiveError("DAT/GENERIC: file exceeds size limit")
        reader.seek(0)
        data = reader.read_bytes(reader.length)
        return DecodedScript(format=self.tag, data=data, encoding="binary", text=None)
