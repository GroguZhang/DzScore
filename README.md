<div align="center">

# 🎼 DzScore

**本地离线音频 → 多轨 MIDI & MuseScore 4 专业总谱工作流**  
<sub>`Local Offline Audio to MuseScore 4 & Multi-Track MIDI` · 简体中文 | <a href="README_EN.md">English</a></sub>

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=flat-square)](LICENSE)
[![Platform](https://img.shields.io/badge/Platform-Windows%2011%20%7C%20CUDA-0078D4?style=flat-square&logo=windows)](https://github.com/GroguZhang/DzScore)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![MuseScore](https://img.shields.io/badge/MuseScore-4.x%20Headless-1A73E8?style=flat-square)](https://musescore.org/)
[![Offline](https://img.shields.io/badge/Mode-100%25%20Offline%20Capable-2EA44F?style=flat-square)](https://github.com/GroguZhang/DzScore)
[![Release](https://img.shields.io/badge/Release-v2.1.0-6F42C1?style=flat-square)](https://github.com/GroguZhang/DzScore/releases)

*告别满屏 16 分碎音符、每小节乱变速度、中途乱换谱号、力度恒定 `100` 的机械扒谱。*  
*输入 `.wav` / `.mp3` / `.flac`，零弹窗、可断点续跑地自动输出 **`.mscz` / `.musicxml` / `.mid` / `_daw.mid` / `.pdf` / 分谱 PDF** 与结构化 `run_report.json`。*

</div>

> **仓库声明**：本仓库仅包含编排代码、配置、部署脚本与作者本人在 **Suno 付费计划**期间生成的原创演示样本；**不包含**任何第三方模型权重（`.ckpt`/`.th`）、虚拟环境（`.venv`）或受版权保护的第三方音频与谱面。

---

## 🎨 效果展示（全离线 Route 1，零人工修谱）

以下两首示例的源音频均为作者本人在 **Suno 付费计划**期间生成的原创作品，经 **DzScore v2.1** 全离线流程自动生成。已同时提供**原曲 MP3** 与**原律动 `_daw.mid`** 供下载对比（MIDI 可直接用 MuseScore 4 或任意 DAW 试听）。

### 1. *Shell, the Quiet Guardian* — 新古典室内乐（钢琴 + 大提琴）

- **耗时**：`86.4s` ｜ **调号 / 速度**：G major / `♩ = 162`（单一速度记号）｜ **中途换谱号**：`0` ｜ **Audit**：✅ PASS
- **听感与谱面**：音符时值极干净（仅四分/八分/二分/全音符，零 16 分碎音符），大提琴声部流畅可读。
- **对比试听**：[▶ MuseScore.com 在线滚动播放](https://musescore.com/user/118548524/scores/42655704) ｜ [原曲 MP3](examples/shell_the_quiet_guardian/Shell_the_Quiet_Guardian_original.mp3) ｜ [原律动 _daw.mid](examples/shell_the_quiet_guardian/Shell_the_Quiet_Guardian_daw.mid)

<p align="center">
  <img src="examples/shell_the_quiet_guardian/preview_page1.png" alt="Shell, the Quiet Guardian - Page 1" width="760">
</p>

### 2. *Autumn Stroll* — Fusion Jazz 五重奏（鼓 / 电贝斯 / 电吉他 / 高音萨克斯 / 电钢琴）

- **耗时**：`385.7s` ｜ **调号 / 速度**：G minor / `♩ = 118`（单一速度记号，原曲提示 120 BPM）｜ **和弦**：`95` 个 ｜ **中途换谱号**：`0` ｜ **Audit**：✅ PASS
- **听感与谱面**：5 个声部全部检出且乐器名无重复，萨克斯 / 电吉他 / 电贝斯 / 电钢律动层次清晰，`_daw.mid` 保留了最自然的 Swing / 微时差听感。
- **对比试听**：[▶ MuseScore.com 在线滚动播放](https://musescore.com/user/118548524/scores/42655728) ｜ [原曲 MP3](examples/autumn_stroll/Autumn_Stroll_original.mp3) ｜ [原律动 _daw.mid](examples/autumn_stroll/Autumn_Stroll_daw.mid)

<p align="center">
  <img src="examples/autumn_stroll/preview_page1.png" alt="Autumn Stroll - Page 1" width="760">
</p>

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

> **💡 为什么默认推荐不分轨直转（Route 1）？**  
> 横向实测表明：对室内乐、爵士或含管弦乐的曲目，盲目先用 6 轨分轨模型切分再逐轨转录，会把混响与泛音抹进 `other`/`guitar` 轨，反而让独奏乐器被强行扒成 12+ 声部的不可演奏和弦（脏 5–8 倍）。**Route 1 在全混音上下文中配合乐器白名单直转，独奏声部串音极低且速度快 2–4 倍**；仅在标准流行 6 轨厚混音或需要极细腻钢琴动态（Transkun V2）时再切换 **Route 2**。详见 [扩展实测对比报告](docs/BENCHMARK_REPORT.md) 与 [生态调研笔记](docs/RESEARCH_NOTES.md)。

---

## 🚀 核心特性（v2.1）

| 模块 | 能力亮点 |
| :--- | :--- |
| **统一 CLI 入口** | `scripts/cli.py` 摆脱 PowerShell 执行策略限制，支持 `--profile`、`--resume`（SHA-256 幂等断点续跑）、`--json-events`（NDJSON 实时进度流） |
| **节奏与速度洁净度** | `--tempo-mode auto\|fixed\|map`：默认 `auto`/`fixed` 仅在首页保留**单一速度标记**（杜绝满屏速度变更），`map` 模式保留完整速度轴 |
| **双轨 MIDI 出口** | 同步导出制谱用 `.mid` 与保留原演奏微时差 / Swing 律动的 `_daw.mid`（同一批清洗后音符） |
| **原音频引导清洗** | 60ms RMS 能量重建真实力度、±4s 局部 Top-10% + 全局 -20dB 双门限去鬼音、人声 `f0–4f0` 谐波频谱核验、±600ms 宽窗 WAV–MIDI 偏移诊断 |
| **零依赖乐理润色** | 纯 NumPy Krumhansl-Kessler 自动调号检测、移调乐器升降号重拼、Viterbi `<harmony>` 和弦标记、35 类乐器 `<dynamics>` 分层、钢琴/电钢谱号锁定与 `<part-name>` 去重 |
| **MuseScore 4 稳定驱动** | 自动探测本机安装路径、`CREATE_NO_WINDOW` 无弹窗、Qt 环境隔离、120s 超时防挂死、魔数校验、A4 自动排版与分谱 PDF 导出 |
| **Route 2 单次加载提速** | `batch_muscriptor_stems.py` 单进程仅加载 1 次 `MuScriptor-large` 转录全部活跃分轨，避免重复重载 5.5GB 权重 |

---

## 📊 实测参考（本地全离线 Route 1，v2.1）

| 作品 | 风格 / 编制 | 耗时 | 调号 / BPM | 和弦数 | 中途换谱号 | Audit |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| *Lazy Afternoon Jazz* | Cool Jazz（鼓 / 钢 / 贝斯 / 人声） | `110.1s` | Bb major / `160` | `84` | `0` | ✅ PASS |
| *Shell, the Quiet Guardian* | 新古典室内乐（钢琴 / 大提琴） | `86.4s` | G major / `162` | — | `0` | ✅ PASS |
| *Autumn Stroll* | Fusion Jazz（鼓 / 贝斯 / 电吉他 / 萨克斯 / 电钢） | `385.7s` | G minor / `118` | `95` | `0` | ✅ PASS |

---

## 💻 硬件与前置要求

| 项目 | 建议配置 |
| :--- | :--- |
| **操作系统** | Windows 11（PowerShell 5.1 / 7+） |
| **显卡（GPU）** | NVIDIA GPU + CUDA 12.8（**8 GB+ 显存理论上可运行**，`bfloat16` 推理峰值约 6–8 GB；作者本地仅在 **12 GB 显存 / RTX 4070** 上完成全量实测，欢迎 8 GB / 6 GB 用户提 Issue 反馈实测情况；CPU 可运行但较慢） |
| **磁盘空间** | 至少预留 **15 GB** 可用空间（用于 `.venv` 与首次下载的模型权重缓存） |
| **必备工具** | [uv](https://docs.astral.sh/uv/)、[FFmpeg](https://ffmpeg.org/)（`winget install Gyan.FFmpeg`）、[MuseScore 4](https://musescore.org/)（建议 `4.7.6+`） |

---

## ⚡ 5 分钟快速开始

### 0. 非开发者一键路径（Windows）

1. **下载仓库**：`git clone https://github.com/GroguZhang/DzScore.git`（或点右上角 `Code → Download ZIP` 解压）。
2. **双击 `setup.bat`**：自动检测 GPU / `uv` / `ffmpeg` / MuseScore 4、创建 `.venv`、下载模型缓存并运行 1 秒自检。
3. **拖拽音频出谱**：直接把 `.mp3 / .wav / .flac` 拖到 **`transcribe_drop.bat`** 图标上，按提示选 `1–4`（`chamber / jazz / leadsheet / pop`），回车即跑。
4. **拿成品**：完成后会自动打开输出目录（含 `.mscz` / `.musicxml` / `.mid` / `_daw.mid` / 总谱与分谱 `.pdf`）。

> 遇到环境或显存问题？先看 [常见问题 FAQ](docs/FAQ.md)；如果你用的是 **8 GB / 6 GB 显卡、macOS 或 Linux**（作者暂无对应设备），非常欢迎到 [Discussions](https://github.com/GroguZhang/DzScore/discussions) 或用 [兼容性反馈模板](https://github.com/GroguZhang/DzScore/issues/new?template=compatibility_feedback.yml) 留下实测结果！

### 1. 命令行环境部署

```powershell
git clone https://github.com/GroguZhang/DzScore.git
cd DzScore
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
  --composer "Your Name" `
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

### 4. 任意 Agent 平台调度（平台无关）

**Agent 平台并不重要**——DzScore 的核心是一套标准的本地 CLI，内置 `uvx` / `ffmpeg` / `MuseScore 4` 启动前自检与自动路径补全（即使在精简 `PATH` 的 Agent 沙箱 Shell 下也能稳定运行）。无论是 **Google Antigravity**、**WorkBuddy**、**Claude Code**、**Cursor**、**Codex** 还是你自己的自动化脚本，直接调用统一入口并传 `--json-events` 即可获得 NDJSON 实时进度流，配合 `--resume` 实现幂等重跑：

```powershell
.\.venv\Scripts\python.exe .\scripts\cli.py `
  --route route1 `
  --input "<音频路径>" `
  --output-dir "<输出目录>" `
  --title "<曲名>" `
  --tempo-mode auto `
  --audio-guided-clean `
  --add-chords `
  --export-daw-midi `
  --keep-parts-pdf `
  --json-events
```

> ✅ 已完成跨 Agent 平台零代码改动实测复现（Antigravity 构建 → WorkBuddy 全离线一次跑通五声部总谱 + 5 份分谱 PDF，`audit = pass`），完整耗时与逐轨审计数据见 [跨 Agent 平台全离线复现验证报告](docs/AGENT_VERIFICATION_REPORT.md)。

### 5. 独立质检与旧版兼容

```powershell
# 独立 QA 门禁
.\.venv\Scripts\python.exe .\scripts\audit_midi.py `
  ".\output\Song_R1\Song Title.mid" `
  --xml ".\output\Song_R1\Song Title.musicxml" `
  --audio ".\input\song.mp3"

# 兼容旧版 PowerShell 入口
powershell -ExecutionPolicy Bypass -File .\scripts\run_audio2mscz_v2.ps1 `
  -Route route1 -InputFile ".\input\song.mp3" -OutputDir ".\output\Song_R1" `
  -Title "Song Title" -Instruments "acoustic_piano,electric_bass,soprano_and_alto_sax,drums" `
  -TempoMode auto -AudioGuidedClean -AddChords
```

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

---

## 🤖 跨 Agent 平台兼容性

- 本工作流的设计、编码与多轮离线实测主要在 **Google Antigravity** 中使用 **Gemini** 系列模型完成，并已在 **WorkBuddy** 等独立 Agent 平台上**零代码改动全离线跑通**（详见 [跨 Agent 平台复现验证报告](docs/AGENT_VERIFICATION_REPORT.md)）。
- 只要你的 Agent 工具能执行本地命令（Antigravity / WorkBuddy / Claude Code / Cursor / Codex 等），均可直接通过 `scripts/cli.py --json-events` 无缝编排和批处理；也支持环境变量 `UVX_PATH` / `FFMPEG_PATH` / `MUSCRIPTOR_MUSESCORE` 显式覆盖工具路径。

---

## ⚠️ 已知局限与欢迎贡献（PR / Issue）

这是一个持续演进的个人开源工作流，**非常欢迎各位音乐人、音频开发者和 Agent 玩家一起提 Issue / PR 完善**！当前已知可继续优化的方向：

1. **鼓组 128 分音符间距（实验修复已验证）**：极短的鼓 MIDI 音符在 MuseScore 里会渲染成密集的 128 分休止符，鼓多的总谱页数膨胀。我们已验证一个实验性替代后端 [BloodScore](https://bloodscore.org)（`bscore`，无 Qt 的 MuseScore 4 原生移植版，CLI flags 与 MuseScore 相同：`-o / -M / -P / -j`）：在《Autumn Stroll》示例、相同 `-M` MidiOptions 下，发声音符数与 MuseScore 4 完全对齐（鼓 1,593 / 贝斯 823 / 萨克斯 480），鼓休止符从 5,459 个降到 295 个（零 32/64/128 分音符与休止符），总谱 PDF 从 53 页降到 25 页；三步 CLI（`mid -> musicxml -> mscz -> pdf`）总耗时 245 ms 对 5,660 ms（快约 23 倍），现有 runner 零改动直接接受 `bscore.exe`。BloodScore 的 Windows 版仍在 preview 阶段，**尚未正式集成**——计划等其脱离 preview 后作为可选快速后端提供。其他声部仍有小的发声音符数差异（如《Shell》钢琴 1,153 对 1,191），推测是 `-M` 下连音/量化处理不同。
2. **钢琴跨谱表下加线**：锁定上下谱表谱号（G2 / F4）消除了中途换谱号，但部分低音区音符仍可能滞留在高音谱表下方形成多条下加线（后续可做基于音高与手跨度的自动分谱重分配）。
3. **跨平台支持**：目前主脚本针对 Windows 11 + NVIDIA CUDA 优化，欢迎贡献 macOS (MPS) / Linux 支持。
4. **MuseScore 4.7.5 CLI 竞态**：Windows 上 `4.7.5` 存在已知偶发退出竞态（上游 #34445，建议升级至 `4.7.6+`）。

---

## 🙏 第三方开源模型、工具与致谢

本项目只是**编排与后处理工作流**，不分发也不重新授权任何第三方模型权重。所有上游项目及模型均归其原作者所有，使用者需自行遵守各自协议：

| 组件 | 用途 | 说明 |
| :--- | :--- | :--- |
| **[MuScriptor](https://github.com/muscriptor/muscriptor)** ([`MuScriptor-large`](https://huggingface.co/MuScriptor/muscriptor-large)) | 多乐器音频转录（AMT） | Route 1 / Route 2 核心转录模型（权重遵循 CC BY-NC 4.0） |
| **[Transkun V2](https://github.com/Yujia-Yan/Transkun)** | 钢琴分轨高精度转录 | Route 2 钢琴轨专用 |
| **[beat_this](https://github.com/CPJKU/beat_this)** | 全局节拍与强拍检测 | Route 2 节奏轴建模 |
| **[MelBand RoFormer](https://github.com/ZFTurbo/Music-Source-Separation-Training)** | 人声 / 伴奏分离 | Route 2 第一阶段分轨 |
| **[HTDemucs-6s](https://github.com/facebookresearch/demucs)** | 鼓 / 贝斯 / 吉他 / 钢琴 / 其他 6 轨分离 | Route 2 第二阶段分轨 |
| **[MuseScore 4](https://musescore.org/)** | MIDI/MusicXML 转换、排版与 PDF 导出 | GPL-3.0 外部桌面程序，通过 CLI 调用，不打包进本仓库 |
| **[mido](https://github.com/mido/mido) / NumPy / PyTorch** | MIDI 解析、信号处理与推理运行时 | Python 基础依赖 |
| **示例音频说明** | `examples/` 中两首样本的源音频 | 由作者本人在 **Suno 付费计划**期间生成的原创作品，附带原曲 MP3、首页谱面截图与 `_daw.mid` 供对比 |

---

## 📄 License

本项目自身代码与文档采用 [MIT License](LICENSE) 开源。
