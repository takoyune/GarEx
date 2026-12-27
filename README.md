<a id="readme-top"></a>

<!-- PROJECT SHIELDS -->
<div align="center">

[![Python Version](https://img.shields.io/badge/python-3.10+-3776AB.svg?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=for-the-badge)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-2ea44f.svg?style=for-the-badge)](https://github.com/TakoYune/GarEx)
[![CI](https://github.com/TakoYune/GarEx/actions/workflows/ci.yml/badge.svg?style=for-the-badge)](https://github.com/TakoYune/GarEx/actions)

</div>

<!-- LANGUAGE SWITCHER -->
<div align="center">

**English** &nbsp;|&nbsp; [日本語](README.ja.md) &nbsp;|&nbsp; [简体中文](README.zh-CN.md)

</div>

<!-- PROJECT HEADER -->
<br />
<div align="center">
  <h1 align="center">GarEx</h1>

  <p align="center">
    <strong>A modern, high-performance visual novel archive extractor, browser, and repacker.</strong>
    <br />
    <strong>42 pure-Python native handlers</strong> (zero deps) &middot; <strong>831 total formats</strong> via universal bridge
    <br />
    <br />
    <a href="docs/ENGINE_STATUS.md"><strong>Explore Supported Engines »</strong></a>
    <br />
    <br />
    <a href="docs/CONTRIBUTING.md">How to Contribute</a>
    &middot;
    <a href="https://github.com/TakoYune/GarEx/issues/new?labels=bug">Report Bug</a>
    &middot;
    <a href="https://github.com/TakoYune/GarEx/issues/new?labels=enhancement">Request Format</a>
  </p>
</div>

<!-- TABLE OF CONTENTS -->
<details>
  <summary>Table of Contents</summary>
  <ol>
    <li>
      <a href="#about-the-project">About The Project</a>
      <ul>
        <li><a href="#key-features">Key Features</a></li>
      </ul>
    </li>
    <li><a href="#installation">Installation</a></li>
    <li>
      <a href="#quickstart">Quickstart</a>
      <ul>
        <li><a href="#command-line-interface-cli">Command Line Interface (CLI)</a></li>
        <li><a href="#python-api">Python API</a></li>
      </ul>
    </li>
    <li><a href="#native-python-progress">Native Python Progress</a></li>
    <li><a href="#supported-engines">Supported Engines</a></li>
    <li><a href="#advanced-capabilities">Advanced Capabilities</a></li>
    <li><a href="#contributing">Contributing</a></li>
    <li><a href="#credits--license">Credits & License</a></li>
  </ol>
</details>

---

<!-- ABOUT THE PROJECT -->
## About The Project

Visual novel preservation, translation, and modding often run into proprietary archive formats, platform-locked tools, or discontinued legacy utilities. 

**GarEx** is the open-source continuation of **[GARbro](https://github.com/morkt/GARbro)**, developed and maintained by **[TakoYune](https://github.com/TakoYune)**. It bridges visual novel game archiving with the modern cross-platform Python ecosystem:

- **100% Pure Python** for mainstream visual novel engines (cross-platform on Windows, Linux, and macOS with zero external dependencies).
- **Universal Bridge** providing seamless access to the classic 800+ commercial format catalog on Windows (or Linux via Wine).
- **On-the-Fly Conversion** for proprietary visual novel images and audio to standard PNG/WAV via the Windows bridge.
- **Enterprise Path Safety** protecting against Zip-Slip path traversal and invalid filesystem characters.

<p align="right">(<a href="#readme-top">back to top</a>)</p>

---

### Key Features

- ⚡ **Cross-Platform Native Core**: Pure Python formats (Ren'Py, KiriKiri, CatSystem2, NScripter) run natively on Windows, Linux, and macOS.
- 📦 **Read, Extract & Repack**: Browse file tables, extract single entries or entire archives, and create new packages.
- 🖼️ **On-The-Fly Conversion**: Auto-convert proprietary image formats (`.crx`, `.tlg`, `.g00`, `.abm`) to `.png` during extraction (Windows bridge).
- 🛡️ **Hardened Security**: Prevents directory traversal (`../../`) and sanitizes Windows-illegal path characters.
- 🎯 **Differential Parity**: Verified byte-for-byte SHA-256 equivalence against upstream GARbro.

<p align="right">(<a href="#readme-top">back to top</a>)</p>

---

## Installation

Install GarEx from PyPI:

```bash
pip install garex
```

Or install with development dependencies:

```bash
git clone https://github.com/TakoYune/GarEx.git
cd GarEx
pip install -e ".[dev]"
```

<p align="right">(<a href="#readme-top">back to top</a>)</p>

---

## Quickstart

### Command Line Interface (CLI)

```bash
# List all files inside an archive
garex list game.xp3

# Machine-readable JSON output for scripts & AI/translation tools
garex probe game.xp3 --json
garex list game.xp3 --json
garex formats --backend native --json

# Extract an archive to an output folder
garex extract game.xp3 -o ./unpacked/

# Extract and convert proprietary images/audio to PNG and WAV on the fly
garex extract game.pck --convert -o ./unpacked/

# Extract only a specific file
garex extract game.xp3 --entry "scripts/scene01.ks" -o ./unpacked/

# Repack or create a new archive from a folder
garex create patch.xp3 ./modded_files/ --format XP3
```

> [!TIP]
> You can also run commands with `python -m garex` (e.g., `python -m garex list game.xp3`), which works immediately on all operating systems even if Python's `Scripts/` directory is not yet added to your environment `PATH`.


### Python API

#### Browsing and Extracting Archives
```python
import garex

# Open and inspect any supported archive
with garex.open_archive("game.xp3") as arc:
    print(f"Format: {arc.format} | Total Files: {len(arc.entries())}")

    # Inspect entries
    for entry in arc.entries()[:5]:
        print(f"  • {entry.name} ({entry.size:,} bytes)")

    # Extract all assets
    arc.extract_all("./output_folder/")
```

#### Extracting a Specific Single File
```python
with garex.open_archive("script.rpa") as arc:
    # Extract only a single target file to a destination folder
    extracted_path = arc.extract("story/chapter1.rpy", destination="./unpacked/")
    print(f"Extracted to: {extracted_path}")
```

#### Repacking & Creating Archives
```python
from pathlib import Path
import garex

# Build an archive from a folder
garex.create_archive(
    "patch.xp3",
    files=Path("modded_scripts/"),
    format="XP3",
)
# Read a single entry directly into memory (no temp files!)
with garex.open_archive("script.rpa") as arc:
    raw = arc.read("story/chapter1.rpy")
    with arc.open("story/chapter1.rpy") as stream:
        head = stream.read(64)

# Safe verified repack (copy-modify-write + SHA-256 verification)
garex.replace_entries(
    "game.xp3",
    "game_patched.xp3",
    {"scripts/scene01.ks": "modded/scene01.ks"},
    verify=True,
)
```

<p align="right">(<a href="#readme-top">back to top</a>)</p>

---

## Native Python Progress

Current pure-Python cross-platform porting status from [`docs/FORMAT_TRACKER.md`](docs/FORMAT_TRACKER.md) (**v0.2.1**):

| Category | Total | Native (Pure Python) | Left on Bridge | Progress |
| :--- | :---: | :---: | :---: | :---: |
| **Archive Containers** | **466** | **42** *(42 canonical handlers + `SIGLUS/PCK`)* | **424** | **9.0%** |
| **Image Decoders** | **293** | 0 | 293 | 0.0% |
| **Audio Decoders** | **63** | 0 | 63 | 0.0% |
| **Script Decoders** | **9** | 0 | 9 | 0.0% |
| **Total Catalog** | **831** | **42** | **789** | **5.1%** |

> ✅ **All mainstream visual novel archive engines are already 100% native Python** with **279+ passing tests** and zero runtime dependencies (`dependencies = []`).

<p align="right">(<a href="#readme-top">back to top</a>)</p>

---

## Supported Engines

GarEx combines native pure-Python format decoders with a universal bridge to cover both modern and classic visual novel engines:

| Engine | Format Tag | Primary Ext | Status | Prominent Visual Novels |
| :--- | :--- | :---: | :---: | :--- |
| **Ren'Py** | `RPA` | `.rpa` | Native (Pure Python) | *Doki Doki Literature Club*, *Slay the Princess* |
| **KiriKiri 2 / TVP** | `XP3` | `.xp3` | Native (Pure Python) | *Fate/stay night*, *Fate/hollow ataraxia*, *Tsukihime* |
| **CatSystem2** | `INT` | `.int` | Native (Pure Python) | *Grisaia no Kajitsu*, *Chrono Clock*, Frontwing games |
| **NScripter** | `SAR` / `NSA` | `.sar`, `.nsa` | Native (Pure Python) | *Higurashi When They Cry*, *Umineko*, *Narcissu* |
| **YU-RIS** | `YPF` | `.ypf` | Native (Pure Python) | *G Senjou no Maou*, CLOCKUP visual novels |
| **AliceSoft (System 3)** | `ALD` | `.ald` | Native (Pure Python) | *Rance* series, *Toushin Toshi II*, *Galzoo Island* |
| **AliceSoft (System 4)** | `AFA` | `.afa` | Native (Pure Python) | *Rance* series, *Evenicle*, *Galzoo Island* |
| **CIRCUS** | `PCK` | `.pck`, `.dat` | Native (Pure Python) | *D.C. ~Da Capo~* series |
| **Waffle / NekoSDK** | `NEKOPACK/4` | `.pak` | Native (Pure Python) | *Maid to Majutsushi*, Waffle visual novels |
| **Majiro** | `MAJIRO` | `.arc` | Native (Pure Python) | *Kara no Shoujo*, *Flowers*, Innocent Grey |
| **BGI / Ethornell** | `BURIKO ARC` | `.arc` | Native (Pure Python) | *Fortune Arterial*, *Tayutama*, August, Lump of Sugar |
| **Will Co.** | `ARC/Will` | `.arc` | Native (Pure Python) | *Sincere*, Tactics / Nexton, *One ~Kagayaku Kisetsu e~* |
| **Caramel BOX** | `ARC3` | `.bin`, `.ar3`, `.ac3` | Native (Pure Python) | *Otome wa Boku ni Koishiteru*, *Alicematic*, *Blue Blaster* |
| **Favorite View Point (FVP)** | `BIN/ACPXPK` | `.bin` | Native (Pure Python) | *Wasurenagusa ~Forget-me-Not~*, Unison Shift, Favorite |
| **Valkyria** | `DAT/VALKYRIA` | `.dat` | Native (Pure Python) | *Valkyria* visual novels |
| **FFA System** | `FFA/DAT`, `FFA/JDAT`, `FFA/ARC` | `.dat`, `.lst`, `.arc` | Native (Pure Python) | *X2: Wandering Galaxy* (*X2WIN*), Black Package games |
| **LiLiM / Le.Chocolat** | `AOS`, `AOSv2` | `.aos` | Native (Pure Python) | LiLiM and Le.Chocolat visual novels |
| **Yuka Script** | `YKC` | `.ykc`, `.dat` | Native (Pure Python) | Yuka script engine visual novels |
| **MAGES. / 5pb.** | `MPK/MAGES` | `.mpk` | Native (Pure Python) | MAGES. resource archives |
| **RealLive (Voice)** | `OVK` | `.ovk`, `.nwk` | Native (Pure Python) | *Clannad*, *Air*, *Kanon* voice archives |
| **Silky's** | `MFG` | `.mfg`, `.mfm`, `.mfs` | Native (Pure Python) | Silky's `ALPF` resource archives |
| **Abel** | `DAT/FPK` | `.dat` | Native (Pure Python) | Abel `FPK\0` resource archives |
| **Nitro+ / MAGI** | `PAK/MAGI` | `.pak` | Native (Pure Python) | Nitro+ MAGI v3/v4 archives |
| **Eushully** | `ALF` | `.alf` | Native (Pure Python) | *Kamidori Alchemy Meister*, AGE Engine |
| **Nitro+ (NPP)** | `NPP` | `.npp` | Native (Pure Python) | Nitro+ LZSS resource archives |
| **Leaf / Aquaplus** | `PAK/KCAP`, `LAC`, `PAK/LAC`, `A/Leaf` | `.pak`, `.lac`, `.a` | Native (Pure Python) | Leaf KCAP, LAC & `.a` resource archives |
| **Silky's** | `ARC/AI6WIN`, `ARC/AZURITE`, `IFL` | `.arc`, `.ifl` | Native (Pure Python) | AI6WIN, Azurite & IFL archives |
| **Abel (ADVEngine)** | `ARC/ADVENGINE` | *(no ext)* | Native (Pure Python) | Abel ADVEngine archives |
| **Kogado** | `ARC/KOGADO` | `.arc` | Native (Pure Python) | Kogado resource archives |
| **LiveMaker** | `DAT/vf` | `.dat`, `.ext`, `.exe` | Native (Pure Python) | LiveMaker archives (raw/zlib/scrambled) |
| **AdvHD / WillPlus** | `ARC/WillV2` | `.arc`, `.ar2` | Native (Pure Python) | AdvHD `Rio.arc` & Pulltop v2 archives |
| **QLIE** | `PACK/QLIE` | `.pack` | Native (Pure Python) | QLIE v1/v2 & `1PC\xff` (v3+ key boundary) |
| **SiglusEngine** | `SIGLUS/PCK` | `.pck` | Native (Pure Python) | Unencrypted `Scene.pck` (extra key boundary) |
| **Marmalade / Entis** | `NOA` | `.noa` | Bridge | *Entis GLS* visual novel catalog |
| **800+ Commercial Engines** | *Various* | *Various* | Bridge | Nitro+, Leaf/Aquaplus, Key/VisualArt's, Innocent Grey |

> 📖 **Full Catalog**: See [**`docs/ENGINE_STATUS.md`**](docs/ENGINE_STATUS.md) for game engine details and [**`docs/FORMAT_TRACKER.md`**](docs/FORMAT_TRACKER.md) for the complete list of 831 supported formats.
> 
> *Note: Native pure-Python formats run cross-platform on Windows, Linux, and macOS without external dependencies. Extended commercial bridge formats run on Windows (or Linux via Wine).*

<p align="right">(<a href="#readme-top">back to top</a>)</p>

---

## Advanced Capabilities

<details>
  <summary><strong>🖼️ On-The-Fly Image & Audio Conversion</strong></summary>
  <br />
  Many commercial visual novels store graphics and sound in encrypted or proprietary formats (such as Circus <code>.crx</code>, KiriKiri <code>.tlg</code>, or LiLiM <code>.abm</code>). GarEx can automatically decode and convert these into standard <code>.png</code> and <code>.wav</code> files during extraction:

```bash
garex extract data.pck --convert -o ./unpacked/
```
</details>

<details>
  <summary><strong>🛡️ Built-in Security & Path Traversal Protection</strong></summary>
  <br />
  Untrusted game archives may contain dangerous paths designed to overwrite arbitrary system files (Zip-Slip directory traversal) or names with illegal characters on Windows (<code>&lt; &gt; : " / \ | ? *</code>). GarEx automatically normalizes and sanitizes all entry paths before writing to disk.
</details>

<details>
  <summary><strong>⚡ Differential Parity Verification</strong></summary>
  <br />
  Every native format in GarEx is validated through automated differential testing against upstream GARbro to guarantee exact SHA-256 byte parity and metadata compatibility across thousands of commercial game assets.
</details>

<p align="right">(<a href="#readme-top">back to top</a>)</p>

---

## Contributing

Contributions are welcome! Whether you are interested in porting a new format to pure Python, improving performance, or reporting an issue:

1. Check the [Contributing Guide](docs/CONTRIBUTING.md) for environment setup and porting instructions.
2. Fork the repository and create your feature branch (`git checkout -b feat/new-format`).
3. Verify test suite pass: `python -m pytest tests/`.
4. Open a Pull Request.

<p align="right">(<a href="#readme-top">back to top</a>)</p>

---

## Credits & License

- **Lead Developer**: **[TakoYune](https://github.com/TakoYune)**
- **Heritage**: **[morkt](https://github.com/morkt)**, original creator of **[GARbro](https://github.com/morkt/GARbro)** (MIT License).
- **License**: Distributed under the permissive **[MIT License](LICENSE)**. See [**`docs/CREDITS.md`**](docs/CREDITS.md) for full attribution.

<p align="right">(<a href="#readme-top">back to top</a>)</p>
