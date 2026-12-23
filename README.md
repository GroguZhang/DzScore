<div align="center">

# 🎼 audio2mscz-v2

**本地离线音频 → 多轨 MIDI & MuseScore 4 专业总谱工作流**

[![Platform](https://img.shields.io/badge/Platform-Windows%2011%20%7C%20CUDA-0078D4?style=flat-square&logo=windows)](https://github.com/GroguZhang/audio2mscz-v2)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![MuseScore](https://img.shields.io/badge/MuseScore-4.x%20Headless-1A73E8?style=flat-square)](https://musescore.org/)
[![Offline](https://img.shields.io/badge/Mode-100%25%20Offline%20Capable-2EA44F?style=flat-square)](https://github.com/GroguZhang/audio2mscz-v2)
[![Version](https://img.shields.io/badge/Release-v2.1-6F42C1?style=flat-square)](https://github.com/GroguZhang/audio2mscz-v2)

*输入 `.wav` / `.mp3` / `.flac`，零弹窗、可断点续跑地自动输出 **`.mscz` / `.musicxml` / `.mid` / `_daw.mid` / `.pdf` / 分谱 PDF** 与结构化 `run_report.json`。*

</div>

> **仓库说明**：仅包含代码、配置、部署脚本与文档；**不包含**模型权重（`.ckpt`/`.th`）、虚拟环境（`.venv`）、音频素材和生成谱面。

---

## ✨ 架构与流程图

```mermaid
flowchart LR
    A["输入音频 (.wav / .mp3 / .flac)"] --> R{"选择路线"}

    R -->|"Route 1 (默认)"| M1["MuScriptor-large 直转多轨"]
    R -->|"Route 2 (复杂混音)"| T["beat_this 全局节拍图"]
    T --> S["RoFormer + HTDemucs-6s 两阶段分轨"]
    S --> M2["单次加载批量 MuScriptor / Transkun V2"]

    M1 --> C["audio_guided_clean.py\n60ms RMS 力度重建 + 鬼音清洗 + 人声频谱核验"]
    M2 --> C

    C --> D["<Title>_daw.mid\n(保留原演奏微时差 / Swing)"]
    C --> SM["<Title>.mid\n(制谱对齐量化版)"]

    SM --> X["MuseScore 4 无弹窗导入 → MusicXML"]
    X --> P["polish_score_generic.py\n调号/和弦 · 单一速度记号 · 锁谱号 · 35乐器动态 · 标题/作者"]
    P --> O["成品导出\n.mscz / .musicxml / .pdf / parts_pdf/"]
    O --> Q["audit_midi.py\nMIDI + MusicXML + WAV偏移质检"]
    Q --> J["run_report.json"]
```

---

## 🚀 核心特性（v2.1）

| 模块 | 能力亮点 |
| :--- | :--- |
| **统一 CLI 入口** | `scripts/cli.py` 摆脱 PowerShell 执行策略限制，支持 `--profile`、`--resume`（SHA-256 幂等断点续跑）、`--json-events`（NDJSON 实时进度流） |
| **节奏与速度洁净度** | `--tempo-mode auto\|fixed\|map`：默认 `auto`/`fixed` 仅在首页保留**单一速度标记**（杜绝满屏速度变更），`map` 模式保留完整速度轴 |
| **双轨 MIDI 出口** | 同步导出制谱用 `.mid` 与保留原演奏微时差 / Swing 律动的 `_daw.mid`（同一批清洗后音符） |
| **原音频引导清洗** | 60ms RMS 能量重建真实力度、±4s 局部 Top-10% + 全局 -20dB 双门限去鬼音、人声 $f_0..4f_0$ 谐波频谱核验、±600ms 宽窗 WAV–MIDI 偏移诊断 |
| **零依赖乐理润色** | 纯 NumPy Krumhansl-Kessler 自动调号检测、移调乐器升降号重拼、Viterbi `<harmony>` 和弦标记、35 类乐器 `<dynamics>` 分层、钢琴/电钢谱号锁定与 `<part-name>` 去重 |
| **MuseScore 4 稳定驱动** | 自动探测本机安装路径、`CREATE_NO_WINDOW` 无弹窗、Qt 环境隔离、120s 超时防挂死、魔数校验、A4 自动排版与分谱 PDF 导出 |
| **Route 2 单次加载提速** | `batch_muscriptor_stems.py` 单进程仅加载 1 次 `MuScriptor-large` 转录全部活跃分轨，避免重复重载 5.5GB 权重 |

---

## 📊 实测参考（本地全离线 Route 1，v2.1）

| 作品 | 风格 / 编制 | 耗时 | 调号 / BPM | 和弦数 | 中途换谱号 | Audit |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| *Lazy Afternoon Jazz* | Cool Jazz（鼓 / 钢 / 贝斯 / 人声） | `110.1s` | Bb major / `160` | `84` | `0` | ✅ PASS |
| *Shell, the Quiet Guardian* | 新古典室内乐（钢琴 / 大提琴） | `86.4s` | G major / `163` | — | `0` | ✅ PASS |
| *Autumn Stroll* | Fusion Jazz（鼓 / 贝斯 / 电吉他 / 萨克斯 / 电钢） | `385.7s` | G minor / `118` | `95` | `0` | ✅ PASS |

> 注：复杂爵士/放克融合乐曲的 `_daw.mid` 保留了最自然的 Swing / 微时差听感，可直接用 **MuseScore 4** 或任意 DAW 试听。

---

## 📦 输出目录结构

```text
output/<Project>/
├── <Title>.mscz              # MuseScore 4 可编辑总谱（含标题/副标题/作者/排版）
├── <Title>.musicxml          # 清洗润色后的标准 MusicXML
├── <Title>.mid               # 制谱量化版 MIDI
├── <Title>_daw.mid           # 原演奏微时差 / Swing 律动版 MIDI
├── <Title>.pdf               # A4 总谱 PDF
├── run_report.json           # 结构化耗时、音符/力度/和弦/偏移统计与 Audit 结果
├── parts_pdf/                # 各声部分谱 PDF（启用 --keep-parts-pdf 时生成）
├── _logs/                    # 运行日志（不污染仓库目录）
└── _work/                    # 中间文件（可加 --clean-work 自动清理）
```

---

## ⚡ 快速开始

### 1. 环境部署（新电脑）

```powershell
git clone https://github.com/GroguZhang/audio2mscz-v2.git
cd audio2mscz-v2
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

- 仅跑 Route 1（暂不下载 1.8 GB 分轨模型）：`powershell -ExecutionPolicy Bypass -File .\setup.ps1 -SkipModels`
- 离线 / 弱网环境跳过预热：`powershell -ExecutionPolicy Bypass -File .\setup.ps1 -SkipMuScriptor`

### 2. 预设 Profile 一览

| Profile | 路线 | 默认乐器白名单 | 和弦标记 | 适用场景 |
| :--- | :---: | :--- | :---: | :--- |
| `chamber` | `route1` | `acoustic_piano,cello` | 关闭 | 钢琴/弦乐二重奏、独奏 |
| `jazz` | `route1` | `electric_piano,electric_bass,soprano_and_alto_sax,drums` | 开启 | 爵士三重/四重奏 |
| `leadsheet` | `route1` | `voice,acoustic_piano,electric_bass` | 开启 | 弹唱/主旋律谱 |
| `pop` | `route2` | 两阶段分轨自动路由 | 开启 | 复杂流行/摇滚多轨混音 |

### 3. 常用命令

```powershell
# 示例 A：Fusion Jazz 完整五声部制谱（单一速度记号 + 和弦 + DAW MIDI + 分谱 PDF）
.\.venv\Scripts\python.exe .\scripts\cli.py `
  --route route1 `
  --input ".\input\song.mp3" `
  --output-dir ".\output\Song_R1" `
  --title "Autumn Stroll" `
  --subtitle "Fusion Jazz · Sax / Piano / Electric Guitar / Bass / Drums" `
  --composer "DoctorZhang" `
  --instruments "electric_piano,clean_electric_guitar,electric_bass,soprano_and_alto_sax,drums" `
  --tempo-mode auto `
  --fill-gaps 0.25 `
  --polish-level playable `
  --audio-guided-clean `
  --add-chords `
  --export-daw-midi `
  --keep-parts-pdf

# 示例 B：使用预设 Profile + SHA-256 断点续跑
.\.venv\Scripts\python.exe .\scripts\cli.py `
  --profile jazz `
  --input ".\input\song.mp3" `
  --output-dir ".\output\Song_Jazz" `
  --keep-parts-pdf `
  --resume

# 示例 C：仅做环境检查（不启动 GPU）
.\.venv\Scripts\python.exe .\scripts\cli.py --input ".\input\song.mp3" --dry-run
```

### 4. WorkBuddy / Agent 调度

直接传 `--json-events` 即可获得 NDJSON 实时进度事件流，配合 `--resume` 实现幂等重跑：

```powershell
.\.venv\Scripts\python.exe .\scripts\cli.py `
  --route route1 `
  --input "<音频路径>" `
  --output-dir "<输出目录>" `
  --title "<曲名>" `
  --composer "DoctorZhang" `
  --tempo-mode auto `
  --audio-guided-clean `
  --add-chords `
  --export-daw-midi `
  --keep-parts-pdf `
  --json-events
```

### 5. 独立质检门禁

```powershell
.\.venv\Scripts\python.exe .\scripts\audit_midi.py `
  ".\output\Song_R1\Song Title.mid" `
  --xml ".\output\Song_R1\Song Title.musicxml" `
  --audio ".\input\song.mp3"
```

### 6. 兼容旧版 PowerShell 入口

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\run_audio2mscz_v2.ps1 `
  -Route route1 `
  -InputFile ".\input\song.mp3" `
  -OutputDir ".\output\Song_R1" `
  -Title "Song Title" `
  -Instruments "acoustic_piano,electric_bass,soprano_and_alto_sax,drums" `
  -TempoMode auto `
  -AudioGuidedClean `
  -AddChords
```

---

## 🗂️ 脚本索引

| 脚本 | 职责 |
| :--- | :--- |
| `scripts/cli.py` | **统一主控 CLI**（Route 1/2、Profile、断点续跑、`run_report.json`、NDJSON 事件） |
| `scripts/run_audio2mscz_v2.ps1` | PowerShell 薄壳入口（兼容旧参数，透传至 `cli.py`） |
| `scripts/musescore_runner.py` | MuseScore 4 自动探测、无弹窗隔离、防改写 `-M` 导入与分谱 PDF 导出 |
| `scripts/harmony_and_key.py` | 自动调号检测、移调乐器升降号重拼与 Viterbi `<harmony>` 和弦标记 |
| `scripts/audio_guided_clean.py` | 60ms RMS 力度重建、±4s 去鬼音、人声谐波核验与 Score/DAW 双轨 MIDI |
| `scripts/batch_muscriptor_stems.py` | Route 2 单次加载 `MuScriptor-large` 批量转录活跃分轨 |
| `scripts/extract_tempo_map.py` | `beat_this` 全局节拍图（坏拍修复 + 回归 + 9 拍平滑 + 稳速判定） |
| `scripts/separate_stems.py` | 两阶段混合分轨（`MelBand RoFormer` + `HTDemucs-6s`） |
| `scripts/align_and_merge.py` | 多轨 MIDI 对齐小节线简化可逆时间轴与双导出 |
| `scripts/polish_score_generic.py` | 统一 MusicXML 润色（35 乐器动态、锁谱号、单一速度记号、标题/作者、去重） |
| `scripts/audit_midi.py` | MIDI + MusicXML + WAV–MIDI ±600ms 偏移自动化 QA 门禁 |
