<a id="readme-top"></a>

<div align="center">

[![Python Version](https://img.shields.io/badge/python-3.10+-3776AB.svg?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=for-the-badge)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-2ea44f.svg?style=for-the-badge)](https://github.com/TakoYune/GarEx)
[![CI](https://github.com/TakoYune/GarEx/actions/workflows/ci.yml/badge.svg?style=for-the-badge)](https://github.com/TakoYune/GarEx/actions)

</div>

<div align="center">

[English](README.md) &nbsp;|&nbsp; **日本語** &nbsp;|&nbsp; [简体中文](README.zh-CN.md)

</div>

<br />
<div align="center">
  <h1 align="center">GarEx</h1>

  <p align="center">
    <strong>モダンで高速なビジュアルノベル向けアーカイブ展開・閲覧・リパックライブラリ & CLI</strong>
    <br />
    <br />
    <strong>全 4 カテゴリで 200 以上のハンドラが純 Python 化済み（全 831 フォーマットの 25%！）</strong>
    <br />
    <strong>アーカイブ 122</strong> &middot; <strong>画像 65</strong> &middot; <strong>音声 12</strong> &middot; <strong>スクリプト 9/9 (100%)</strong> &middot; <strong>外部依存ゼロ</strong>
    <br />
    <br />
    <a href="docs/ENGINE_STATUS.md"><strong>対応エンジン一覧を見る »</strong></a>
    <br />
    <br />
    <a href="docs/CONTRIBUTING.md">コントリビュートガイド</a>
    &middot;
    <a href="https://github.com/TakoYune/GarEx/issues/new?labels=bug">バグ報告</a>
    &middot;
    <a href="https://github.com/TakoYune/GarEx/issues/new?labels=enhancement">フォーマット要望</a>
  </p>
</div>

> [!IMPORTANT]
> **全 4 カテゴリで 200 種類以上のビジュアルノベルフォーマットが 100% 純 Python 対応！**  
> 現在 **208 個の純 Python ネイティブハンドラ**（**アーカイブ 122 + 画像 65 + 音声 12 + スクリプト 9/9**）を搭載し、Windows / Linux / macOS で**外部依存ゼロ**で動作します。今後も対応フォーマットを継続的に追加予定です。

---

## プロジェクトについて

**GarEx** は **[GARbro](https://github.com/morkt/GARbro)** の思想を受け継ぐオープンソースの Python ライブラリ・CLI ツールです。

- **100% 純 Python（外部依存ゼロ）**: 主要なビジュアルノベルエンジンを Windows / Linux / macOS でクロスプラットフォーム実行可能。
- **ユニバーサルブリッジ**: Windows（または Wine）上で従来の 800 以上の商用フォーマットにアクセス可能。
- **メモリ直接読み込み**: `arc.read()` / `arc.open()` により一時ファイルなしでエントリを読み取り可能。
- **エージェント / 自動化対応 CLI**: `garex probe / list / formats --json` で構造化 JSON を出力。
- **強化されたセキュリティ**: Zip-Slip パストラバーサル防止、制限付き RPA Unpickler（RCE 対策）、サイズ上限付き `zlib` / `bz2` / `LZSS` 展開、暗号化 XP3 の早期検知（`EncryptedArchiveError`）。

---

## インストール

```bash
pip install garex
```

開発用インストール:

```bash
git clone https://github.com/TakoYune/GarEx.git
cd GarEx
pip install -e ".[dev]"
```

> [!NOTE]
> `pip install garex` には **208 個の純 Python ネイティブハンドラ**（アーカイブ 122・画像 65・音声 12・スクリプト 9）が含まれており、追加依存ゼロで動作します。オプションの Windows C# ブリッジ（`garex-bridge.exe`、`GameRes.dll`、`ArcFormats.dll`、`Formats.dat`）は **PyPI パッケージには同梱されていません**。ブリッジ専用フォーマットが必要な場合は [docs/BUILDING.md](docs/BUILDING.md) に従ってローカルビルドしてください。

---

## クイックスタート

### CLI

```bash
# アーカイブ内のファイル一覧
garex list game.xp3

# 自動化・翻訳ツール向け JSON 出力
garex probe game.xp3 --json
garex list game.xp3 --json
garex formats --backend native --json

# 全ファイルを展開
garex extract game.xp3 -o ./unpacked/

# 展開と同時に画像/音声を PNG/WAV へ変換（Windows ブリッジ）
garex extract game.pck --convert -o ./unpacked/

# 新規アーカイブ作成 / リパック
garex create patch.xp3 ./modded_files/ --format XP3
```

### Python API

```python
import garex

with garex.open_archive("game.xp3") as arc:
    print(f"Format: {arc.format} | Files: {len(arc)}")
    data = arc.read("scripts/scene01.ks")  # 一時ファイル不要でメモリ直接読み込み
    arc.extract_all("./output_folder/")

# 安全なリパック（コピー・変更・SHA-256 検証・アトミック置換）
garex.replace_entries(
    "game.xp3",
    "game_patched.xp3",
    {"scripts/scene01.ks": "modded/scene01.ks"},
    verify=True,
)
```

---

## 純 Python 移植の進捗状況

[`docs/FORMAT_TRACKER.md`](docs/FORMAT_TRACKER.md) に基づく現在の対応状況:

| カテゴリ | 合計 | ネイティブ（純 Python） | ブリッジ残り | 進捗率 |
| :--- | :---: | :---: | :---: | :---: |
| **アーカイブ** | **466** | **122** *（122 ハンドラ）* | **344** | **26.2%** |
| **画像デコーダ** | **293** | **65** *（標準ライブラリ PNG 出力）* | **228** | **22.2%** |
| **音声デコーダ** | **63** | **12** *（Ogg/WAV 展開）* | **51** | **19.0%** |
| **スクリプト** | **9** | **9** *（100% 完了！）* | **0** | **100.0%** |
| **合計** | **831** | **208** | **623** | **25.0%** |

> 主な対応エンジン: Ren'Py (`RPA`)、KiriKiri (`XP3`)、CatSystem2 (`INT`)、NScripter (`SAR`/`NSA`)、YU-RIS (`YPF`)、AliceSoft (`ALD`/`AFA`)、CIRCUS (`PCK`)、Majiro、BGI/Ethornell、Will Co./AdvHD (`ARC/Will`・`ARC/WillV2`)、LiveMaker (`DAT/vf`)、QLIE (`PACK/QLIE`)、SiglusEngine (`SIGLUS/PCK`)、Eushully (`ALF`)、Nitro+/MAGES. ほか **90 種類以上**。全一覧は [`docs/ENGINE_STATUS.md`](docs/ENGINE_STATUS.md) および [`docs/FORMAT_TRACKER.md`](docs/FORMAT_TRACKER.md) を参照してください。

---

## クレジット・ライセンス

- **開発**: **[TakoYune](https://github.com/TakoYune)**
- **継承元**: **[morkt](https://github.com/morkt)** — **[GARbro](https://github.com/morkt/GARbro)** 作者（MIT License）
- **ライセンス**: **[MIT License](LICENSE)**
