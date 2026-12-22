# audio2mscz_v2 — 本地音频转多轨乐谱工作流（MuseScore 4 四件套 + WorkBuddy 批处理引擎）

一套在 Windows + NVIDIA GPU 上可复现、可离线运行、零弹窗的音频扒谱与专业制谱工作流。  
输入任意 `.wav` / `.mp3` / `.flac`，自动输出可编辑总谱四件套：**`.mscz` / `.musicxml` / `.mid` / `.pdf`**（可选导出分谱 PDF 与 DAW 原律动双版 MIDI），并内置自动调号/和弦标记、原音频实测力度清洗、自动化可演奏性质检与结构化 `run_report.json`。

> 本仓库仅包含代码、配置、部署脚本与实测报告；**不包含**模型权重（`.ckpt`/`.th`）、虚拟环境（`.venv`）、音频素材和生成谱面。

---

## 一、核心升级亮点（v2.1 — 零新增依赖）

1. **统一 Python CLI 入口（`scripts/cli.py`）**：摆脱 PowerShell 执行策略限制，支持 `--profile chamber|jazz|leadsheet|pop`、`--resume`（SHA-256 指纹幂等断点续跑）、`--json-events`（NDJSON 实时进度流）与原子写入 `<OutputDir>/run_report.json`，直接适配 **WorkBuddy / Agent 调度**。
2. **节拍与速度轴彻底对齐**：修复 Route 1 强写 `--tempo-map` 后又在 XML 抹平的矛盾（默认 `--tempo-mode auto` 沿用 MuScriptor 稳速检测，支持 `auto|fixed|map` 并透传 `--grid`、`--quantize-strength`、`--trim-leading-bars`、`--bpm`、`--beats-per-bar`、`--first-downbeat`）；Route 2 升级为坏拍修复 + 最小二乘回归 + 9 拍二次平滑 + 小节线简化可逆时间轴。
3. **MuseScore 4 无弹窗稳定调用（`scripts/musescore_runner.py`）**：自动探测 MuseScore 4（无需硬编码 `Z:\`）、Windows `CREATE_NO_WINDOW`、子进程隔离 Qt 环境变量、120s 超时防挂死、魔数校验；导入量化 MIDI 时显式关闭 `HumanPerformance` / `RecognizePickupBar` / `SimplifyDurations` 防止 MuseScore 改写节奏；支持自动 A4 排版与 `--keep-parts-pdf`（从清洗后的成品总谱出分谱）。
4. **零依赖调号 + 移调乐器重拼 + 和弦标记（`scripts/harmony_and_key.py`）**：纯 NumPy Krumhansl-Kessler 调性检测 + 和声支持度消歧 + Viterbi 和弦识别，自动写入 MusicXML `<key>`（兼容降 B/降 E 萨克斯等移调乐器升降号重拼）与可选 `<harmony>` 和弦符号。
5. **原音频引导清洗 + “只洗一次、双轨出口”（`scripts/audio_guided_clean.py`）**：开启 `--audio-guided-clean` 后，用原音频起音后 60ms RMS 重建真实 velocity、±4s 局部 Top-10% + 全局 -20dB 双门限去鬼音、人声 $f_0..4f_0$ 谐波频谱核验（先于跳音滤波）、可选分音高包络裁尾；开启 `--export-daw-midi` 可同步输出与谱面音符 100% 一致但保留原演奏微时差的 `_daw.mid`；内置 ±600ms 宽窗 WAV–MIDI 偏移诊断。
6. **Route 2 提速 & 35 乐器全覆盖**：`batch_muscriptor_stems.py` 单进程仅加载 1 次 `MuScriptor-large` 转录全部活跃分轨（消除重复重载 5.5GB 权重）；`polish_score_generic.py` 已内置 35 类乐器 `<dynamics>` 分层、钢琴/电钢谱号锁定与 `<part-name>` 去重；日志与中间文件默认隔离在 `<OutputDir>/_logs` 与 `_work`，绝不污染仓库目录。

---

## 二、快速部署（新电脑）

```powershell
git clone https://github.com/GroguZhang/audio2mscz-v2.git
cd audio2mscz-v2
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```
- 仅跑 Route 1（先不下 1.8 GB 分轨模型）：`powershell -ExecutionPolicy Bypass -File .\setup.ps1 -SkipModels`
- 离线/弱网先不预热 HuggingFace：`powershell -ExecutionPolicy Bypass -File .\setup.ps1 -SkipMuScriptor`

---

## 三、常用运行命令

### 1. 推荐：统一 Python CLI（零策略报错，适合日常与 WorkBuddy）

```powershell
# 示例 A：Route 1 默认首选（自动调号 + 35乐器动态 + 锁钢琴谱号 + 音频实测力度清洗 + 自动QA）
.\.venv\Scripts\python.exe .\scripts\cli.py `
  --route route1 `
  --input ".\input\song.mp3" `
  --output-dir ".\output\Song_R1" `
  --title "Song Title" `
  --subtitle "Piano / E-Bass / Sax / Drums" `
  --instruments "acoustic_piano,electric_bass,soprano_and_alto_sax,drums" `
  --tempo-mode auto `
  --audio-guided-clean `
  --add-chords `
  --export-daw-midi

# 示例 B：一键预设 Profile（chamber | jazz | leadsheet | pop）+ 断点续跑 + 出分谱
.\.venv\Scripts\python.exe .\scripts\cli.py `
  --profile jazz `
  --input ".\input\song.mp3" `
  --output-dir ".\output\Song_Jazz" `
  --keep-parts-pdf `
  --resume

# 示例 C：仅做环境/参数干跑检查（不启动 GPU 转录）
.\.venv\Scripts\python.exe .\scripts\cli.py --input ".\input\song.mp3" --dry-run
```

### 2. 兼容旧版 PowerShell 命令（全部旧参数 100% 兼容）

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

### 3. 独立质检门禁（支持 MIDI + MusicXML + 音频偏移三合一）

```powershell
.\.venv\Scripts\python.exe .\scripts\audit_midi.py `
  ".\output\Song_R1\Song Title.mid" `
  --xml ".\output\Song_R1\Song Title.musicxml" `
  --audio ".\input\song.mp3"
```

---

## 四、核心脚本说明

| 脚本 | 作用 |
| :--- | :--- |
| `scripts/cli.py` | **统一主控 CLI**（Route 1/2、Profile 预设、SHA-256 断点续跑、`run_report.json`、NDJSON 事件） |
| `scripts/run_audio2mscz_v2.ps1` | PowerShell 薄壳入口（100% 兼容旧参数并透传新参数至 `cli.py`） |
| `scripts/musescore_runner.py` | MuseScore 4 自动探测、无弹窗隔离、120s 超时、魔数校验、防改写 `-M` 导入与分谱 PDF 导出 |
| `scripts/harmony_and_key.py` | 纯 NumPy 自动调号检测、移调乐器升降号重拼与 Viterbi MusicXML `<harmony>` 和弦标记 |
| `scripts/audio_guided_clean.py` | 60ms RMS 力度重建、±4s 双门限去鬼音、人声谐波频谱核验、分音高裁尾、可演奏清洗与双轨 MIDI |
| `scripts/batch_muscriptor_stems.py` | Route 2 单次加载 `MuScriptor-large` 批量转录所有活跃分轨（消除 5 次冷重载） |
| `scripts/extract_tempo_map.py` | `beat_this` 全局节拍图（坏拍修复 + 最小二乘拟合 + 9 拍平滑 + 稳速判定） |
| `scripts/separate_stems.py` | 两阶段混合分轨（`MelBand RoFormer` + `HTDemucs-6s`）与静音门控 |
| `scripts/align_and_merge.py` | 多轨 MIDI 对齐小节线简化可逆时间轴 + 强拍偏移标记 + Score/DAW 双导出 |
| `scripts/polish_score_generic.py` | 统一 MusicXML 清洗（35 乐器 `<dynamics>`、锁钢琴谱号、`<part-name>` 去重、调号/和弦整合） |
| `scripts/audit_midi.py` | MIDI + MusicXML + WAV–MIDI ±600ms 偏移自动化 QA 门禁 |
| `scripts/polish_v2_score.py` / `rebalance_score.py` | 保留的旧版独立后处理脚本（其核心能力已全部收编进主流程） |
