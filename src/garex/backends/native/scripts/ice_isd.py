"""Ice Soft binary script (`.isd`) decoder."""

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

_ISD_MAGIC = b"ISD"


@register_script_decoder
class IceIsdScriptDecoder(NativeScriptDecoder):
    """Ice Soft binary script format (`.isd`)."""

    tag: ClassVar[str] = "ISD"
    description: ClassVar[str] = "Ice Soft binary script"
    extensions: ClassVar[tuple[str, ...]] = ("isd",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        if reader.length < 4 or reader.length > MAX_SCRIPT_BYTES:
            return False
        if reader.path is not None and reader.path.suffix.lower() == ".isd":
            return True
        reader.seek(0)
        return reader.read_bytes(3) == _ISD_MAGIC

    def read_meta(self, reader: BinaryReader) -> ScriptMeta:
        if reader.length < 4 or reader.length > MAX_SCRIPT_BYTES:
            raise CorruptArchiveError("ISD: invalid or oversized script")
        return ScriptMeta(format=self.tag, encoding="binary", byte_length=reader.length, is_binary=True)

    def decode(self, reader: BinaryReader) -> DecodedScript:
        if reader.length < 4 or reader.length > MAX_SCRIPT_BYTES:
            raise CorruptArchiveError("ISD: invalid or oversized script")
        reader.seek(0)
        data = reader.read_bytes(reader.length)
        return DecodedScript(format=self.tag, data=data, encoding="binary", text=None)
