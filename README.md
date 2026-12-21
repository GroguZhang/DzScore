# audio2mscz_v2 — 本地音频转多轨乐谱工作流（MuseScore 4 四件套）

一套在 Windows + NVIDIA GPU 上可复现、可离线运行的音频扒谱工作流。  
输入任意 `.wav` / `.mp3`，输出可编辑总谱四件套：**`.mscz` / `.musicxml` / `.mid` / `.pdf`**，并附带自动化可演奏性质检与谱面后处理脚本。

> 本仓库仅包含代码、配置、部署脚本与实测报告；**不包含**模型权重（`.ckpt`/`.th`）、虚拟环境（`.venv`）、音频素材和生成谱面。

---

## 一、环境要求与快速部署（办公室新电脑）

### 完整环境要求清单

| 项目 | 要求 / 推荐 | 说明 / 安装命令 |
| :--- | :--- | :--- |
| 操作系统 | Windows 10 / 11（64 位） | 脚本为 PowerShell 5.1 / 7+ |
| 显卡 (GPU) | **NVIDIA GPU，显存推荐 12 GB+** | 支持 CUDA 12.8（如 RTX 3060 12G / 4070 / 4080）；8 GB 勉强可跑，CPU 极慢 |
| 硬盘空间 | **建议预留 ≥ 15 GB** | `.venv` + PyTorch 约 5 GB；`MuScriptor-large` 约 5.1 GB；分轨模型约 1.8 GB |
| 网络 | 仅首次部署需要联网 | 需能访问 PyTorch / PyPI / HuggingFace（权重缓存后全程可离线运行） |
| **MuseScore Studio 4** | 4.x（实测 4.7.5） | https://musescore.org （默认支持 `Z:\MuseScore 4\...` 或通过 `-MuseScorePath` 指定） |
| **uv** | 最新版 | `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"` |
| **ffmpeg** | 推荐安装 | `winget install Gyan.FFmpeg`（用于 MP3/FLAC 转码、音频信息检测与 QA PNG 缩略图） |
| **Python** | 无需手动装 | `uv` 会自动拉取隔离的 Python 3.12 |

### 一键安装
```powershell
git clone https://github.com/GroguZhang/audio2mscz-v2.git
cd audio2mscz-v2
.\setup.ps1
```
可选参数：
- 只跑 **Route 1**（先不下 1.8 GB 分轨模型）：`.\setup.ps1 -SkipModels`
- 只补拉 **Route 1** 缓存（跳过 Route 2 依赖）：`.\setup.ps1 -SkipModels`（会自动预热 `MuScriptor-large` 和 `beat_this`）
- 暂不预热 HuggingFace 大模型（离线/弱网环境）：`.\setup.ps1 -SkipMuScriptor`
- 若 MuseScore 4 装在 C 盘默认位置，运行时加上 `-MuseScorePath "C:\Program Files\MuseScore 4\bin\MuseScore4.exe"`。

---

## 二、常用运行命令

### 1. Route 1（默认首选）：`MuScriptor-large` 直出 + 乐器白名单
全混音上下文里模型同时看见所有声部，独奏乐器（萨克斯/小提琴/大提琴/单簧管）最干净、速度最快（70–210s）。

```powershell
.\scripts\run_audio2mscz_v2.ps1 `
  -Route route1 `
  -InputFile ".\input\song.mp3" `
  -OutputDir ".\output\Song_R1" `
  -Title "Song Title" `
  -Subtitle "Piano / E-Bass / Sax / Drums" `
  -Instruments "acoustic_piano,electric_bass,soprano_and_alto_sax,drums" `
  -MuseScorePath "C:\Program Files\MuseScore 4\bin\MuseScore4.exe"
```

### 2. Route 2（防护版）：`beat_this` + `RoFormer` + `HTDemucs-6s` + `Transkun V2`
仅在需要细腻钢琴强弱动态（`Transkun V2`）、静音门控排错或精准全局 `beat_this` 节拍图时启用：

```powershell
.\scripts\run_audio2mscz_v2.ps1 `
  -Route route2 `
  -InputFile ".\input\song.mp3" `
  -OutputDir ".\output\Song_R2" `
  -Title "Song Title (Route 2 Safe)" `
  -OtherInstruments "violin" `
  -OtherProgram 40 `
  -VocalProgram 65 `
  -ExcludeStems "guitar" `
  -TargetVelocity 80 `
  -DrumVelocity 52 `
  -QuantizeGrid 4
```

### 3. 硬性可演奏性审计（每次跑完必做）
```powershell
.\.venv\Scripts\python.exe .\scripts\audit_midi.py ".\output\Song_R1\Song Title.mid"
```
自动检测并标出：
- `FAIL [guitar]`：`max_poly > 6`（六弦吉他不可能弹出的和弦）
- `FAIL [piano-eaten]`：钢琴和弦被模型大量塞进吉他轨
- `WARN [drums]`：`avg_vel > 70`（鼓声过响盖过主奏）
- `WARN [独奏轨]`：萨克斯/提琴/人声等出现异常高复音重叠

### 4. 谱面与混音后处理（解决贝斯串轨、吉他堆叠、钢琴乱切谱号、MuseScore 音量）
```powershell
# 示例：清理贝斯高音假和弦、限制吉他同时最多4音、移除钢琴小节内乱切谱号、写入真实 <dynamics> 记号
.\.venv\Scripts\python.exe .\scripts\polish_v2_score.py `
  --in-mid ".\output\Song_R1\Song Title.mid" `
  --out-mid ".\output\Song_Polished\Song Title.mid" `
  --raw-xml ".\output\Song_Polished\_raw.musicxml" `
  --out-xml ".\output\Song_Polished\Song Title.musicxml" `
  --title "Song Title (Polished)" `
  --bpm 118
```

---

## 三、核心脚本说明

| 脚本 | 作用 |
| :--- | :--- |
| `scripts/run_audio2mscz_v2.ps1` | 主控脚本，支持 `route1`/`route2`、`-ExcludeStems`、`-Outputs "mscz,musicxml,mid,pdf"`、力度与量化参数 |
| `scripts/extract_tempo_map.py` | 调用 `beat_this` 从原始混音提取全局节拍图（防止分轨漂移） |
| `scripts/separate_stems.py` | 两阶段混合分轨（`MelBand RoFormer` + `HTDemucs-6s`）与静音门控检测 |
| `scripts/align_and_merge.py` | 多轨 MIDI 对齐到全局节拍图 + 力度归一化 + `--vocal-mono` + `--bass-lowest` + `--drum-velocity` |
| `scripts/polish_score_generic.py` | 通用 MusicXML 清洗（标题、单一干净速度、清理强制换行、结尾双竖线） |
| `scripts/polish_v2_score.py` | 进阶后处理（贝斯单音上限截断、吉他 4 音封顶、锁定钢琴高/低音谱号、写入真实 `<dynamics>` `pp`/`p`/`mp`/`mf`/`f`） |
| `scripts/rebalance_score.py` | 仅调整 MIDI 力度与 MusicXML `<volume>`（注：MuseScore 4 导入 XML 会忽略 `<volume>`，需用 `<dynamics>`） |
| `scripts/audit_midi.py` | 自动化 MIDI 可演奏性质检门禁 |

---

## 四、实测经验与避坑清单（必读）

1. **首选 Route 1，慎用 Route 2 分轨**：`HTDemucs-6s` 只有 6 个桶，会把混响/电钢/管弦泛音抹进 `guitar` 与 `other`，单独喂给 `MuScriptor` 反而扒出 `max_poly=12~19` 的不可演奏和弦。
2. **慎开 `clean_electric_guitar`**：密织体流行/爵士曲目中同时开 `acoustic_piano` 和 `clean_electric_guitar` 时，模型极易把钢琴和弦全倒进吉他。不需要吉他时直接去掉该标签，钢琴和主奏会立刻恢复干净。
3. **MuseScore 4 混音平衡陷阱**：导入 MusicXML 时会忽略 `<midi-instrument><volume>`，Mixer 推子全部归零。要打开即有声部强弱区分，必须写入真正的 `<dynamics>` 力度记号（如 `pp`/`p`/`mp`/`mf`/`f`）或直接导入带不同 `velocity` 的 `.mid`。
4. **交付前必须双门禁**：先跑 `audit_midi.py` 数值体检，再用 MuseScore 渲染 PNG 缩略图抽查开头/中段/结尾（确认没有贝斯上加线假和弦、钢琴小节内乱切谱号、AI 十六分音符复读幻觉）。
5. **详细报告**：见 [BENCHMARK_4SONGS_REPORT.md](./BENCHMARK_4SONGS_REPORT.md) 与 [RESEARCH_REPORT.md](./RESEARCH_REPORT.md)。
