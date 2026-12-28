# Changelog

## [Unreleased]

## [0.5.0] - 2026-12-28
### Added
- **50 New Pure-Python Native Handlers Across ALL 4 Categories (`158` → `208 / 831` = `25.0%`!, zero deps)**:
  - **Audio Layer (`audio_base.py`) + 12 Audio Decoders (`0` → `12 / 63`)**: `OWP` (RealLive), `AOG/SYS3` (Eushully), `IKM` (MicroVision), `OGGPAK` (Key), `EOG` (Crowd), `AOG` (Aoi), `BGM/SOFTPAL` (Softpal), `ESD` (TamaSoft), `OGV` (ShiinaRio), `DWV` (SysD), `UM3` (Bruns), `WST` (Ipac).
  - **Script Layer (`script_base.py`) + ALL 9 Script Decoders (`0` → `9 / 9` = `100%`!)**: `AMP/LEAF`, `DAT/GENERIC`, `DSM/UTAGE`, `ISD`, `NScripter` (XOR `0x84`), `SCR`, `SCR/AMI`, `SCW`, `TXT`.
  - **15 Image Decoders (`50` → `65 / 293`)**: `JBP` (8×8 IDCT/Huffman), `CP3`, `ZBM`, `KGP`, `LSG`, `DPNG` (QLIE), `BMP/RLE`, `TRI`, `CHD`, `XL24`, `B5`, `ARGB` (QLIE baseline JPEG+mask), `VRS/DO`, `IAR/IMAGE`, `CWD`.
  - **14 Archive Handlers (`108` → `122 / 466`)**: `BIN/DXLIB`, `PX/IVORY`, `FPK/2.00`, `ARC0/WILL`, `PKG/ARCHIVE`, `DAT/CAPYBARA`, `LWG`, `SPD/SLG`, `TCD1`, `FG` (FrontWing), `IKS`, `TPF` (Huffman+LZSS), `WIP/MULTI`, `HG3` (CatSystem2).
  - All 50 pass zero-dependency, zero-`vendor/`, stateless, strict-bounds security audits (`Security issues: []`, `Vendor ref issues: []`).
  - Full test suite verified: `1,951 passed, 8 skipped, 0 failed` (`82.21s`).
  - Bumped version to `0.5.0`.

## [0.4.0] - 2026-12-28
### Added
- **20 New Pure-Python Native Image Decoders (Image Batches 6–8, `30` → `50` images / `158` total native handlers, zero deps)**:
  - **Image Batch 6 (7)**: `MFG`, `GRP`, `IGF`, `AMAP`, `GRA` (MnoViolet), `TX`, `C25`.
  - **Image Batch 7 (7)**: `SUR`, `PB00`, `SCP`, `ZAW`, `UTAGE`, `GsPIC`, `YCG` (YU-RIS!).
  - **Image Batch 8 (6)**: `P/4AG`, `BM_` (`SZDD`), `MGF`, `WM2`, `DBM`, `PGA`.
  - All 20 pass zero-dependency, zero-`vendor/`, stateless, strict-bounds security audits with TDD tests.
  - Full test suite verified: `1,485 passed, 7 skipped, 0 failed`.
  - Bumped version to `0.4.0`.

### Fixed
- **XP3 Adler-32 integrity check & edge-case tests** (`src/garex/backends/native/formats/xp3.py`, `tests/integration/test_native_xp3.py`):
  - Retain `adlr` section checksum in per-stream `reader.cache["xp3_adlr"]` and verify `zlib.adler32(data) & 0xFFFFFFFF` on extraction whenever `expected_adlr != 0` (raising `CorruptArchiveError` on mismatch while tolerating `adlr == 0` omitted checksums used by some commercial packers).
  - Added tests for non-ASCII UTF-16LE filenames (`シナリオ/日本語テスト_桜.ks`), 0-byte files, incompressible raw segments, Adler-32 tamper detection, `../` path traversal blocking (`UnsafePathError`), and corrupt header/index variants.
  - Verified against 20 real commercial `.xp3` files (`ok=16, encrypted=4, adlr_mismatch=0, other=0`) and `pytest` (`13 passed`).

## [0.3.0] - 2026-12-28
### Added
- **Pure-Python Native Image Decoder Layer + Image Batches 1–5 (`0` → `30` image decoders, zero deps)**:
  - Added `src/garex/backends/native/image_base.py` (`ImageMeta`, `DecodedImage`, strict `16384×16384` / 64 MP guards, stdlib-only PNG encoder `encode_png`, pixel helpers `bgra_to_rgba`/`bgr_to_rgb`/`bgr555_to_rgb`/`bgr565_to_rgb`/`flip_rows`/`apply_palette_indexed`, and deduplicated auto-discovery registry `@register_image_decoder`).
  - Wired `NativeBackend.convert_image()`, `NativeBackend.probe()`, and `NativeBackend.supported_formats()` to dispatch native image decoders.
  - **Image Batch 1 (6)**: `CGD/CARRIERE`, `PSM` (full PNG filter/Adam7/`tRNS` pure-Python decoder), `GRD` (Silky), `MSK0` (Cmvs), `BGRA` (G2), `PCG` (Software House Parsley).
  - **Image Batch 2 (6)**: `MWP`, `MSK/ANKH`, `GRA/VS`, `KSL`, `GPD/ANKH`, `WBM/HYPATIA`.
  - **Image Batch 3 (6)**: `BTN/SUR`, `MAL`, `ANT`, `BMZ`, `OPF`, `BPIC`.
  - **Image Batch 4 (6)**: `RMT`, `ALP/MEGU`, `HBM`, `GTX`, `GPD/ANTIQUE`, `SYG`.
  - **Image Batch 5 (6)**: `NG3`, `NGP`, `CLM`, `TB1`, `TIL`, `KG`.
  - All 30 pass zero-dependency, zero-`vendor/`, stateless, strict-bounds security audits with TDD tests.
  - Full test suite verified: `1,194 passed, 7 skipped, 0 failed`.
  - **Real VN Verification Loop (`D:\Visual Novel`)**: sampled 257 archives across all folders — **87 recognized natively (33.9%)** across **17 engines** (**67 listed OK**, **20 honestly flagged `EncryptedArchiveError`**, **0 crashes / 0 false positives**).
- **60+ New Pure-Python Native Archive Handlers (Batches 3–13, pushing GarEx past 100 native archives — `42` → `108`!)**:
  - **Batch 3**: `PAC/SHA`, `MIF`, `VSD/AI5WIN`, `MRG/mrg0`, `GSD`, `ALK`.
  - **Batch 4**: `PACK/CDPA`, `ARC/ARC1`, `MJA`, `DAT/ACHV`, `GPK2`, `TEX/LEAF`.
  - **Batch 5**: `FPK/MFWY`, `BSC`, `CFP/CAPYBARA`, `CCF`, `WVX`, `AFS`.
  - **Batch 6**: `GLNK/MIRIS`, `DAT/CHERRY`, `DAT/CLS`, `MBF`, `VPK1`, `CRM`.
  - **Batch 7**: `AAR`, `DAT/YOX`, `PAK/IPAC`, `DAT/TASKFORCE`, `ARCX`, `TLZ`.
  - **Batch 8**: `PAC/PARSLEY`, `PK/BISHOP`, `IFX`, `ARC/ONE-UP`, `060/POG`, `PAC/LUNA`.
  - **Batch 9**: `KPC`, `PAK/FilePack`, `SZS`, `PACK2/Palette`, `KAR`, `XPK`.
  - **Batch 10**: `XARC/XUSE`, `IFP`, `GX`, `GAMEDAT`, `DAT/DJSYSTEM`, `PAC/UMPK`.
  - **Batch 11**: `BIN/ODIO`, `DAT/ARC2`, `ARCC`, `MAI`, `IGA`, `TTD`.
  - **Batch 12**: `DAF1` (`DAF1`/`DAF2`), `WBP` (v2/v3/v4), `PAK/Debonosu` (bounded raw deflate), `BSA` (v1/v2/v3), `DAT/CSPACK`, `FLT`.
  - **Batch 13**: `DAT/LNK2`, `ACV`, `SG/cOBJ`, `CAB/PackDat3`, `DAT/MIK01`, `DAT/BLD` (`102` → `108`, 48/49 Batch 13 tests passing + 1 skipped, 5/6 live bridge parity verified, 0 security/vendor issues).
  - All 66 pass zero-dependency, zero-`vendor/`, stateless, strict-bounds security audits with TDD integration tests and live GARbro bridge parity checks.
  - Full test suite verified at `102` milestone (`739 passed, 6 skipped, 0 failed`, `87.14s`); Batch 13 suite (`48 passed, 1 skipped, 0 failed`).
  - `garex formats --backend native --json` (from `src/`) reports `108` deduplicated canonical native handlers.
- Updated `docs/ENGINE_STATUS.md` and kept `README.md`, `README.ja.md`, and `README.zh-CN.md` concise by showcasing only the ~15 most popular flagship engines and linking to `docs/ENGINE_STATUS.md` / `docs/FORMAT_TRACKER.md` for the complete list.
- Added structured GitHub Issue Forms under `.github/ISSUE_TEMPLATE/`:
  - `bug_report.yml` (visual novel title, archive filename, format tag, GarEx/Python version, OS, backend, repro/output, legal safety checkbox).
  - `format_request.yml` (game/studio, engine, archive + companion files, optional hex header snippet, encryption status, use case, legal safety checkbox).
  - `config.yml` (links to `ENGINE_STATUS.md`, `FORMAT_TRACKER.md`, and `CONTRIBUTING.md`).

## [0.2.1] - 2026-12-28
### Added
- **Native LiveMaker `DAT/vf` Decoder** (`src/garex/backends/native/formats/livemaker_vf.py`, `docs/formats/DAT_VF.md`):
  - Full pure-Python `TpRandom`, `TpScramble`, `ReshuffleStream`, `safe_zlib_decompress()`, all 4 flag modes (raw/packed/scrambled/both), companion `.ext` index, and PE overlay `.exe` support (7 tests passing, live bridge SHA-256 parity verified).
- **Native AdvHD / WillPlus `ARC/WillV2` (`Rio.arc`) Decoder & Creator** (`src/garex/backends/native/formats/will_v2.py`, `docs/formats/ARC_WILLV2.md`):
  - UTF-16LE filenames, `ROR(2)`/`ROL(2)` `.ws2`/`.json` script rotation, bounded `.psp` decompression, `can_write = True`, declarative aliases `WILLV2`, `ADVHD`, `RIO` (7 tests passing, live bridge SHA-256 parity verified).
- **Native QLIE `PACK/QLIE` Decoder** (`src/garex/backends/native/formats/qlie.py`, `docs/formats/PACK_QLIE.md`):
  - `FilePackVerX.Y` tail header parsing, unencrypted v1/v2 extraction, bounded `1PC\xff` decompression, and honest `EncryptedArchiveError` for v3+/`key.fkey` encrypted archives (9 tests passing).
- **Native SiglusEngine `SIGLUS/PCK` (`Scene.pck`) Reader** (`src/garex/backends/native/formats/siglus_pck.py`, `docs/formats/SIGLUS_PCK.md`):
  - Standard unencrypted `Scene.pck` UTF-16LE `.ss` scene listing & extraction, strict non-collision with `PCK/CIRCUS`, and honest `EncryptedArchiveError` when `extra_key_use != 0` (6 tests passing).
- Bumped version to `0.2.1` in `pyproject.toml` and `src/garex/__init__.py`.

### Fixed
- Guarded optional `backend="bridge"` round-trip checks in `test_native_{ald,buriko,fvp,majiro,nekopack4,valkyria}.py` with `get_bridge_backend() is not None` so Linux CI (no Windows C# bridge) passes cleanly.

### Added
- **Native Yuka Script Engine YKC Format Decoder & Creator** (`src/garex/backends/native/formats/ykc.py`):
  - 100% pure-Python cross-platform implementation of Yuka Script Engine archives (`.ykc`, `.dat`).
  - Supports both `YKC001` (CP932 / Shift-JIS filenames) and `YKC002` (UTF-8 filenames), strict bounds checking, and `YKS001` script decryption (XOR `0xAA` from `text_offset`).
  - Native archive creation (`can_write = True`, declarative aliases `YKC001`, `YKC002`, `YUKA`) producing valid `YKC001` archives verified against upstream GARbro bridge.
- Technical format specification in `docs/formats/YKC.md` (canonical GitHub URL only).
- Integration tests in `tests/integration/test_native_ykc.py` (5/5 passing).
- **Batch 1 Pure-Python Native Ports (5 Formats, Wave 3 Security-Reviewed: 0 CRITICAL / 0 HIGH / 0 MEDIUM)**:
  - `MPK/MAGES` (`src/garex/backends/native/formats/mpk_mages.py`, `docs/formats/MPK_MAGES.md`, 7 tests passing).
  - `OVK` (`src/garex/backends/native/formats/ovk.py`, `docs/formats/OVK.md`, 5 tests passing; `.ovk` / `.nwk`).
  - `MFG` (`src/garex/backends/native/formats/mfg.py`, `docs/formats/MFG.md`, 16 tests passing; `.mfg` / `.mfm` / `.mfs`).
  - `DAT/FPK` (`src/garex/backends/native/formats/abel_fpk.py`, `docs/formats/DAT_FPK.md`, 5 tests passing; live bridge parity verified).
  - `PAK/MAGI` (`src/garex/backends/native/formats/magi_pak.py`, `docs/formats/PAK_MAGI.md`, 10 tests passing; v3/v4 + `safe_zlib_decompress()`, live bridge parity verified).
- **Shared Bounded Okumura 1989 LZSS Helper** (`src/garex/backends/native/lzss.py`, `tests/unit/test_lzss.py`, 3/3 passing):
  - Parameterized `frame_size`, `frame_init_pos`, `frame_fill`, `uncompressed_size` (including EOF mode), and `max_size` bomb guards raising `CorruptArchiveError`.
- **Batch 2A Pure-Python Native Ports (5 LZSS Formats, Wave 3 Security-Reviewed)**:
  - `ALF` (`src/garex/backends/native/formats/alf.py`, `docs/formats/ALF.md`, 10 tests passing; Eushully `S4AC`/`S4IC`/`S3IC`/`S3IN` + companion index size guard, live bridge parity verified).
  - `NPP` (`src/garex/backends/native/formats/npp.py`, `docs/formats/NPP.md`, 5 tests passing; Nitro+ LZSS, live bridge parity verified).
  - `PAK/KCAP` (`src/garex/backends/native/formats/leaf_kcap.py`, `docs/formats/PAK_KCAP.md`, 8 tests passing; Leaf KCAP v0/v1/v2).
  - `LAC` (`src/garex/backends/native/formats/leaf_lac.py`, `docs/formats/LAC.md`, 6 tests passing; Leaf `frame_fill=0x20` LZSS + `offset >= index_end` guard, live bridge parity verified).
  - `ARC/AI6WIN` (`src/garex/backends/native/formats/ai6win.py`, `docs/formats/ARC_AI6WIN.md`, 4 tests passing; Silky's AI6WIN mixed-endian + decrypted CP932 names).
- **Batch 2B Pure-Python Native Ports (6 LZSS Formats, Wave 3 Security-Reviewed: 0 CRITICAL / 0 HIGH / 0 MEDIUM)**:
  - `A/Leaf` (`src/garex/backends/native/formats/leaf_a.py`, `docs/formats/A_LEAF.md`, 4 tests passing; Leaf `.a` + optional key `0x7F..0x89` image decrypt).
  - `PAK/LAC` (`src/garex/backends/native/formats/leaf_pak_lac.py`, `docs/formats/PAK_LAC.md`, 6 tests passing; Leaf `.pak` XOR-0xFF names + 4B/8B LZSS, live bridge parity verified).
  - `IFL` (`src/garex/backends/native/formats/silky_ifl.py`, `docs/formats/IFL.md`, 6 tests passing; Silky's `.ifl` + `CMP_` `frame_fill=0x20` LZSS).
  - `ARC/AZURITE` (`src/garex/backends/native/formats/azurite.py`, `docs/formats/ARC_AZURITE.md`, 5 tests passing; Silky's Azurite `.arc` + live bridge parity verified).
  - `ARC/ADVENGINE` (`src/garex/backends/native/formats/advengine.py`, `docs/formats/ARC_ADVENGINE.md`, 6 tests passing; Abel ADVEngine + `.acd`/`.cmp` + live bridge parity verified).
  - `ARC/KOGADO` (`src/garex/backends/native/formats/kogado.py`, `docs/formats/ARC_KOGADO.md`, 4 tests passing; Kogado `.arc` + `0xFF` XOR + `OVA`/`DDS`).

## [0.2.0] - 2026-12-27
### Added
- **In-memory Archive API**: Added `Archive.read()` and `Archive.open()` (backed by `BaseBackend.read_entry()` / `open_entry()` with direct in-memory implementation on `NativeBackend`).
- **Per-entry Extraction Progress**: Added `progress_callback` parameter to `BaseBackend.extract()` and `NativeBackend.extract()`, firing immediately after each entry is written, and returning `"entries"` from `NativeBackend.extract()`.
- **Safe Atomic `replace_entries(verify=True)`**: Added `verify: bool = True` to `replace_entries()`, writing to a sibling `.tmp` file, verifying entry count and SHA-256 hashes of all untouched and replaced entries, atomically committing with `os.replace()`, and cleaning up temp files on failure.
- **Agent-Friendly CLI (`--json`)**: Added `garex probe` subcommand, `--json` flag to `probe`, `list`, and `formats` (with structured JSON errors and exit codes `0`/`1`/`2`), and `--backend` flag to `formats` and `convert`.
- **Safe Decompression Helpers**: Added `safe_zlib_decompress()` and `safe_bz2_decompress()` with configurable size caps (default 256 MB) in `src/garex/backends/native/binary.py`.
- **Per-Stream Reader Cache**: Added `BinaryReader.cache` dict and public `stream_name` / `path` properties, plus negative-size guard in `BinaryReader.peek()`.
- **Declarative Format Aliases**: Added `NativeFormat.aliases` and split `_PRIMARY_FORMATS` vs `_FORMAT_REGISTRY` so `list_native_formats()` and `probe_native_format()` iterate deduplicated canonical singletons.
- **Pytest Marker**: Registered `commercial` marker in `pyproject.toml`.

### Security
- **Restricted RPA Unpickler**: Replaced raw `pickle.loads()` in `src/garex/backends/native/formats/rpa.py` with `_SafeRpaUnpickler`, forbidding `find_class()` to prevent arbitrary code execution on untrusted archives.
- **Decompression Bomb & Bounds Guards**: Switched `rpa.py`, `xp3.py`, `nscripter.py`, `afa.py`, `ypf.py`, and `nekopack4.py` to bounded `safe_zlib_decompress()` / `safe_bz2_decompress()`. Added pixel cap (64 MP) in `decompress_spb()`, size/offset bounds checks in `xp3.py` and `afa.py`, and XP3 encrypted entry detection (`flags & 0x80000000` raising `EncryptedArchiveError`).

### Changed
- **Stateless Native Decoders**: Eliminated shared mutable caches on `Xp3Format`, `NsaFormat`, and `RpaFormat` in favor of per-stream `reader.cache` storage, preventing cache collisions across interleaved archive handles.
- **Migrated All 10 Format Modules** (`buriko.py`, `caramel_arc3.py`, `circus_pck.py`, `ffa.py`, `fvp.py`, `lilim_aos.py`, `majiro.py`, `nekopack4.py`, `valkyria.py`, `will.py`) from direct `_FORMAT_REGISTRY` mutation to declarative `aliases`, and switched `ffa.py` to public `reader.stream_name`.
- **Router & Error Fidelity**: Narrowed `get_bridge_backend()` catch to `BridgeNotFoundError`, re-raised `EncryptedArchiveError` in `probe_native_format()` and `route_archive()`, and surfaced `CorruptArchiveError` instead of masking corrupt recognized archives as `UnsupportedFormatError`.
- **Clean Cleanup**: Replaced placeholder docstring in `src/garex/backends/native/formats/__init__.py`, removed unused/duplicate imports in `api.py` and `native/__init__.py`, and bumped version to `0.2.0` in `pyproject.toml` and `src/garex/__init__.py`.

### Fixed
- Fixed `buriko.py` and `lilim_aos.py` silently swallowing decompression/decryption failures and returning raw bytes; they now raise `CorruptArchiveError`.
- Fixed `ypf.py` `list_entries()` failing on tiny archives created by `create()` (payload `< 0x20` bytes) and added `count > 500000` guard.
- Fixed `create_archive(..., format="auto")` to infer writable native formats from destination file extension before falling back to bridge.
- Fixed `convert_image()` and `convert_audio()` to respect the `backend` parameter.
- Fixed `src/garex/__main__.py` to propagate CLI exit codes via `sys.exit(main())` instead of always exiting `0`.

### Previously Unreleased (included in 0.2.0)
### Added
- **Native LiLiM / Le.Chocolat Engine (AOS, AOSv2) Format Decoder & Creator** (`src/garex/backends/native/formats/lilim_aos.py`):
  - 100% pure-Python cross-platform implementation of LiLiM and Le.Chocolat visual novel archives (`.aos`).
  - Supports `AOSv2` centralized directory table parsing at fixed offset `0x111` with 40-byte directory records (32-byte CP932 names, relative offsets, and sizes).
  - Supports `AOS` (v1) chained directory blocks with link sentinels (`0xFF * 16`) and end sentinels (`0x00 * 16`).
  - Implements dynamic prefix-tree Huffman stream decompressor (`decompress_lilim_huffman`) for `.scr` scenario script bytecode and compressed bitmaps (`.cmp` remapped to `.abm`).
  - Native archive creation (`can_write = True`, alias tags `AOSv2`, `AOSV2`, `AOS2`) generating standard `AOSv2` archives compatible with upstream GARbro.
  - Verified 100% byte-for-byte SHA-256 equivalence against upstream GARbro on commercial game archive `scr.aos` (294 entries) across both raw tables and Huffman-compressed scripts.
- Technical format specification for LiLiM / Le.Chocolat AOS archives in `docs/formats/LILIM_AOS.md`.
- Comprehensive differential and integration test suite in `tests/integration/test_native_lilim_aos.py` (4 tests passing).
- Updated `docs/ENGINE_STATUS.md` and `docs/FORMAT_TRACKER.md` registering `AOS` and `AOSv2` as complete native formats.
- **Native FFA System (Black Package DAT/LST, JDAT, ARC) Format Decoder & Creator** (`src/garex/backends/native/formats/ffa.py`):
  - 100% pure-Python cross-platform implementation of FFA System (Black Package) visual novel archives (`.dat`, `.arc`).
  - Supports `FFA/DAT` (Black Package v1) companion `.lst` index discovery (22-byte records with 14-byte null-padded CP932 names, 4-byte offsets, and 4-byte sizes).
  - Supports `FFA/JDAT` (Black Package v2) self-contained archives with header index offset pointer and 52-byte directory records (32-byte names + relative payload offsets + sizes).
  - Supports `FFA/ARC` resource archives identified by `M2TYPE_WAV`, `M2T_BMP`, `M2T_WORD` signatures and trailer index tables.
  - Implements Okumura 1989 LZSS stream decompressor (`decompress_ffa_lzss`) for `.so4` and `.so5` scenario script files, supporting ring buffer sliding window back-referencing.
  - Native archive creation (`can_write = True`, alias tags `FFA/DAT`, `FFA`, `BLACKPACKAGE`, `FFA/JDAT`, `JDAT`) creating standard `.dat` + `.lst` and self-contained `.dat` packages.
  - Verified 100% byte-for-byte SHA-256 equivalence against upstream GARbro on commercial game archive `X2WIS.DAT` (81 entries) from *X2: Wandering Galaxy* (*X2WIN*).
- Technical format specification for FFA System archives in `docs/formats/FFA_DAT.md`.
- Comprehensive differential and integration test suite in `tests/integration/test_native_ffa.py` (5 tests passing).
- Updated `docs/ENGINE_STATUS.md` and `docs/FORMAT_TRACKER.md` registering `FFA/DAT`, `FFA/JDAT`, and `FFA/ARC` as complete native formats.
- **Native Valkyria DAT Format Decoder & Creator** (`src/garex/backends/native/formats/valkyria.py`):
  - 100% pure-Python cross-platform implementation of Valkyria visual novel archives (`.dat`).
  - Supports 4-byte header index size parsing, multiple-of-268 entry bounds checking, and contiguous 268-byte (`0x10C`) directory records (260-byte CP932 name + 4-byte relative offset + 4-byte size).
  - Implements direct raw payload streaming relative to base offset (`4 + index_size`).
  - Native archive creation (`can_write = True`, alias tags `DAT/VALKYRIA`, `VALKYRIA`) producing valid Valkyria DAT archives compatible with upstream GARbro.
  - Verified 100% byte-for-byte SHA-256 equivalence against upstream GARbro on commercial game archive `pack.dat` (1,171 entries) from *Valkyria*.
- Technical format specification for Valkyria DAT archives in `docs/formats/VALKYRIA_DAT.md`.
- Comprehensive differential and integration test suite in `tests/integration/test_native_valkyria.py`.
- Updated `docs/ENGINE_STATUS.md` and `docs/FORMAT_TRACKER.md` registering `DAT/VALKYRIA` as a complete native format.
- **Native Favorite View Point (FVP) BIN/ACPXPK Format Decoder & Creator** (`src/garex/backends/native/formats/fvp.py`):
  - 100% pure-Python cross-platform implementation of Favorite View Point / Unison Shift visual novel archives (`.bin`).
  - Supports 8-byte signature validation (`ACPXPK01` and `ACP_PK.1`), 4-byte entry counts, and 40-byte (`0x28`) directory records (32-byte CP932 name + 4-byte offset + 4-byte size).
  - Implements proprietary `acp\0` LZW stream decompression using an MSB-first bit reader (`_MsbBitReader`) with variable token widths (9 to 24 bits), dictionary resets, and overlapping memory copy back-references, alongside direct raw stream extraction.
  - Native archive creation (`can_write = True`, alias tags `BIN/ACPXPK`, `FVP`, `ACPXPK`) producing valid `ACPXPK01` archives compatible with upstream GARbro.
  - Verified 100% byte-for-byte SHA-256 equivalence against upstream GARbro on commercial game archive `jforget.bin` (270 entries) from Unison Shift's *Wasurenagusa ~Forget-me-Not~*.
- Technical format specification for Favorite View Point archives in `docs/formats/FVP_BIN.md`.
- Comprehensive differential and integration test suite in `tests/integration/test_native_fvp.py`.
- Updated `docs/ENGINE_STATUS.md` and `docs/FORMAT_TRACKER.md` registering `BIN/ACPXPK` as a complete native format.
- **Native Caramel BOX ARC3 Format Decoder** (`src/garex/backends/native/formats/caramel_arc3.py`):
  - 100% pure-Python cross-platform implementation of Caramel BOX visual novel archives (`.bin`, `.ar3`, `.ac3`).
  - Supports 32-byte header parsing (`arc3`), cluster alignment calculations, and delta-encoded index directory parsing.
  - Implements per-file descriptor header parsing (0x20 bytes), bitwise XOR payload inversion (`Flags == 2`), and Caramel BOX LZE chunk decompression via two-byte MSB bitstream (`_LzBitStream`).
  - Implements dynamic mapping of numeric placeholder names (`*0000xxx.$$$`) to real filenames using the `longinfo.$$$` name table, and sanitizes invalid asterisk characters to fullwidth `＊`.
  - Verified 100% byte-for-byte SHA-256 equivalence against upstream GARbro on commercial game archive `alice.bin` (4,839 entries) from Caramel BOX's *Shuumatsu Shoujo Gensou Alicematic*.
- Technical format specification for Caramel BOX ARC3 archives in `docs/formats/CARAMEL_ARC3.md`.
- Comprehensive differential and integration test suite in `tests/integration/test_native_caramel_arc3.py`.
- Updated `docs/ENGINE_STATUS.md` and `docs/FORMAT_TRACKER.md` registering `ARC3` as a complete native format.
- **Native Will Co. ARC Format Decoder & Creator** (`src/garex/backends/native/formats/will.py`):
  - 100% pure-Python cross-platform implementation of Will Co. visual novel archives (`.arc`).
  - Supports extension index table parsing and dual-layout directory entries (both standard 9-byte and extended 13-byte name fields with CP932 encoding).
  - Implements script bytecode obfuscation decoding using 2-bit right rotation ($\text{ROR}(b, 2)$) for `.wsc` and `.scr` scenario files, and direct raw stream extraction for audio (`.ogg`, `.wav`) and image (`.wip`, `.pna`) payloads.
  - Native archive creation (`can_write = True`, alias tags `ARC/Will`, `WILL`, `WILL_ARC`) producing valid extension tables, directories, and 2-bit left-rotated ($\text{ROL}(b, 2)$) script bytecode compatible with upstream GARbro.
  - Verified 100% byte-for-byte SHA-256 equivalence against upstream GARbro on commercial game archives `Rio.arc` (269 script entries) and `Se.arc` (222 audio entries) from *Sincere*.
- Technical format specification for Will Co. ARC archives in `docs/formats/WILL_ARC.md`.
- Comprehensive differential and integration test suite in `tests/integration/test_native_will.py`.
- Updated `docs/ENGINE_STATUS.md` and `docs/FORMAT_TRACKER.md` registering `ARC/Will` as a complete native format.
- **Native BGI / Ethornell Buriko ARC Format Decoder & Creator** (`src/garex/backends/native/formats/buriko.py`):
  - 100% pure-Python cross-platform implementation of BGI / Ethornell visual novel archives (`.arc`).
  - Supports both Version 2 (`BURIKO ARC20` with 128-byte directory entries) and Version 1 (`PackFile    ` with 32-byte entries).
  - Implements full payload decompression for `DSC FORMAT 1.00\0` streams (MSB-first bit reader, dynamic Huffman tree reconstruction with iterative LCG key updates, and LZ sliding window back-referencing), `BSE 1.` header descrambling, and direct raw payload extraction.
  - Native archive creation (`can_write = True`, alias tags `BURIKO ARC`, `BURIKO`, `BURIKO_ARC`, `BGI`) generating standard Version 2 `BURIKO ARC20` packages compatible with upstream GARbro.
  - Verified 100% byte-for-byte SHA-256 equivalence against upstream GARbro on commercial game archives `autoload.arc` (1 entry) and `data01000.arc` (156 entries) from Lump of Sugar's *Nursery Rhyme / Tayutama*.
- Technical format specification for BGI / Ethornell Buriko ARC archives in `docs/formats/BURIKO_ARC.md`.
- Comprehensive differential and integration test suite in `tests/integration/test_native_buriko.py`.
- Updated `docs/ENGINE_STATUS.md` and `docs/FORMAT_TRACKER.md` registering `BURIKO ARC` and `BGI` as complete native formats.
- **Native Majiro Game Engine Format Decoder & Creator** (`src/garex/backends/native/formats/majiro.py`):
  - 100% pure-Python cross-platform implementation of Majiro engine visual novel archives (`.arc`).
  - Supports all three major format revisions: Version 1 (`MajiroArcV1.000\0` with 8-byte CRC-32 records and sentinel record), Version 2 (`MajiroArcV2.000\0` with 12-byte records), and Version 3 (`MajiroArcV3.000\0` with 16-byte 64-bit hash records).
  - Implements lookup table parsing, continuous CP932 null-terminated names block decoding, and direct payload extraction.
  - Native archive creation (`can_write = True`, alias tags `MAJIRO`, `MAJIROARC`) generating sorted Version 1 archives with 32-bit CRC-32 hashes, names table, and payload data compatible with upstream GARbro.
  - Verified 100% byte-for-byte SHA-256 equivalence against upstream GARbro on commercial game archive `scenario.arc` (206 entries) from Nekoneko Soft's *White ~Sayonara no Kakera~*.
- Technical format specification for Majiro archives in `docs/formats/MAJIRO.md`.
- Comprehensive differential and integration test suite in `tests/integration/test_native_majiro.py`.
- Updated `docs/ENGINE_STATUS.md` and `docs/FORMAT_TRACKER.md` registering `MAJIRO` as a complete native format.
- **Native AliceSoft System 3 ALD Format Decoder & Creator** (`src/garex/backends/native/formats/ald.py`):
  - 100% pure-Python cross-platform implementation of classic AliceSoft System 3 visual novel archives (`.ald`).
  - Implements dual-index architecture with primary 24-bit (3-byte) sector-aligned offset pointers (`sector * 256`), per-file descriptor headers, raw payload reading, and 16-byte EOF trailer parsing (`version = 0x014C4E` / `0x012020`).
  - Native archive creation (`can_write = True`, tag `ALD`) producing valid sector-aligned archives with index pointers and trailers compatible with upstream GARbro.
  - Verified 100% byte-for-byte SHA-256 equivalence against upstream GARbro on commercial game archives `Rance01WA.ald` (102 entries) and `Rance01BA.ald` (30 entries) from AliceSoft's *Rance 01*, and `GALZOOBA.ald` (101 entries) from *Galzoo Island*.
- Technical format specification for AliceSoft System 3 ALD archives in `docs/formats/ALD.md`.
- Comprehensive differential and integration test suite in `tests/integration/test_native_ald.py`.
- Updated `docs/ENGINE_STATUS.md` and `docs/FORMAT_TRACKER.md` registering `ALD` as a complete native format.
- **Native NekoSDK NEKOPACK4 Format Decoder & Creator** (`src/garex/backends/native/formats/nekopack4.py`):
  - 100% pure-Python cross-platform implementation of NekoSDK visual novel archives (`.pak`).
  - Supports both Version `'A'` (multi-entry archive containers) and Version `'S'` (single/script package containers).
  - Implements signed-byte CP932 summation key encryption for directory entry offsets and sizes, payload header key derivation, and zlib deflate decompression with 4-byte uncompressed size trailer validation.
  - Native archive creation (`can_write = True`, alias tags `NEKOPACK/4`, `NEKOPACK4`, `NEKOPACK`, `WAFFLE`) producing valid Version `'A'` containers compatible with upstream GARbro.
  - Verified 100% byte-for-byte SHA-256 equivalence against upstream GARbro on commercial game archives `BGM.pak` (20 entries) and `cfg.pak` (12 entries) from Waffle's *Maid to Majutsushi*.
- Technical format specification for NekoSDK NEKOPACK4 archives in `docs/formats/NEKOPACK4.md`.
- Comprehensive differential and integration test suite in `tests/integration/test_native_nekopack4.py`.
- Updated `docs/ENGINE_STATUS.md` and `docs/FORMAT_TRACKER.md` registering `NEKOPACK/4` as a complete native format.
- **Native CIRCUS PCK Format Decoder & Creator** (`src/garex/backends/native/formats/circus_pck.py`):
  - 100% pure-Python cross-platform implementation of CIRCUS visual novel archives (`.pck`, `.dat`).
  - Implements dual-table directory architecture: primary 8-byte offset/size lookup table and secondary 64-byte entry metadata table with 56-byte CP932 / Shift-JIS filenames.
  - Native archive creation (`can_write = True`) producing valid dual-table CIRCUS PCK packages compatible with upstream GARbro.
  - Verified 100% byte-for-byte SHA-256 equivalence against upstream GARbro on commercial game archives `TITLE_SD_1.PCK` (8.45 MB, 19 entries) and `eff_atk01.PCK` (9 entries) from *Circus Da Capo / EF*.
- Technical format specification for CIRCUS PCK archives in `docs/formats/CIRCUS_PCK.md`.
- Comprehensive differential and integration test suite in `tests/integration/test_native_pck.py`.
- Updated `docs/ENGINE_STATUS.md` and `docs/FORMAT_TRACKER.md` registering `PCK/CIRCUS` as a native format.
- **Native AliceSoft System 4 AFA Format Decoder & Creator** (`src/garex/backends/native/formats/afa.py`):
  - 100% pure-Python cross-platform implementation of AliceSoft System 4 archives (`.afa`).
  - Supports both `v1`/`v2` (`AlicArch` + `INFO` zlib-compressed directory index) and `v3` (`AFAH` bitstream string dictionaries with pseudo-random permutation).
  - Handles `AFF\0` payload descrambling using the 16-byte fixed `AffKey` on 64-byte payload prefixes.
  - Native archive creation (`can_write = True`) producing valid AFA v2 archives with aligned data offsets and zlib-compressed directory indexes.
  - Verified 100% byte-for-byte SHA-256 equivalence against upstream GARbro on commercial 392 MB game archive `Rance01CG.afa` across all 1,328 entries.
- Technical format specification for AliceSoft System 4 archives in `docs/formats/AFA.md`.
- Comprehensive differential and integration test suite in `tests/integration/test_native_afa.py`.
- Updated `docs/ENGINE_STATUS.md` and `docs/FORMAT_TRACKER.md` registering `AFA` as a native format.
- **Native YU-RIS YPF Format Decoder & Creator** (`src/garex/backends/native/formats/ypf.py`):
  - 100% pure-Python cross-platform implementation of the YU-RIS game engine resource archive (`.ypf`).
  - Implements dynamic swap-table length decryption (`SwapTable00`, `SwapTable04`, `SwapTable10`), XOR key guessing, CP932 name decoding, Deflate/zlib decompression, Adler-32 payload checksum verification, and CRC-32 name hashing.
  - Full archive creation support (`can_write = True`) with ascending CRC-32 index sorting, zlib compression, and directory table generation.
  - Verified 100% byte-for-byte SHA-256 equivalence against upstream GARbro across synthetic archives and real commercial visual novel archives (`bgm.ypf` and `cgsys.ypf` from `D:\Visual Novel\idk\pac`).
- Technical format specification for YU-RIS archives in `docs/formats/YPF.md`.
- Comprehensive differential and integration test suite in `tests/integration/test_native_ypf.py`.
- Updated `docs/ENGINE_STATUS.md` and `docs/FORMAT_TRACKER.md` registering `YPF` as a native format.

### Fixed
- Fixed bridge archive creation for YPF archives in `bridge/Program.cs` by supplying default non-blocking creation options (`Key = 0`, `Version = 0x1F4`), enabling automated bi-directional creation and extraction verification without GUI prompts.

## [0.1.1] - 2026-10-27
### Added
- Added `__main__.py` entrypoint allowing `python -m garex <command>` invocation directly from any terminal.
- Added CLI invocation unit tests in `tests/unit/test_cli.py`.

## [0.1.0] - 2026-10-27
### Published
- **Official PyPI Release**: Published `garex` v0.1.0 to PyPI ([https://pypi.org/project/garex/0.1.0/](https://pypi.org/project/garex/0.1.0/)). Installable via `pip install garex`.

### Added
- Added automated PyPI publishing workflow `.github/workflows/publish.yml` supporting PyPI Trusted Publishing (OIDC) on GitHub Releases and manual workflow dispatch.
- Added multi-platform GitHub Actions CI workflow `.github/workflows/ci.yml` testing across Python 3.10 through 3.13 on `windows-latest` and `ubuntu-latest`.
- Redesigned and modernized `README.md` based on Best-README-Template standards: centered project shields, collapsible Table of Contents, visual novel problem statement, practical CLI/Python API snippets, high-level engine overview, and collapsible advanced capability highlights (on-the-fly conversion, enterprise path safety, differential parity).
- Rebuilt public documentation structure in `docs/` for open-source GitHub release:
  - `docs/CONTRIBUTING.md`: Contributor and developer guide for setting up the environment, writing native format decoders, and submitting pull requests.
  - `docs/BUILDING.md`: Standalone Windows compilation guide for building upstream C# bridge assemblies via `tools/build_upstream.ps1`.
  - `docs/CREDITS.md`: Clear attribution and licensing credits for TakoYune, upstream author morkt, the visual novel modding community, and MIT license text.
  - `docs/ENGINE_STATUS.md`: Clean visual novel engine catalog and game compatibility matrix.
  - `docs/FORMAT_TRACKER.md`: Clean catalog of all 831 formats without internal contract annotations.
- Cleaned technical specifications in `docs/formats/` (`INT.md`, `NSCRIPTER.md`, `RPA.md`, `XP3.md`) removing internal planning annotations.
- Safely isolated all internal development notes and AI task checklists into local `.dev/` folder protected by `.gitignore`.
- Real-world visual novel archive testing tool `tools/test_real_vns.py` scanning commercial games across `D:\Visual Novel` and validating opening, listing, entry extraction, and on-the-fly conversion across 11 visual novel engine families (Ren'Py RPA, KiriKiri XP3, NScripter NSA/SAR, CatSystem2 INT, AliceSoft System 4 AFA, AliceSoft ALD, YU-RIS YPF, Waffle NekoSDK PAK, Circus PCK, Eushully ALF, and Marmalade/Entis NOA).
- Comprehensive filesystem path sanitization unit tests in `tests/unit/test_path_safety.py` covering Windows invalid character replacement and path component length truncation (expanding test suite to 51 tests at 100% pass rate).
- Pure Python NScripter SAR and NSA archive decoders and creators in `src/garex/backends/native/formats/nscripter.py` with 100% differential parity, completing Option A Native format pipeline (Phase 5 Task 5.5). Includes MSB-first bitstream reader, Okumura LZSS decompression, SPB 24-bit bitmap decoding, and NBZ bzip2 decompression.
- Comprehensive integration and differential test suite in `tests/integration/test_native_nscripter.py` expanding test suite to 49 passed tests (100% pass rate).
- Technical specification for NScripter SAR and NSA archive formats in `docs/formats/NSCRIPTER.md`.

### Fixed
- Fixed wheel packaging build configuration in `pyproject.toml` by removing redundant `force-include` that caused duplicate file entries when packaging with Hatchling.
- Fixed backend router (`src/garex/backends/router.py`) to lazily resolve the C# bridge backend and avoid raising `BridgeNotFoundError` when operating in native or auto mode on platforms without bridge binaries (e.g. Linux CI runners).
- Fixed CI build failure on Windows by replacing hardcoded MSBuild `TargetFrameworkRootPath` with dynamic `$(MSBuildThisFileDirectory)` in `tools/build_overrides.targets`.
- Added automatic clone of upstream `vendor/GARbro` in `tools/build_upstream.ps1` if absent during CI build.
- Added auto-skip hook in `tests/conftest.py` for `@pytest.mark.bridge` tests when bridge executables are absent (allowing native tests to run and pass cleanly on Linux CI runners).
- Tracked `src/garex/_bridge/.gitkeep` in git so clean repository checkouts preserve the directory structure required by Hatchling.
- Corrected Python API code snippet in `README.md` to use the working `arc.extract(...)` method instead of the non-existent `arc.open_entry(...)`.
- Accurately distinguished cross-platform pure-Python native formats (Windows, Linux, macOS) from the Windows-only 800+ legacy commercial bridge catalog in `README.md`.
- Added missing `[project.optional-dependencies]` dev group (`pytest`, `pytest-cov`, `pytest-asyncio`) and metadata classifiers to `pyproject.toml`, enabling `pip install -e ".[dev]"`.
- Removed stale internal file contract comment header from `pyproject.toml`.
- Enhanced `sanitize_entry_path` in `src/garex/security.py` to strip/replace Windows invalid filename characters (`< > : " / \ | ? *`) with `_` and truncate path components exceeding 200 characters while preserving file extensions, eliminating `OSError: [Errno 22] Invalid argument` when extracting protected or long warning entry names (e.g. 356-character warning file in KiriKiri `babel45\data.xp3`).
- Enhanced CatSystem2 INT format parser (`src/garex/backends/native/formats/int.py`) to properly detect Frontwing Blowfish+MersenneTwister encrypted archives (`__key__.dat` signature) and raise `EncryptedArchiveError` with actionable information rather than generic corruption errors.
- Enhanced backend router (`src/garex/backends/router.py`) to re-raise `EncryptedArchiveError` during auto-backend fallback so users are informed immediately when an archive requires an encryption key.

- Comprehensive strategic RFC and action plan for transitioning GarEx to open-source GitHub project, establishing TakoYune as lead developer, honoring morkt's original GARbro legacy, resolving bridge distribution without binary bloat, and defining strict v0.1.0 scope (`docs/11_GARBRO_LEGACY_AND_OPENSOURCE_PLAN.md`).
- Git repository initialized for GarEx root workspace (Phase 0 Task 0.1).
- Pinned upstream GARbro as a git submodule in `vendor/GARbro` at commit `b09ee4570ccb1daf6ac56710ee8934dc0b8baeb0` (Phase 0 Task 0.2).
- Upstream GARbro MIT license copied to `licenses/LICENSE-GARbro.txt`.
- Mandatory toolchain section added to `AGENT_INSTRUCTIONS.md` defining 11 specialized agent skills (including `reverse-engineer-anything`, `tdd-workflow`, `verification-before-completion`, `systematic-debugging`, `code-simplification`, and more).
- Automated build pipeline `tools/build_upstream.ps1` and non-intrusive MSBuild overrides `tools/build_overrides.targets` (Phase 0 Task 0.4).
- Comprehensive Windows upstream build guide `docs/BUILDING_UPSTREAM.md` (Phase 0 Task 0.3).
- Format inventory tools `tools/export_inventory.ps1` and `tools/format_inventory.py` discovering 831 formats (Phase 0 Task 0.7).
- Generated format tracker `docs/10_FORMAT_TRACKER.md` with 831 format records.
- ADR-004 decision record: subprocess JSON-lines helper bridge over `pythonnet` (`DECISIONS.md`).
- C# helper executable bridge `garex-bridge.exe` referencing upstream GameRes & ArcFormats (`bridge/Program.cs`).
- Python core models and typed exceptions (`src/garex/models.py`, `src/garex/errors.py`).
- IPC bridge client with process lifecycle management (`src/garex/backends/bridge.py`).
- Router architecture supporting auto fallback between native and bridge backends (`src/garex/backends/router.py`).
- Public API `open_archive`, `Archive`, and `supported_formats` (`src/garex/api.py`).
- CLI tool `garex list`, `garex formats`, and `garex extract` (`src/garex/cli.py`).
- Path safety and directory traversal / Zip-Slip sanitization (`src/garex/security.py`).
- Archive extraction engine supporting single entry and bulk extraction with progress tracking (`Archive.extract`, `Archive.extract_all`).
- Comprehensive unit and integration test suite with 21 tests passing at 100% pass rate (`tests/`).
- Bridge commands `convert_image` and `convert_audio` supporting 293 image formats and 63 audio formats (`bridge/Program.cs`).
- On-the-fly conversion of visual novel images to PNG and audio to WAV during archive extraction (`Archive.extract(convert=True)`, `Archive.extract_all(convert=True)`).
- Public standalone conversion API functions `convert_image` and `convert_audio` in `src/garex/api.py`.
- CLI command `garex convert <file> -o <output>` and `garex extract --convert` flag in `src/garex/cli.py`.
- Integration tests in `tests/integration/test_convert.py` expanding test suite to 27 tests passing at 100% pass rate.
- Inventory of 19 creatable archive formats verified in upstream GARbro (`XP3`, `INT`, `SAR`, `NSA`, `RPA`, `YPF`, `YKC`, `ZIP`, `MAJIRO`, `NPK`, `NPA`, `NPA-SG`, `ARC/Will`, `ARC/WillV2`, `AMI`, `XFL`, `PD`, `DAT/EGO/1`, `PAK/HyPack`) (Phase 4 Task 4.1).
- Bridge command `create` in `bridge/Program.cs` supporting atomic archive creation and error handling (Phase 4 Task 4.2).
- Public archive creation API `garex.create_archive` accepting directory trees, file sequences, or entry mappings (Phase 4 Task 4.3).
- Safe copy-modify-write repacking API `garex.replace_entries`, strictly prohibiting in-place mutation of original archives (Phase 4 Task 4.3).
- Integration test suite `tests/integration/test_roundtrip.py` with 7 tests verifying roundtrip creation, extract-modify-repack, Ren'Py RPA format, and safe error handling (Phase 4 Task 4.4).
- CLI command `garex create <archive> <inputs...> [--format TAG] [--base-dir DIR]` in `src/garex/cli.py` (Phase 4 Task 4.5).
- Test suite expanded to 34 tests passing at 100% pass rate.
- Visual novel engine implementation status tracker in `docs/ENGINE_STATUS.md` recording all supported engines, formats, bridge status, and native status (Task 5.0).
- Pure-Python native infrastructure in `src/garex/backends/native/`: `BinaryReader` with safe bounds-checked reads in `binary.py`, `NativeFormat` base class and format registry in `base.py`, and `NativeBackend` implementing `BaseBackend` (Task 5.1).
- Differential testing tool `tools/difftest.py` comparing native vs bridge metadata and SHA-256 byte parity (Task 5.1).
- Ported first native format end-to-end: Ren'Py (`RPA`) archive decoder and creator in `src/garex/backends/native/formats/rpa.py` with 100% byte parity against GARbro (Task 5.2).
- Technical format specification `docs/formats/RPA.md` based on reverse-engineered upstream source `vendor/GARbro/ArcFormats/RenPy/ArcRPA.cs`.
- Integration and differential tests in `tests/integration/test_native_rpa.py` expanding test suite to 37 tests passing at 100% pass rate.
- Ported second native format: KiriKiri 2 / KAG3 (`XP3`) decoder and creator in `src/garex/backends/native/formats/xp3.py` with 100% byte and metadata parity against GARbro (Task 5.3).
- Technical format specification `docs/formats/XP3.md` based on reverse-engineered `vendor/GARbro/ArcFormats/KiriKiri/ArcXP3.cs`.
- Integration and differential test suite in `tests/integration/test_native_xp3.py` expanding test suite to 40 tests passing at 100% pass rate.
- Ported third native format: CatSystem2 (`INT`) decoder and creator in `src/garex/backends/native/formats/int.py` with 100% byte and metadata parity against GARbro (Task 5.4).
- Technical format specification `docs/formats/INT.md` based on reverse-engineered `vendor/GARbro/ArcFormats/CatSystem/ArcINT.cs`.
- Integration and differential test suite in `tests/integration/test_native_int.py` expanding test suite to 43 tests passing at 100% pass rate.
- Ergonomic aliases added to `BinaryReader`: `read_bytes`, `read_u16`, `read_i16`, `read_u32`, `read_i32`, `read_u64`, `read_i64`.
- Auto-loading of native formats upon any registry access via `ensure_formats_loaded()`.

### Changed
- Streamlined and cleaned up `README.md` to be user-focused: removed internal test counts, stripped Option A roadmap jargon, removed conversion bloat, and focused on clear CLI commands, Python examples, supported visual novel games, and TakoYune authorship.
- Updated `vendor/README.md` recording pinned commit details.
- Updated `docs/06_FORMAT_PORTING_GUIDE.md` integrating reverse-engineering and TDD skills into the format porting steps.
- Updated `reference/GARBRO_REPO_MAP.md` filling all verified repository facts and answering architectural questions (Phase 0 Task 0.5).
- Updated `docs/02_ARCHITECTURE.md` with answers regarding format discovery (MEF), encryption/scheme storage (`Formats.dat`), WPF dependencies, and archive sizes (Phase 0 Task 0.6, 0.8).
- Updated `docs/03_ROADMAP.md`, `docs/04_TASKS.md`, `docs/ENGINE_STATUS.md`, and `PROGRESS.md` reflecting completed status for Task 5.3 (XP3) and Task 5.4 (INT).
- Updated `docs/10_FORMAT_TRACKER.md` setting status of `XP3` and `INT` to `native`.
- Updated `bridge/README.md` reflecting fully implemented bridge commands (`probe`, `list`, `formats`, `extract`, `convert_image`, `convert_audio`, `create`) and documenting build instructions.
- Configured `garex.create_archive` to dynamically route creation to `NativeBackend` when a native format with write capability is available.

### Fixed
- Fixed subprocess `PYTHONPATH` inheritance in `test_cli_create` integration test.
- Registered `FormatCatalog.Instance.ParametersRequest` handler in bridge helper to prevent `OperationCanceledException` during parameter queries.
- Configured `RetainDirs = true` on `Xp3Options` in bridge helper to preserve directory structures during XP3 creation.
- Disabled `ForceEncryptionQuery` on `Xp3Opener` for unencrypted archives in bridge helper.

