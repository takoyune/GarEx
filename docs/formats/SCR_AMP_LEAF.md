# Leaf Engine Internal File (`AMP/LEAF`)

- **Tag:** `AMP/LEAF`
- **Engine:** Leaf
- **Extension:** `.amp`
- **Type:** `""` (generic internal file, `GenericScriptFormat`)
- **Reference:** https://github.com/morkt/GARbro/blob/master/ArcFormats/Leaf/ArcPAK.cs

## Overview

`AMP/LEAF` represents Leaf engine internal files stored inside `PAK/KCAP` archives (where `KcapOpener.ContainedFormats` includes `"AMP/LEAF"`). In the reference implementation, `AmpFormat` inherits from `GenericScriptFormat` with no file signature (`Signature == 0`), treating the entry payload as raw binary bytes.

## Header & Signature

| Field | Value | Description |
|-------|-------|-------------|
| `Tag` | `"AMP/LEAF"` | Format identifier |
| `Type` | `""` | Generic script resource type |
| `Signature` | `0` | No magic header signature |
| `Description` | `"Leaf engine internal file"` | Human-readable description |

## Decoding Behavior

1. **Probing:** Because `Signature == 0`, automatic probing requires a non-empty stream within `MAX_SCRIPT_BYTES` (64 MiB) and a `.amp` file extension to avoid matching unrelated binary files.
2. **Bounds Validation:** `read_meta()` and `decode()` reject empty (`length <= 0`) or oversized (`length > MAX_SCRIPT_BYTES`) streams with `CorruptArchiveError`.
3. **Metadata:** Returns `ScriptMeta(format="AMP/LEAF", encoding="binary", byte_length=reader.length, is_binary=True)`.
4. **Payload:** Reads the entire stream from offset `0` and returns `DecodedScript(format="AMP/LEAF", data=raw_bytes, encoding="binary", text=None)`.
