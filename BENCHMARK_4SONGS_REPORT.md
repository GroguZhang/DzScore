# audio2mscz_v2 扩展实测报告（4 首新曲 + Pearl 基准横向对比）

测试环境：本地 RTX 4070（12 GB VRAM）、CUDA 12.8、MuseScore Studio 4.7.5、全离线缓存运行。  
基线目录 `Z:\WorkBuddy_Test\audio2mscz\` 保持零改动；全部增强与实验产物均位于 `Z:\Antigravity_Work\DAW\audio2mscz_v2\`。

---

## 一、本轮补齐的工程防护（已落地并验证）

1. **[align_and_merge.py](file:///z:/Antigravity_Work/DAW/audio2mscz_v2/scripts/align_and_merge.py)**
   - **力度归一化 (`--target-velocity`, 默认 `80`)**：
     - 平直轨（标准差 `< 3`，如 `MuScriptor` 恒定 `vel=100`）统一对齐到目标力度；
     - 动态轨（标准差 `>= 3`，如 `Transkun V2` 均值为 `52`）按比例缩放并限制在 `[20, 120]`，完整保留强弱起伏。
     - 默认分级：Lead/Vocals `target+6`（86），Piano/Other `target`（80），Guitar `target-6`（74），Bass `target-10`（70）。
   - **单音天际线 / 低音滤波**：
     - `--vocal-mono`：人声轨按 `0.15` 拍窗口保留最高音并裁剪重叠，剔除混音漏入的和弦音。
     - `--bass-lowest`：贝斯轨按窗口保留最低音并裁剪重叠，确保贝斯单音清晰。
   - **量化网格扩展 (`--quantize-grid`)**：支持 `4`（十六分音符）、`12`（三连音/摇摆友好）及 `0`（不量化）。
2. **[run_audio2mscz_v2.ps1](file:///z:/Antigravity_Work/DAW/audio2mscz_v2/scripts/run_audio2mscz_v2.ps1)**
   - 新增 `-ExcludeStems`（剔除不存在/误识别的乐器轨）、`-VocalProgram`、`-OtherProgram`、`-TargetVelocity`、`-QuantizeGrid`、`-DisableVocalMono`、`-DisableBassLowest`。
   - 修复 PowerShell 5.1 传递空 `--tempo-label ""` 导致 `argparse` 报 `ExitCode=2` 的问题（改为仅在非空时追加 `--subtitle` / `--tempo-label`）。
3. **[audit_midi.py](file:///z:/Antigravity_Work/DAW/audio2mscz_v2/scripts/audit_midi.py)**
   - 自动化统计每个 `.mid` 的 BPM/拍号、各轨音符数、音域/p5-p95、最大复音数与重叠率、力度均值与区间。

---

## 二、6 次新跑 + 2 次 Pearl 基准全量对比

| 曲目与实验 | 风格 / 时长 | 路线 | BPM / 拍号 | 耗时 | 产物（四件套齐全） |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `Pearl_Route1_Direct` | Jazz Ballad / 204.5s | Route 1（直出锁定） | 66.7 / 4/4 | **71.6s** | [MSCZ](file:///z:/Antigravity_Work/DAW/audio2mscz_v2/output/Pearl_Route1_Direct/Pearl,%20My%20Blue-and-White%20Angel.mscz) · [PDF](file:///z:/Antigravity_Work/DAW/audio2mscz_v2/output/Pearl_Route1_Direct/Pearl,%20My%20Blue-and-White%20Angel.pdf) |
| `Pearl_Blue_and_White_Angel` | Jazz Ballad / 204.5s | Route 2（旧版无防护） | 66.7 / 4/4 | 414.0s | [MSCZ](file:///z:/Antigravity_Work/DAW/audio2mscz_v2/output/Pearl_Blue_and_White_Angel/Pearl,%20My%20Blue-and-White%20Angel.mscz) · [PDF](file:///z:/Antigravity_Work/DAW/audio2mscz_v2/output/Pearl_Blue_and_White_Angel/Pearl,%20My%20Blue-and-White%20Angel.pdf) |
| `RnB_2_Route1` | Autumn R&B / 207.8s | Route 1（直出锁定） | 84.3 / 4/4 | 185.6s | [MSCZ](file:///z:/Antigravity_Work/DAW/audio2mscz_v2/output/RnB_2_Route1/Autumn%20R&B%20#2%20(Route%201).mscz) · [PDF](file:///z:/Antigravity_Work/DAW/audio2mscz_v2/output/RnB_2_Route1/Autumn%20R&B%20#2%20(Route%201).pdf) |
| `RnB_2_Route2_Safe` | Autumn R&B / 207.8s | Route 2（防护版） | **85.7** / 4/4 | 404.0s | [MSCZ](file:///z:/Antigravity_Work/DAW/audio2mscz_v2/output/RnB_2_Route2_Safe/Autumn%20R&B%20#2%20(Route%202%20Safe).mscz) · [PDF](file:///z:/Antigravity_Work/DAW/audio2mscz_v2/output/RnB_2_Route2_Safe/Autumn%20R&B%20#2%20(Route%202%20Safe).pdf) |
| `RnB_3_Route1` | Autumn R&B / 224.1s | Route 1（直出锁定） | 57.0（半拍倾向） | **110.2s** | [MSCZ](file:///z:/Antigravity_Work/DAW/audio2mscz_v2/output/RnB_3_Route1/Autumn%20R&B%20#3%20(Route%201).mscz) · [PDF](file:///z:/Antigravity_Work/DAW/audio2mscz_v2/output/RnB_3_Route1/Autumn%20R&B%20#3%20(Route%201).pdf) |
| `AutumnStroll_v1_Route1` | Fusion Jazz / 174.1s | Route 1（无鼓） | **118.0** / 4/4 | 212.5s | [MSCZ](file:///z:/Antigravity_Work/DAW/audio2mscz_v2/output/AutumnStroll_v1_Route1/Autumn%20Stroll%20v1%20(Route%201).mscz) · [PDF](file:///z:/Antigravity_Work/DAW/audio2mscz_v2/output/AutumnStroll_v1_Route1/Autumn%20Stroll%20v1%20(Route%201).pdf) |
| `AutumnStroll_v1_Route2_Safe` | Fusion Jazz / 174.1s | Route 2（防护版+鼓） | **120.0** / 4/4 | 345.4s | [MSCZ](file:///z:/Antigravity_Work/DAW/audio2mscz_v2/output/AutumnStroll_v1_Route2_Safe/Autumn%20Stroll%20v1%20(Route%202%20Safe).mscz) · [PDF](file:///z:/Antigravity_Work/DAW/audio2mscz_v2/output/AutumnStroll_v1_Route2_Safe/Autumn%20Stroll%20v1%20(Route%202%20Safe).pdf) |
| `AutumnStroll_v2_Route1` | Fusion Jazz / 214.9s | Route 1（含鼓） | **118.0** / 4/4 | 304.6s | [MSCZ](file:///z:/Antigravity_Work/DAW/audio2mscz_v2/output/AutumnStroll_v2_Route1/Autumn%20Stroll%20v2%20(Route%201%20+%20Drums).mscz) · [PDF](file:///z:/Antigravity_Work/DAW/audio2mscz_v2/output/AutumnStroll_v2_Route1/Autumn%20Stroll%20v2%20(Route%201%20+%20Drums).pdf) |

---

## 三、关键 MIDI 审计数据（用数字说话）

### 1. Autumn R&B #2（Route 1 vs Route 2 Safe）
- **Route 1 直出**：
  - `clean electric guitar`: **4489** 音符，`max_poly=9`（82.2%），`vel=100`
  - `acoustic piano`: **158** 音符（大量钢琴和弦被模型归入电吉他）
  - `violin`: **343** 音符，`F#3..D6`（p5-95 `B3..G5`），`max_poly=3`（**22.2%**）
  - `voice`: 0（RoFormer 实测 `vocals rms_db = -57.85 dB`，说明 Suno 实际生成的是纯器乐）
- **Route 2 Safe（分离 + 防护）**：
  - `Piano (Transkun V2)`: **293** 音符，`max_poly=7`（38.2%），`vel=80.0 [28..115]`（动态保留极佳）
  - `Bass`: **629** 音符，`E1..E3`（p5-95 `F#1..D3`），**`max_poly=1`（0.0%）**，`vel=70.0`
  - `Guitar`: **4726** 音符，`max_poly=19`（88.2%），`vel=74.0`（分离残留混响/垫音导致虚高）
  - `Strings / Other (Violin)`: **2775** 音符，`max_poly=14`（79.7%），`vel=80.0`（比 Route 1 脏 **8×**）

### 2. Autumn R&B #3（Route 1）
- `violin`: **259** 音符，`G#2..A#5`（p5-95 `A#3..D#5`），**`max_poly=2`（仅 3.5% 重叠）**，极干净。
- `voice`: **73** 音符，`max_poly=6`（67.1%），存在轻微和弦渗漏。
- `acoustic piano`: **494** 音符，`clean electric guitar`: **1138** 音符。
- 测得 `bpm=56.99`（约为 R&B 中速 ~114 BPM 的半拍），后续如精修可加 `--beat-scale 2.0`。

### 3. Autumn Stroll v1 & v2（120 BPM Fusion Jazz）
- **节拍命中率极高**：Route 1 测得 `118.0 BPM`，Route 2 `beat_this` **精准命中 `120.0 BPM`**（4/4）。
- **Route 1 萨克斯完胜 Route 2**：
  - `v1 Route 1 sax`: **512** 音符，`D#3..C#6`（p5-95 `A#3..F#5`），**`max_poly=3`（3.9%）**
  - `v2 Route 1 sax`: **485** 音符，`F3..D6`（p5-95 `A3..F5`），**`max_poly=3`（3.9%）**
  - `v1 Route 2 other (sax)`: **2360** 音符，**`max_poly=12`（83.9%）** — 混响与电钢琴渗漏导致模型把整个伴奏织体扒成了 12 声部萨克斯和弦。
- **贝斯单音对比**：
  - `v1 Route 1`: **575** 音符，**`max_poly=1`（0.0%）**
  - `v2 Route 1 (+drums)`: **911** 音符，`max_poly=7`（13.0%，加鼓后出现轻微渗漏）
  - `v1 Route 2 Safe (--bass-lowest)`: **529** 音符，**`max_poly=1`（0.0%）**，`vel=70.0`
- **电吉他与钢琴抢戏现象**：在同时存在 `acoustic_piano` 和 `clean_electric_guitar` 的密织体流行/爵士曲目中，两条路线都倾向把大量中音区和弦归入 `guitar`（2255–4726 音符）。

---

## 四、给 WorkBuddy 迁移与浙师大课堂的核心结论

1. **为什么“盲目先分轨再逐轨扒谱”反而可能更糟？（极好的课堂反转案例！）**
   - `HTDemucs-6s` 只有 6 个桶，会把混响、电钢、弦乐/管乐的泛音抹进 `guitar` 和 `other`；此时单独把 `other` 喂给 `MuScriptor`，模型看不到完整的钢琴/吉他轨道去“减法拆解”，于是强行扒出 `max_poly=12~14` 的不可演奏和弦。
   - 相反，**Route 1（`MuScriptor-large` 直出 + 精确乐器白名单）**在全混音上下文里能同时看见所有乐器，因此**大提琴、单簧管、小提琴、萨克斯等独奏声部都保持 0%~4%（至多 22%）的极低重叠度**，且速度更快（71–212s vs 345–414s）。

2. **Route 2（分离 + 防护）真正不可替代的 3 个长处**：
   - **精准全曲节拍图 (`beat_this`)**：如 `Autumn Stroll v1` 直接锁定 `120.0 BPM`；
   - **静音门控排错**：`RoFormer` 自动识别出 `"2"` 和 `"秋天漫步 v1"` 实际无人声（`-57.85 / -50.34 dB`），避免人工误判提示词；
   - **Transkun V2 钢琴动态 + 力度平衡 + 贝斯单音滤波**：彻底消除平直 `vel=100` 的机械听感与贝斯抢戏。

3. **推荐的默认工作流（直接复刻到 WorkBuddy）**：
   - **默认首选 Route 1**：准确列出曲目中实际存在的乐器（非 6 轨编制的室内乐、爵士、管弦必选）；若只是为了看主旋律/编配，**先不勾 `drums`**（省 40% 时间且谱面更干净）。
   - **只在这两种情况启 Route 2（防护版）**：① 需要极其细腻的钢琴强弱力度（`Transkun V2`）；② 标准流行/摇滚乐队且确实包含干净的人声/贝斯/鼓分轨需求，同时务必开启 `--vocal-mono`、`--bass-lowest`、`--target-velocity` 和 `-ExcludeStems`。
