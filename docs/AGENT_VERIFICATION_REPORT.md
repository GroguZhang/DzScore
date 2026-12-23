# DzScore 跨 Agent 平台全离线复现验证报告

> **核心结论**：**Agent 平台本身并不重要。**  
> DzScore 的核心是一套标准的本地 Python CLI（`scripts/cli.py`），内置环境自检、NDJSON 实时进度流（`--json-events`）与 SHA-256 幂等断点续跑（`--resume`）。只要某个 Agent 能执行本地命令（如 **Google Antigravity**、**WorkBuddy**、**Claude Code**、**Cursor**、**Codex** 或任意自动化脚本），都可以**零代码改动**地完整复现整条离线制谱流水线。

---

## 一、验证概况

- **验证日期**：2026-12-23
- **构建与开发侧**：Google Antigravity（Gemini 模型辅助设计与联调）
- **独立复现侧**：WorkBuddy 桌面助理（零代码改动、不下载任何模型、100% 本地缓存离线执行）
- **测试曲目**：*Autumn Stroll* — Fusion Jazz 五重奏（鼓 / 电贝斯 / 电吉他 / 高音萨克斯 / 电钢琴，4.8 MB MP3）
- **验证结果**：✅ **`status = succeeded`** · **`audit = pass`**（`fails = []`，`warnings = []`）

执行命令：

```powershell
.\.venv\Scripts\python.exe .\scripts\cli.py `
  --route route1 `
  --input ".\examples\autumn_stroll\Autumn_Stroll_original.mp3" `
  --output-dir ".\output\Autumn_Stroll_Agent_Verify" `
  --title "Autumn Stroll" `
  --subtitle "Fusion Jazz · Sax / Piano / Electric Guitar / Bass / Drums" `
  --instruments "electric_piano,clean_electric_guitar,electric_bass,soprano_and_alto_sax,drums" `
  --tempo-mode auto --fill-gaps 0.25 --polish-level playable `
  --audio-guided-clean --add-chords --export-daw-midi --keep-parts-pdf --json-events
```

---

## 二、阶段耗时明细（单次成功净耗时 `410.88s`）

| 阶段 | 耗时 (s) | 占比 |
| :--- | ---: | ---: |
| `muscriptor_route1`（`MuScriptor-large` 五轨转录） | 395.39 | 96.2% |
| `clean_midi`（音频引导力度重建 + 鬼音清洗 + DAW MIDI） | 1.55 | 0.4% |
| `musescore_mid_to_xml` | 2.06 | 0.5% |
| `polish_musicxml`（调号 / 和弦 / 锁谱号 / 力度 / 标题） | 0.62 | 0.2% |
| `musescore_xml_to_mscx` | 2.84 | 0.7% |
| `musescore_mscx_to_mscz` | 2.03 | 0.5% |
| `musescore_mscz_to_pdf` | 1.94 | 0.5% |
| `musescore_part_pdfs`（5 份独立分谱 PDF） | 3.89 | 0.9% |
| `audit_qa` | 0.47 | 0.1% |
| **Total** | **410.88** | **100%** |

> 整个后处理、乐理润色、MuseScore 4 排版导出（含 5 份分谱）与自动化质检合计仅 **15.5 秒**（占 3.8%），96.2% 耗时在 GPU 推理本身。

---

## 三、乐理与结构质检结果

### 1. 速度、调性与和弦

| 指标 | 实测结果 |
| :--- | :--- |
| **BPM** | `118`（audit median `117.99`） |
| **拍号 / 分辨率** | `4/4` / `480 ticks per beat` |
| **调号** | `G minor`（`detected = applied = G minor`, `fifths = -2`） |
| **速度记号** | `sound_tempo_events = 1`（首页仅保留 1 个干净速度记号） |
| **和弦标记** | `95` 个（前 10 个：`Gm7 → Ab7 → Cm7 → Dm7/F → G7 → Cm7 → D7 → Gm7/F → Ebmaj7/Bb → Dm7/F`） |
| **中途换谱号** | **`0`**（润色阶段自动消除 34 处谱号抖动、510 处多余换行） |
| **重名声部** | **`0`**（5 声部全部自动规范命名） |
| **音频偏移诊断** | `-186 ms`（`confidence = 1.05`，搜索窗 `±600 ms`，`onsets = 7541`） |

### 2. 五声部逐轨审计（`audit.tracks`）

| 声部 | 通道 / Program | 音符数 | 复音率 | 最大复音 | 力度区间（均值 ± std） | 音域（p5–p95） |
| :--- | :--- | ---: | ---: | ---: | :--- | :--- |
| **Drum Kit** | ch9 / 0 | 1,593 | 0.0% | 3 | 34–70 (`55.3 ± 12.2`) | B1–A3 (`C2–A#2`) |
| **5-str. Electric Bass** | ch0 / 33 | 806 | 0.0% | 1 | 46–90 (`69.4 ± 12.5`) | D1–D#3 (`G1–A2`) |
| **Electric Guitar** | ch1 / 26 | 3,033 | 72.9% | 6 | 40–88 (`69.4 ± 14.8`) | F2–F6 (`C3–D5`) |
| **Soprano Saxophone** | ch2 / 64 | 460 | 0.0% | 1 | 68–106 (`86.2 ± 10.7`) | F3–C6 (`G3–F5`) |
| **Electric Piano** | ch3 / 2 | 1,649 | 75.1% | 8 | 56–100 (`80.3 ± 12.3`) | F2–A6 (`D3–F5`) |

> 贝斯与高音萨克斯复音率均为 **`0.0%`**（纯单音可读），原音频 RMS 力度重建后 5 个声部呈现出自然动态起伏（std `10.7–14.8`）。

---

## 四、实测暴露的 Agent 精简 PATH 问题与已落地修复

在 WorkBuddy 首次调用时，其子进程 Shell 使用了精简版 `PATH`，导致两次前期失败：
1. 首次运行未找到 `~/.local/bin` 下的 `uvx.exe`；
2. 第二次补上 `uvx` 后跑完 402 秒转录，才在清洗阶段发现 WinGet 安装的 `ffmpeg` 不在精简 `PATH` 里。

**该实测反馈已直接反哺进 `scripts/cli.py`（已合入主分支）**：
- 启动阶段（GPU 推理之前，<1 秒）自动执行 **`uvx` / `ffmpeg` / `MuseScore 4` 全量 preflight 自检**；
- 内置常见安装路径自动探测（`UVX_PATH` / `FFMPEG_PATH` 环境变量、`~/.local/bin`、`~/.cargo/bin`、WinGet `Gyan.FFmpeg`、Scoop、Chocolatey），并自动将探测到的目录注入子进程 `PATH`；
- 即使在高度精简的 Agent 沙箱 Shell 中，也能开箱即跑，或在缺少依赖时 1 秒内给出明确报错路径，不再浪费 GPU 算力。
