# SCR/AMI (Amaterasu Translation Script)

## Overview

`SCR/AMI` is the binary script container used inside Amaterasu Translation (`.ami` / `.amr`) archives (e.g., *Muv-Luv* Amaterasu patch). It stores an indexed table of CP932-encoded text lines with numeric line IDs.

## Binary Layout

All multi-byte integers are little-endian.

### Header (12 bytes)

| Offset | Size | Type | Field | Description |
|---:|---:|---|---|---|
| `0x00` | 4 | `uint32` | `signature` | Magic bytes `SCR\x00` (`0x00524353`) |
| `0x04` | 4 | `uint32` | `script_type` | Script type identifier |
| `0x08` | 4 | `uint32` | `count` | Number of text line entries in the index table |

### Index Table (`12 * count` bytes starting at `0x0C`)

| Offset | Size | Type | Field | Description |
|---:|---:|---|---|---|
| `0x00` | 4 | `uint32` | `offset` | Byte offset of the line payload from the start of the file |
| `0x04` | 4 | `int32` | `size` | Byte length of the line payload (excluding optional trailing NUL byte) |
| `0x08` | 4 | `uint32` | `id` | Numeric line identifier |

### Line Data

Each index entry points to `size` bytes of CP932-encoded text. Writers append a single NUL (`0x00`) terminator byte after each line's payload, though the reader consumes exactly `size` bytes.

## Validation Rules

- Minimum file size is 12 bytes; maximum allowed size is `MAX_SCRIPT_BYTES` (64 MiB).
- `signature` must equal `b"SCR\x00"` (`0x00524353`).
- The index table must fit within the file (`count <= (file_length - 12) // 12`).
- For each index entry:
  - `offset < file_length`
  - `size >= 0`
  - `offset + size <= file_length`

## Decoding Output

- `read_meta()` returns `ScriptMeta(format="SCR/AMI", encoding="cp932", byte_length=file_length, is_binary=True)`.
- `decode()` returns `DecodedScript(format="SCR/AMI", data=raw_bytes, encoding="cp932", text=formatted_lines)` where each line is decoded with CP932 (`errors="replace"`) and formatted as `f"{id:08x}: {text}"` joined by `"\n"`.

## References

- https://github.com/morkt/GARbro/blob/master/ArcFormats/Amaterasu/ArcAMI.cs
