"""GsWin / GsPack SCW script decoder (signature-verified binary passthrough).

Reference:
    https://github.com/morkt/GARbro/blob/master/ArcFormats/GsPack/ArcGsPack.cs
"""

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

# Little-endian uint32 signatures from GsScriptFormat in ArcGsPack.cs:
# 0x20574353 ('SCW '), 0x35776353 ('Scw5'), 0x34776353 ('Scw4')
_SCW_SIGNATURES: tuple[bytes, ...] = (b"SCW ", b"Scw5", b"Scw4")
_MIN_SCW_SIZE = 4


def _validate_scw(reader: BinaryReader) -> None:
    if reader.length < _MIN_SCW_SIZE or reader.length > MAX_SCRIPT_BYTES:
        raise CorruptArchiveError(
            f"SCW: invalid or oversized script length ({reader.length} bytes)"
        )
    reader.seek(0)
    magic = reader.read_bytes(_MIN_SCW_SIZE)
    if magic not in _SCW_SIGNATURES:
        raise CorruptArchiveError(f"SCW: invalid signature {magic!r}")


@register_script_decoder
class GspackScwScriptDecoder(NativeScriptDecoder):
    """GsWin / GsPack script format (`SCW `, `Scw5`, `Scw4`)."""

    tag: ClassVar[str] = "SCW"
    description: ClassVar[str] = "GsWin script file"
    extensions: ClassVar[tuple[str, ...]] = ("scw",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        if reader.length < _MIN_SCW_SIZE or reader.length > MAX_SCRIPT_BYTES:
            return False
        reader.seek(0)
        return reader.read_bytes(_MIN_SCW_SIZE) in _SCW_SIGNATURES

    def read_meta(self, reader: BinaryReader) -> ScriptMeta:
        _validate_scw(reader)
        return ScriptMeta(
            format=self.tag,
            encoding="binary",
            byte_length=reader.length,
            is_binary=True,
        )

    def decode(self, reader: BinaryReader) -> DecodedScript:
        _validate_scw(reader)
        reader.seek(0)
        data = reader.read_bytes(reader.length)
        return DecodedScript(
            format=self.tag,
            data=data,
            encoding="binary",
            text=None,
        )
