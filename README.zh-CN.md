<a id="readme-top"></a>

<div align="center">

[![Python Version](https://img.shields.io/badge/python-3.10+-3776AB.svg?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=for-the-badge)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-2ea44f.svg?style=for-the-badge)](https://github.com/TakoYune/GarEx)
[![CI](https://github.com/TakoYune/GarEx/actions/workflows/ci.yml/badge.svg?style=for-the-badge)](https://github.com/TakoYune/GarEx/actions)

</div>

<div align="center">

[English](README.md) &nbsp;|&nbsp; [日本語](README.ja.md) &nbsp;|&nbsp; **简体中文**

</div>

<br />
<div align="center">
  <h1 align="center">GarEx</h1>

  <p align="center">
    <strong>现代、高性能的视觉小说封包浏览、解包与重打包库及 CLI 工具</strong>
    <br />
    <br />
    <strong>全部 4 大类别已有 200+ 处理器实现纯 Python 原生支持（占 831 总格式 25%！）</strong>
    <br />
    <strong>封包 122</strong> &middot; <strong>图像 65</strong> &middot; <strong>音频 12</strong> &middot; <strong>脚本 9/9 (100%)</strong> &middot; <strong>零外部依赖</strong>
    <br />
    <br />
    <a href="docs/ENGINE_STATUS.md"><strong>查看支持引擎列表 »</strong></a>
    <br />
    <br />
    <a href="docs/CONTRIBUTING.md">贡献指南</a>
    &middot;
    <a href="https://github.com/TakoYune/GarEx/issues/new?labels=bug">提交 Bug</a>
    &middot;
    <a href="https://github.com/TakoYune/GarEx/issues/new?labels=enhancement">请求新格式</a>
  </p>
</div>

> [!IMPORTANT]
> **全部 4 大类别 200+ 视觉小说格式现已 100% 纯 Python 原生支持！**  
> 目前已内置 **208 个纯 Python 原生处理器**（**122 个封包 + 65 个图像 + 12 个音频 + 9/9 个脚本**），可在 Windows / Linux / macOS 上**零外部依赖**直接运行，并仍在持续更新新增更多格式。

---

## 项目简介

**GarEx** 是 **[GARbro](https://github.com/morkt/GARbro)** 的现代开源继任项目，旨在为视觉小说保存、翻译与 Mod 开发提供跨平台的 Python 工具链。

- **100% 纯 Python（零外部依赖）**：主流视觉小说引擎在 Windows / Linux / macOS 上原生运行。
- **通用桥接**：在 Windows（或 Wine）上无缝支持 800+ 经典商业格式。
- **内存直接读取**：`arc.read()` / `arc.open()` 无需创建临时目录即可直接读取条目字节流。
- **对 AI / 翻译工具友好**：支持 `garex probe / list / formats --json`，返回结构化 JSON 与明确错误码。
- **安全加固**：内置 Zip-Slip 路径穿越防护、受限 RPA Unpickler（防 RCE）、带上限保护的 `zlib` / `bz2` / `LZSS` 解压，以及 XP3 加密标记早期识别（抛出 `EncryptedArchiveError`）。

---

## 安装

```bash
pip install garex
```

本地开发安装：

```bash
git clone https://github.com/TakoYune/GarEx.git
cd GarEx
pip install -e ".[dev]"
```

> [!NOTE]
> `pip install garex` 内置全部 **208 个纯 Python 原生处理器**（封包 122 · 图像 65 · 音频 12 · 脚本 9），零额外依赖即可跨平台运行。可选的 Windows C# 桥接程序（`garex-bridge.exe`、`GameRes.dll`、`ArcFormats.dll`、`Formats.dat`）**未随 PyPI 包分发**；如需其余桥接格式，请参阅 [docs/BUILDING.md](docs/BUILDING.md) 在本地构建。

---

## 快速开始

### 命令行 (CLI)

```bash
# 列出封包内的文件
garex list game.xp3

# 面向自动化与翻译工具的 JSON 输出
garex probe game.xp3 --json
garex list game.xp3 --json
garex formats --backend native --json

# 解包到指定目录
garex extract game.xp3 -o ./unpacked/

# 解包时自动将图片/音频转换为 PNG/WAV（Windows 桥接）
garex extract game.pck --convert -o ./unpacked/

# 创建 / 重打包封包
garex create patch.xp3 ./modded_files/ --format XP3
```

### Python API

```python
import garex

with garex.open_archive("game.xp3") as arc:
    print(f"Format: {arc.format} | Files: {len(arc)}")
    data = arc.read("scripts/scene01.ks")  # 直接读取到内存，无临时文件
    arc.extract_all("./output_folder/")

# 安全重打包（副本修改 + SHA-256 校验 + 原子替换）
garex.replace_entries(
    "game.xp3",
    "game_patched.xp3",
    {"scripts/scene01.ks": "modded/scene01.ks"},
    verify=True,
)
```

---

## 纯 Python 移植进度

基于 [`docs/FORMAT_TRACKER.md`](docs/FORMAT_TRACKER.md) 的实时统计：

| 类别 | 总计 | 原生（纯 Python） | 剩余桥接 | 进度 |
| :--- | :---: | :---: | :---: | :---: |
| **封包容器** | **466** | **122** *（122 个处理器）* | **344** | **26.2%** |
| **图像解码** | **293** | **65** *（标准库 PNG 输出）* | **228** | **22.2%** |
| **音频解码** | **63** | **12** *（Ogg/WAV 解封装）* | **51** | **19.0%** |
| **脚本解析** | **9** | **9** *（100% 完成！）* | **0** | **100.0%** |
| **总计** | **831** | **208** | **623** | **25.0%** |

> 代表性原生引擎：Ren'Py (`RPA`)、KiriKiri (`XP3`)、CatSystem2 (`INT`)、NScripter (`SAR`/`NSA`)、YU-RIS (`YPF`)、AliceSoft (`ALD`/`AFA`)、CIRCUS (`PCK`)、Majiro、BGI/Ethornell、Will Co./AdvHD (`ARC/Will`、`ARC/WillV2`)、LiveMaker (`DAT/vf`)、QLIE (`PACK/QLIE`)、SiglusEngine (`SIGLUS/PCK`)、Eushully (`ALF`)、Nitro+/MAGES. 及 **90+ 个更多封包处理器**。完整列表见 [`docs/ENGINE_STATUS.md`](docs/ENGINE_STATUS.md) 与 [`docs/FORMAT_TRACKER.md`](docs/FORMAT_TRACKER.md)。

---

## 致谢与许可证

- **主维护者**：**[TakoYune](https://github.com/TakoYune)**
- **项目渊源**：**[morkt](https://github.com/morkt)** — **[GARbro](https://github.com/morkt/GARbro)** 原作者（MIT 许可证）
- **许可证**：**[MIT License](LICENSE)**
