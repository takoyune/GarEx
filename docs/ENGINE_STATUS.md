# Visual Novel Engine Support Guide

This document provides a comprehensive overview of visual novel game engines and resource formats supported by **GarEx**, their capabilities (Read, Extract, Repack), and famous games built on them.

---

## ⚡ Mainstream Engines (100% Pure Python, Cross-Platform)

These formats run with **zero external dependencies** across Windows, Linux, macOS, and Steam Deck with verified byte-for-byte parity:

| Engine | Format Tag | Extension | Read / Browse | Extract Assets | Create / Repack | Prominent Visual Novels |
| :--- | :--- | :--- | :---: | :---: | :---: | :--- |
| **Ren'Py** | `RPA` | `.rpa` | ✅ | ✅ | ✅ | *Doki Doki Literature Club*, *Katawa Shoujo*, *Slay the Princess* |
| **KiriKiri 2 / TVP** | `XP3` | `.xp3` | ✅ | ✅ | ✅ | *Fate/stay night*, *Fate/hollow ataraxia*, *Tsukihime*, *Witch on the Holy Night* |
| **CatSystem2** | `INT` | `.int` | ✅ | ✅ | ✅ | *Grisaia no Kajitsu*, *Chrono Clock*, Frontwing & Windmill visual novels |
| **NScripter** | `SAR` | `.sar` | ✅ | ✅ | ✅ | *Tsukihime (Classic)*, *Kagetsu Tohya*, Naoki Takahashi engine titles |
| **NScripter / ONScripter** | `NSA` | `.nsa` | ✅ | ✅ | ✅ | *Higurashi When They Cry*, *Umineko When They Cry*, *Narcissu* |
| **YU-RIS** | `YPF` | `.ypf` | ✅ | ✅ | ✅ | *G Senjou no Maou*, *Sharin no Kuni*, Akabeisoft2, CLOCKUP |
| **AliceSoft (System 3)** | `ALD` | `.ald` | ✅ | ✅ | ✅ | *Rance 01* - *VI*, *Toushin Toshi II*, *Galzoo Island*, *Daiakuji* |
| **AliceSoft (System 4)** | `AFA` | `.afa` | ✅ | ✅ | ✅ | *Rance* series, *Evenicle*, *Galzoo Island* |
| **CIRCUS** | `PCK` | `.pck`, `.dat` | ✅ | ✅ | ✅ | *D.C. ~Da Capo~* series, *Suika* |
| **Waffle / NekoSDK** | `NEKOPACK/4` | `.pak` | ✅ | ✅ | ✅ | *Maid to Majutsushi*, Waffle / NekoSDK visual novels |
| **Majiro** | `MAJIRO` | `.arc` | ✅ | ✅ | ✅ | *Kara no Shoujo*, *Cartagra*, *Flowers* series, Innocent Grey, 5621 engine |
| **BGI / Ethornell** | `BURIKO ARC` | `.arc` | ✅ | ✅ | ✅ | *Fortune Arterial*, *Daitoshokan no Hitsujikai*, *Tayutama*, August, Lump of Sugar |
| **Will Co.** | `ARC/Will` | `.arc` | ✅ | ✅ | ✅ | *Sincere*, Tactics / Nexton, *One ~Kagayaku Kisetsu e~*, Pulltop early titles |
| **Caramel BOX** | `ARC3` | `.bin`, `.ar3`, `.ac3` | ✅ | ✅ | Planned | *Otome wa Boku ni Koishiteru (Otoboku)*, *Shuumatsu Shoujo Gensou Alicematic*, *Blue Blaster* |
| **Favorite View Point (FVP)** | `BIN/ACPXPK` | `.bin` | ✅ | ✅ | ✅ | *Wasurenagusa ~Forget-me-Not~*, *Hoshizora no Memoria*, Unison Shift, Favorite |
| **Valkyria** | `DAT/VALKYRIA` | `.dat` | ✅ | ✅ | ✅ | *Valkyria* visual novels, classic studio titles |
| **FFA System** | `FFA/DAT`, `FFA/JDAT`, `FFA/ARC` | `.dat`, `.lst`, `.arc` | ✅ | ✅ | ✅ | *X2: Wandering Galaxy* (*X2WIN*), Black Package visual novels |
| **LiLiM / Le.Chocolat** | `AOS`, `AOSv2` | `.aos` | ✅ | ✅ | ✅ | LiLiM and Le.Chocolat visual novel catalog |
| **Yuka Script** | `YKC` | `.ykc`, `.dat` | ✅ | ✅ | ✅ | Yuka script engine resource archives (`YKC001` / `YKC002`, `YKS001` scripts) |
| **MAGES. / 5pb.** | `MPK/MAGES` | `.mpk` | ✅ | ✅ | Planned | *Steins;Gate*, *Chaos;Child*, MAGES. archives |
| **RealLive (Voice)** | `OVK` | `.ovk`, `.nwk` | ✅ | ✅ | Planned | VisualArt's/Key *Clannad*, *Air*, *Kanon* voice packs |
| **Silky's** | `MFG` | `.mfg`, `.mfm`, `.mfs` | ✅ | ✅ | Planned | Silky's `ALPF` resource archives |
| **Abel** | `DAT/FPK` | `.dat` | ✅ | ✅ | Planned | Abel `FPK\0` resource archives |
| **Nitro+ / MAGI** | `PAK/MAGI` | `.pak` | ✅ | ✅ | Planned | Nitro+ MAGI v3/v4 zlib-compressed archives |
| **Eushully** | `ALF` | `.alf` | ✅ | ✅ | Planned | *Kamidori Alchemy Meister*, AGE Engine (`sys4ini.bin` / `sys3ini.bin` / `.AAI`) |
| **Nitro+ (NPP)** | `NPP` | `.npp` | ✅ | ✅ | Planned | Nitro+ LZSS resource archives |
| **Leaf / Aquaplus** | `PAK/KCAP`, `LAC`, `PAK/LAC`, `A/Leaf` | `.pak`, `.lac`, `.a` | ✅ | ✅ | Planned | Leaf KCAP v0/v1/v2, LAC (`frame_fill=0x20`), PAK/LAC & `.a` archives |
| **Silky's (AI6WIN / Azurite / IFL)** | `ARC/AI6WIN`, `ARC/AZURITE`, `IFL` | `.arc`, `.ifl` | ✅ | ✅ | Planned | AI6WIN, Azurite & Silky's IFL visual novel archives |
| **Abel (ADVEngine)** | `ARC/ADVENGINE` | *(no ext)* | ✅ | ✅ | Planned | Abel ADVEngine archives (`.acd` / `.cmp`) |
| **Kogado** | `ARC/KOGADO` | `.arc` | ✅ | ✅ | Planned | Kogado engine `.arc` archives |
| **LiveMaker** | `DAT/vf` | `.dat`, `.ext`, `.exe` | ✅ | ✅ | Planned | LiveMaker resource archives (raw/zlib/scrambled) |
| **AdvHD / WillPlus** | `ARC/WillV2` | `.arc`, `.ar2` | ✅ | ✅ | ✅ | AdvHD `Rio.arc` & Pulltop v2 archives (UTF-16LE, `.ws2`/`.psp`) |
| **QLIE** | `PACK/QLIE` | `.pack` | ✅ | ✅ | Planned | QLIE v1/v2 & `1PC\xff`; encrypted v3+/`key.fkey` raises `EncryptedArchiveError` |
| **SiglusEngine** | `SIGLUS/PCK` | `.pck` | ✅ | ✅ | Planned | Unencrypted `Scene.pck`; `extra_key_use != 0` raises `EncryptedArchiveError` |

### Additional Pure-Python Native Handlers (66 Added — 108 / 466 Archives Total)

Batches 3–13 added 66 more zero-dependency pure-Python archive handlers (reaching **108 / 466 archives = 23.2%**; **108 / 831 total formats = 13.0%**). See [docs/FORMAT_TRACKER.md](FORMAT_TRACKER.md) for the authoritative per-format list and `docs/formats/*.md` for each specification:

- **Batch 3 (6)**: `PAC/SHA`, `MIF`, `VSD/AI5WIN`, `MRG/mrg0`, `GSD`, `ALK`
- **Batch 4 (6, read/write)**: `PACK/CDPA`, `ARC/ARC1`, `MJA`, `DAT/ACHV`, `GPK2`, `TEX/LEAF`
- **Batch 5 (6, read/write)**: `FPK/MFWY`, `BSC`, `CFP/CAPYBARA`, `CCF`, `WVX`, `AFS`
- **Batch 6 (6, read/write)**: `GLNK/MIRIS`, `DAT/CHERRY`, `DAT/CLS`, `MBF`, `VPK1`, `CRM`
- **Batch 7 (6)**: `AAR`, `DAT/YOX`, `PAK/IPAC`, `DAT/TASKFORCE`, `ARCX`, `TLZ`
- **Batch 8 (6, read/write)**: `PAC/PARSLEY`, `PK/BISHOP`, `IFX`, `ARC/ONE-UP`, `060/POG`, `PAC/LUNA`
- **Batch 9 (6, read/write)**: `KPC`, `PAK/FilePack`, `SZS`, `PACK2/Palette`, `KAR`, `XPK`
- **Batch 10 (6, read/write)**: `XARC/XUSE`, `IFP`, `GX`, `GAMEDAT`, `DAT/DJSYSTEM`, `PAC/UMPK`
- **Batch 11 (6, read/write)**: `BIN/ODIO`, `DAT/ARC2`, `ARCC`, `MAI`, `IGA`, `TTD`
- **Batch 12 (6, read/write)**: `DAF1`, `WBP`, `PAK/Debonosu`, `BSA`, `DAT/CSPACK`, `FLT`
- **Batch 13 (6)**: `DAT/LNK2`, `ACV`, `SG/cOBJ`, `CAB/PackDat3`, `DAT/MIK01`, `DAT/BLD`

---

## 🏛️ Extended Commercial Engine Catalog (Universal Bridge)

Over 800 visual novel formats from classic commercial studios are supported through GarEx's universal bridge:

### Major Commercial Engines

| Engine / Developer | Format Tag | Extension | Read / Extract | Repack | Famous Visual Novels & Studios |
| :--- | :--- | :--- | :---: | :---: | :--- |
| **Eushully** | `ALF`, `AGF` | `.alf`, `.agf` | ✅ | Planned | *Kamidori Alchemy Meister*, AGE Engine titles |
| **Marmalade / Entis** | `NOA` | `.noa` | ✅ | Planned | Entis GLS visual novels |
| **Yuka Script** | `YKC` | `.ykc` | ✅ | ✅ | Yuka script engine resource archives |
| **Nitro+ (NPA)** | `NPA` | `.npa` | ✅ | ✅ | *Saya no Uta*, *Demonbane*, classic Nitro+ titles |
| **Nitro+ / 5pb. (Mware)** | `NPA-SG`, `NPK` | `.npa`, `.npk` | ✅ | ✅ | *Steins;Gate*, *Chaos;Head*, 5pb./MAGES engine |
| **RealLive** | `SEEN` | `.seen`, `.ovr` | ✅ | Planned | *Clannad*, *Air*, *Kanon*, VisualArt's/Key engine |
| **SiglusEngine** | `NWA`, `G00` | `.nwa`, `.g00` | ✅ | Planned | *Rewrite*, *Summer Pockets*, VisualArt's modern engine |

### Classic & Doujin Studios

| Developer / Studio | Formats | Extension | Description / Notable Titles |
| :--- | :--- | :--- | :--- |
| **Leaf / Aquaplus** | `LEAF`, `LAC` | `.pak`, `.lac` | *Utawarerumono*, *White Album 2*, *To Heart* |
| **Innocent Grey** | `MAJIRO`, `DAT` | `.arc`, `.dat` | *Kara no Shoujo*, *Cartagra* |
| **Liar-soft** | `WAR`, `DAT` | `.war`, `.dat` | *Steampunk* series (*G弦上の魔王*, *紫影のソナーニル*) |
| **Tactics / Nexton** | `ARC/Will`, `ARC/WillV2` | `.arc` | *One ~Kagayaku Kisetsu e~*, early Key works |
| **Studio e.go!** | `DAT/EGO` | `.dat` | *Castle Fantasia*, *Izumo* series |
| **Caramel Box** | `BIN`, `DAT` | `.bin`, `.dat` | *Otome wa Boku ni Koishiteru* |
| **Minori** | `PA`, `DAT` | `.pck`, `.dat` | *ef - a fairy tale of the two.*, *Eden* |
| **Pulltop** | `CPK`, `DAT` | `.cpk`, `.dat` | *Kono Oozora ni, Tsubasa wo Hirogete* |
| **Sprite** | `DAT`, `BIN` | `.dat`, `.bin` | *Ao no Kanata no Four Rhythm (Aokana)* |
| **SMEE** | `DAT`, `BIN` | `.dat`, `.bin` | *Making*Lovers*, *Fureraba* |

---

## 🔎 Looking for a Specific Format?

Consult [docs/FORMAT_TRACKER.md](FORMAT_TRACKER.md) for the complete index of all 831 archive, image, audio, and script formats recognized by GarEx.
