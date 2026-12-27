# Technical Format Specification: SiglusEngine Scene.pck

- **Format Tag**: `SIGLUS/PCK` (Aliases: `SIGLUS`, `SCENE/PCK`)
- **Engine**: SiglusEngine (VisualArt's)
- **Primary Extension**: `.pck`
- **Reference**: Public SiglusEngine `Scene.pck` container layout documentation
- **Signatures**: Signature-less structured header (`header_size = 0x5C`)
- **Implementation**: `src/garex/backends/native/formats/siglus_pck.py`

---

## 1. Overview

SiglusEngine packages compiled scenario scripts (`.ss`) into a single `Scene.pck` container. The file begins with a fixed-size table directory describing variable metadata, command labels, scene names (encoded as UTF-16LE), scene offsets/lengths, and the scene payload section.

Commercial titles frequently enable an additional per-game key (`extra_key_use != 0`) stored in the game executable. Because no copyrighted game keys are bundled, GarEx treats non-zero `extra_key_use` strictly as an encrypted archive boundary and raises `EncryptedArchiveError`.

---

## 2. Binary Layout

All integer fields are **Little-Endian (LE)** signed 32-bit integers (`int32`).

### Header (`0x00` – `0x5B`, 92 bytes)

| Offset | Type | Field | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | `int32` | `header_size` | Header length in bytes (typically `0x5C` = 92) |
| `0x04` | `int32` | `var_info_offset` | Offset to variable info table |
| `0x08` | `int32` | `var_info_cnt` | Entry count of variable info table |
| `0x0C` | `int32` | `var_name_index_offset` | Offset to variable name index table |
| `0x10` | `int32` | `var_name_index_cnt` | Entry count of variable name index table |
| `0x14` | `int32` | `var_name_offset` | Offset to variable name UTF-16LE table |
| `0x18` | `int32` | `var_name_cnt` | Character count of variable name table |
| `0x1C` | `int32` | `cmd_label_offset` | Offset to command label table |
| `0x20` | `int32` | `cmd_label_cnt` | Entry count of command label table |
| `0x24` | `int32` | `cmd_name_index_offset` | Offset to command name index table |
| `0x28` | `int32` | `cmd_name_index_cnt` | Entry count of command name index table |
| `0x2C` | `int32` | `cmd_name_offset` | Offset to command name UTF-16LE table |
| `0x30` | `int32` | `cmd_name_cnt` | Character count of command name table |
| `0x34` | `int32` | `scene_name_index_offset` | Offset to scene name index table |
| `0x38` | `int32` | `scene_name_index_cnt` | Number of scene name index records |
| `0x3C` | `int32` | `scene_name_offset` | Offset to UTF-16LE scene name string table |
| `0x40` | `int32` | `scene_name_cnt` | Total UTF-16LE character count (`bytes = cnt * 2`) |
| `0x44` | `int32` | `scene_info_offset` | Offset to scene info table |
| `0x48` | `int32` | `scene_info_cnt` | Number of scene info records |
| `0x4C` | `int32` | `scene_data_offset` | Base offset of scene data section |
| `0x50` | `int32` | `scene_data_cnt` | Number of scene data blobs |
| `0x54` | `int32` | `extra_key_use` | `0` for unencrypted header; non-zero requires per-game EXE key |
| `0x58` | `int32` | `source_header_length` | Optional source header length |

### Scene Name Index Record (8 bytes)

| Offset | Type | Field | Description |
| :--- | :--- | :--- | :--- |
| `+0x00` | `int32` | `char_offset` | Start index in UTF-16LE characters relative to `scene_name_offset` |
| `+0x04` | `int32` | `char_length` | Length in UTF-16LE characters (`bytes = char_length * 2`) |

### Scene Info Record (8 bytes)

| Offset | Type | Field | Description |
| :--- | :--- | :--- | :--- |
| `+0x00` | `int32` | `offset` | Byte offset relative to `scene_data_offset` |
| `+0x04` | `int32` | `length` | Scene payload length in bytes |

---

## 3. Structural Validation & Probing

To avoid false positives against unrelated `.pck` containers (such as `PCK/CIRCUS`):

1. When a stream filename is available, its extension must be `.pck`.
2. In `probe()`, `header_size` must equal `0x5C` (in `list_entries()`, `0x5C <= header_size <= 0x1000`).
3. Scene counts must agree: `scene_name_index_cnt == scene_info_cnt == scene_data_cnt`, with `0 < count <= 0x40000`.
4. Table offsets and sizes must fit within the file length and satisfy non-overlapping ordering:
   `header_size <= scene_name_index_offset`, followed sequentially by `scene_name_offset`, `scene_info_offset`, and `scene_data_offset`.

---

## 4. Encryption Boundary

When `extra_key_use != 0`, GarEx raises `EncryptedArchiveError` explaining that a per-game SiglusEngine encryption key (from the game `.exe`) is required. No commercial game keys are embedded, and undecryptable data is never returned.

When `extra_key_use == 0`, each scene is listed as `<name>.ss` with `type="script"` and read directly from `[scene_data_offset + offset, scene_data_offset + offset + length)`.
