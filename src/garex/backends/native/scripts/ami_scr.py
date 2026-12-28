"""Amaterasu Translation SCR/AMI binary script decoder."""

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

_SCR_MAGIC = b"SCR\x00"
_HEADER_SIZE = 12
_ENTRY_SIZE = 12


def _read_header(reader: BinaryReader) -> tuple[int, int]:
    """Validate and return (script_type, count) from an SCR/AMI header."""
    length = reader.length
    if length < _HEADER_SIZE or length > MAX_SCRIPT_BYTES:
        raise CorruptArchiveError(
            f"SCR/AMI: invalid script length {length} (expected {_HEADER_SIZE}..{MAX_SCRIPT_BYTES})"
        )
    reader.seek(0)
    magic = reader.read_bytes(4)
    if magic != _SCR_MAGIC:
        raise CorruptArchiveError(f"SCR/AMI: invalid signature {magic!r}")
    script_type = reader.read_u32_le()
    count = reader.read_u32_le()
    max_entries = (length - _HEADER_SIZE) // _ENTRY_SIZE
    if count > max_entries:
        raise CorruptArchiveError(
            f"SCR/AMI: index count {count} exceeds available bytes (max {max_entries})"
        )
    return script_type, count


@register_script_decoder
class AmiScrScriptDecoder(NativeScriptDecoder):
    """Amaterasu Translation script format (`.scr`, magic `SCR\\x00`)."""

    tag: ClassVar[str] = "SCR/AMI"
    description: ClassVar[str] = "Amaterasu Translation script"
    extensions: ClassVar[tuple[str, ...]] = ("scr",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        if reader.length < _HEADER_SIZE or reader.length > MAX_SCRIPT_BYTES:
            return False
        reader.seek(0)
        if reader.read_bytes(4) != _SCR_MAGIC:
            return False
        _script_type = reader.read_u32_le()
        count = reader.read_u32_le()
        return count <= (reader.length - _HEADER_SIZE) // _ENTRY_SIZE

    def read_meta(self, reader: BinaryReader) -> ScriptMeta:
        _read_header(reader)
        return ScriptMeta(
            format=self.tag,
            encoding="cp932",
            byte_length=reader.length,
            is_binary=True,
        )

    def decode(self, reader: BinaryReader) -> DecodedScript:
        length = reader.length
        _script_type, count = _read_header(reader)

        entries: list[tuple[int, int, int]] = []
        for idx in range(count):
            offset = reader.read_u32_le()
            size = reader.read_i32_le()
            line_id = reader.read_u32_le()
            if offset >= length:
                raise CorruptArchiveError(
                    f"SCR/AMI: entry {idx} offset {offset} out of bounds (length {length})"
                )
            if size < 0 or offset + size > length:
                raise CorruptArchiveError(
                    f"SCR/AMI: entry {idx} invalid size {size} at offset {offset} (length {length})"
                )
            entries.append((offset, size, line_id))

        formatted_lines: list[str] = []
        for offset, size, line_id in entries:
            reader.seek(offset)
            line_bytes = reader.read_bytes(size)
            text = line_bytes.decode("cp932", errors="replace")
            formatted_lines.append(f"{line_id:08x}: {text}")

        reader.seek(0)
        raw_data = reader.read_bytes(length)
        return DecodedScript(
            format=self.tag,
            data=raw_data,
            encoding="cp932",
            text="\n".join(formatted_lines),
        )
