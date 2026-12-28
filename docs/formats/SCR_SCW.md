# SCW (GsWin Script File)

## Overview

`SCW` is the script format used by GsWin / GsPack visual novel titles. It is registered in GARbro as a `GenericScriptFormat` recognizer with three 4-byte ASCII magic signatures.

- **Tag:** `SCW`
- **Kind:** Script (binary)
- **Extensions:** `.scw` (extension-agnostic; detected by signature)
- **Reference:** https://github.com/morkt/GARbro/blob/master/ArcFormats/GsPack/ArcGsPack.cs

## Format Layout

`ArcGsPack.cs` defines `GsScriptFormat` solely by its three little-endian `uint32` magic signatures:

| Offset | Size | Value (LE `uint32`) | ASCII Magic | Description |
|--------|------|---------------------|-------------|-------------|
| `0x00` | 4 | `0x20574353` | `SCW ` | GsWin script file signature |
| `0x00` | 4 | `0x35776353` | `Scw5` | GsWin v5 script file signature |
| `0x00` | 4 | `0x34776353` | `Scw4` | GsWin v4 script file signature |
| `0x04` | var | — | — | Script payload bytes (passed through as binary) |

## Decoder Behavior

The native GarEx decoder (`GspackScwScriptDecoder`) in `garex.backends.native.scripts.gspack_scw`:

1. Validates stream length is between `4` bytes and `MAX_SCRIPT_BYTES` (64 MiB).
2. Reads the first 4 bytes at offset `0x00` and checks membership in `{b"SCW ", b"Scw5", b"Scw4"}`.
3. `read_meta()` returns `ScriptMeta(format="SCW", encoding="binary", byte_length=reader.length, is_binary=True)`.
4. `decode()` returns `DecodedScript(format="SCW", data=<raw bytes>, encoding="binary", text=None)`.
5. Raises `CorruptArchiveError` on invalid signature or out-of-bounds stream length.
