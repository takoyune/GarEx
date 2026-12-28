"""Plain text script decoder (UTF-8 / UTF-16 / CP932)."""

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


def _detect_encoding_and_decode(data: bytes) -> tuple[str, str]:
    if data.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig", data.decode("utf-8-sig", errors="replace")
    if data.startswith(b"\xff\xfe"):
        return "utf-16-le", data[2:].decode("utf-16-le", errors="replace")
    if data.startswith(b"\xfe\xff"):
        return "utf-16-be", data[2:].decode("utf-16-be", errors="replace")
    try:
        return "utf-8", data.decode("utf-8")
    except UnicodeDecodeError:
        return "cp932", data.decode("cp932", errors="replace")


@register_script_decoder
class TxtScriptDecoder(NativeScriptDecoder):
    """Plain text visual novel script/text file decoder."""

    tag: ClassVar[str] = "TXT"
    description: ClassVar[str] = "Plain text script file"
    extensions: ClassVar[tuple[str, ...]] = ("txt",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        if reader.length <= 0 or reader.length > MAX_SCRIPT_BYTES:
            return False
        if reader.path is None or reader.path.suffix.lower() != ".txt":
            return False
        reader.seek(0)
        head = reader.read_bytes(min(512, reader.length))
        if head.startswith((b"\xff\xfe", b"\xfe\xff")):
            return True
        return b"\x00" not in head

    def read_meta(self, reader: BinaryReader) -> ScriptMeta:
        if reader.length < 0 or reader.length > MAX_SCRIPT_BYTES:
            raise CorruptArchiveError("TXT: script exceeds size limit")
        reader.seek(0)
        sample = reader.read_bytes(min(4096, reader.length))
        enc, _ = _detect_encoding_and_decode(sample)
        return ScriptMeta(format=self.tag, encoding=enc, byte_length=reader.length, is_binary=False)

    def decode(self, reader: BinaryReader) -> DecodedScript:
        if reader.length < 0 or reader.length > MAX_SCRIPT_BYTES:
            raise CorruptArchiveError("TXT: script exceeds size limit")
        reader.seek(0)
        data = reader.read_bytes(reader.length)
        enc, text = _detect_encoding_and_decode(data)
        return DecodedScript(format=self.tag, data=data, encoding=enc, text=text)
