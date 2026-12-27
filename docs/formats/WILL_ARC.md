# Will Co. Engine Resource Archive (`ARC/Will`) Specification

## Overview

The `ARC/Will` archive format is the primary resource packaging format used by Will Co. visual novel game engines (including titles developed by Will, Sincere, etc., such as *Sincere*, *Pulltop* early titles, and related works). Archives typically use the `.arc` file extension and store game scripts (`.wsc`, `.scr`), background music and sound effects (`.ogg`), images (`.wip`, `.pna`), and system files.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Will/ArcWILL.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Will/ArcWILL.cs)

---

## File Structure

The archive consists of:
1. **Extension Index Table**: Lists file types grouped by extension.
2. **File Descriptor Directory**: Lists individual file records categorized by extension.
3. **Data Payloads**: Sequential or aligned raw / obfuscated file streams.

```
+-------------------------------------------------------------+
| Header: 4-byte Extension Count (uint32)                    |
+-------------------------------------------------------------+
| Extension Table Records (12 bytes * count)                  |
| - Extension (4 bytes ASCII/CP932, null-padded)              |
| - File Count (uint32 little-endian)                         |
| - Directory Offset (uint32 little-endian)                   |
+-------------------------------------------------------------+
| File Record Directories (grouped by extension)              |
| - File Name (9 or 13 bytes null-terminated CP932)          |
| - File Size (uint32 little-endian)                          |
| - File Offset (uint32 little-endian)                        |
+-------------------------------------------------------------+
| File Payloads                                               |
| - Raw data or 2-bit right-rotated script bytes              |
+-------------------------------------------------------------+
```

---

## Binary Layout & Header Details

### 1. Extension Header Table (Offset 0x00)

At offset 0, a 4-byte little-endian integer defines the number of distinct file extensions indexed:

| Offset | Type | Description |
|---|---|---|
| `0x00` | `uint32` | Number of extension entries ($1 \le count \le 255$) |

Following the count is an array of 12-byte `ExtRecord` structures:

| Offset | Type | Description |
|---|---|---|
| `+0x00` | `char[4]` | File extension (3-4 bytes, ASCII/CP932, null-padded, e.g. `wsc\0`, `ogg\0`) |
| `+0x04` | `uint32` | Number of files with this extension ($1 \le count \le 65535$) |
| `+0x08` | `uint32` | Absolute byte offset in the archive where this extension's file directory begins |

---

## Directory Entries & Filename Lengths

Each extension points to its own contiguous block of file descriptors. The length of the filename field varies depending on the engine release:
- **Standard length**: 9 bytes (8-character filename + 1 null terminator).
- **Extended length**: 13 bytes (12-character filename + 1 null terminator).

Each directory entry contains:

| Field | Size | Description |
|---|---|---|
| `Name` | 9 or 13 bytes | Base file name (without extension), null-padded CP932 string |
| `Size` | 4 bytes (`uint32`) | Unpacked file payload size in bytes |
| `Offset` | 4 bytes (`uint32`) | Absolute byte offset to payload in the archive |

*Note*: The full entry filename is reconstructed as `Path.ChangeExtension(Name.lower(), Extension.lower())`.

---

## Script Obfuscation & Encryption

Will Co. archives store audio, images, and binary resources as raw uncompressed streams. However, scenario script files (`.wsc` and `.scr`) are obfuscated with a bit-level byte rotation:

### Script Decoding (`OpenEntry`)

For files with `.wsc` or `.scr` extensions:
Each byte is rotated right by 2 bits ($\text{ROR}(b, 2)$):

$$\text{decoded}[i] = (b \gg 2) \mid ((b \ll 6) \ \& \ 0\text{xFF})$$

### Script Encoding (`Create`)

When writing archives, script files are rotated left by 2 bits ($\text{ROL}(b, 2)$):

$$\text{encoded}[i] = ((b \ll 2) \ \& \ 0\text{xFF}) \mid (b \gg 6)$$

Non-script files (`.ogg`, `.wip`, `.pna`, `.wav`, etc.) are written and extracted bit-for-bit verbatim without modification.

---

## Archive Creation (`CanWrite = True`)

To create an `ARC/Will` archive:
1. Scan input files and group by file extension (lowercased/uppercased up to 3-4 chars).
2. Compute directory layout:
   $$\text{dir\_offset} = 4 + (\text{num\_extensions} \times 12)$$
   $$\text{data\_offset} = \text{dir\_offset} + \sum (\text{name\_size} + 8) \times \text{ext.file\_count}$$
3. Write payload data at `data_offset`, applying $\text{ROL}(b, 2)$ for script files.
4. Seek back to offset 0 and write the header:
   - Extension count.
   - Extension records (`ext`, `count`, `dir_offset`).
   - File records for each extension (`name_buffer`, `size`, `offset`).

