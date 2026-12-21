# 音频转乐谱（Audio → Editable Score）GitHub 与业界最佳实践调研报告

> 调研日期：2026-12-21  
> 背景：结合《Shell, the Quiet Guardian》（二声部）与《Pearl, My Blue-and-White Angel》（爵士蓝调五重奏）两轮本地实测结果，系统性对比 GitHub 开源生态与商业方案（Klangio / MuseScore Convert / MVSEP），提炼可落地到 `audio2mscz_v3` 与 **浙师大音乐学院研究生课堂** 的核心工程结论。

---

## 一、核心结论（睡醒先看这 3 条）

1. **我们自己踩出的《Pearl》反转，和 `MuScriptor` 官方设计完全一致**：  
   Kyutai + Mirelo 在官方架构中**刻意不使用 Demucs 分轨**，而是直接用 ~1.3B–1.4B 参数的 Decoder-only Transformer 吃原始混音，靠 **`--instruments` 锁编制** 和 **`--prelude-forcing`（跨 5 秒块教师强制前导）** 保持乐器身份和长音连贯。
2. **业界公认最大盲区不是“听不准音”，而是「Performance MIDI → Readable Score（可读乐谱）」这一步**：  
   目前 90% 的开源教程只做到 `Audio → MIDI`，真正决定谱子能不能看、能不能弹的，是后续的 **单音化、力度均衡、和弦符号提取、量化容错（三连音/Swing）、钢琴左右手拆分**（代表项目：`PM2S`、`MIDI2ScoreTransformer`、`music21`）。
3. **对于爵士 / 流行人声，业内公认最实用且最稳的不是“强行扒五声部总谱”，而是「Lead Sheet（主旋律 + 和弦标记 + 贝斯线条）」**（代表项目：`SheetSage / SheetSage2`）。

---

## 二、逐模块调研：GitHub / 业界现在怎么做效果最好？

### 1. 多乐器端到端转谱（Audio → Multi-Track MIDI）

| 项目 / 来源 | 定位与强项 | 已知边界（务必注意） |
| :--- | :--- | :--- |
| **`muscriptor/muscriptor`**（Kyutai & Mirelo） | 目前开源最强通用多乐器转谱（34 种旋律乐器 + 鼓）；支持 `--instruments` 锁编制、`--prelude-forcing` 跨块延续、`--format sheets` 直出 MusicXML/PDF | **不预测力度（所有音固定 `velocity=100`）**；鼓只记起音无时值；不建议盲目先跑 Demucs 分轨（会破坏泛音和音头） |
| **`mimbres/YourMT3`（YourMT3+）** | Google MT3 的升级版，使用 Hierarchical Attention + MoE 强化跨数据集泛化 | 只吐多轨 MIDI，不含 MuseScore 制谱与节奏排版逻辑 |
| **`SheetSage / SheetSage2`**（`chrisdonahue/sheetsage`） | **流行 / 爵士 Lead Sheet 金标准**：直接输出主旋律 + 和弦进行（LilyPond / PDF / MIDI） | 不适合纯古典复杂复调织体，专攻“唱 + 和弦”结构 |
| **`transkun` V2**（Semi-CRF） | **独奏钢琴天花板**：精准捕捉延音踏板、动态力度、密集和弦起止 | 仅限纯钢琴干声；与 `MuScriptor` 混拼时**必须统一力度**（否则 `Transkun` 平均 `52` vs `MuScriptor` 固定 `100`，贝斯/人声会抢戏两倍） |

> **关键参数实证（`MuScriptor`）**：  
> - **默认 `--beam-size 1`（贪心解码）** 已足够稳定，没必要硬开高 beam 拖慢数倍速度；  
> - **绝不能关 `--prelude-forcing`**（否则 5 秒分块交界处大提琴/长音会断）；  
> - **遇到 Rubato / 慢板爵士**：先保留原始不量化时间检查，或只做轻度量化，不要强写死板固定 BPM。

---

### 2. 分轨：为什么 `HTDemucs-6s` 切碎了大提琴和单簧管？

- **传统多轨分轨（`Demucs v4 / htdemucs_6s`）**：只有 `{vocals, drums, bass, guitar, piano, other}` 6 个固定桶，对**标准流行乐队**很有效，但面对**大提琴 / 单簧管 / 萨克斯 / 弦乐四重奏**必然把泛音劈进 `guitar` 和 `other`。
- **业界进阶方案（若必须分轨特定原声乐器）**：
  1. **MVSEP 专项权重 / 超多轨模型**：社区在 `mvsep.com` 上已训练出专门针对 *cello*、*clarinet*、*bowed strings*、*woodwinds*、*saxophone* 的独立权重及 53 轨模型。
  2. **Query-Based 任意乐器分离（前沿）**：
     - **`Banquet`**（Watcharasupat & Lerch）：stem-agnostic 单解码器系统，配合 PaSST 音色查询提取“长尾乐器”（如单簧管、大提琴、电吉他）。
     - **`AudioSep`**：用自然语言文本提示（如 `"the sound of a clarinet solo"`）直接从混音里捞出目标乐器。
  3. **黄金前提**：永远优先用 **无损 WAV / FLAC** 输入，尽量少用低码率 MP3（压缩伪影会让 AI 把混响尾音和擦片误判成乐器音符）。

---

### 3. 被忽略的黄金环节：MIDI → 可读乐谱（PM2S & `music21`）

| GitHub 项目 | 解决什么痛点 |
| :--- | :--- |
| **`cheriell/PM2S`**（ISMIR） | 用 CRNN 神经网络做 **性能 MIDI 转乐谱**：自动节奏量化、预测调号/拍号、**智能钢琴左右手分谱** |
| **`TimFelixBeyer/MIDI2ScoreTransformer`**（ISMIR） | 端到端 Transformer 版 PM2S，处理装饰音、声部流向和符干朝向更自然 |
| **`music21`**（MIT） | `quantizePost=True, quarterLengthDivisors=(4, 3)`（同时兼容**十六分音符 + 三连音/Swing**！），自动划分小节线、加临时升降号、写和弦符号 `harmony.ChordSymbol` 并导出 MusicXML |
| **`CPJKU/madmom` / `Chordino`** | 自动和弦识别（ACR）+ 节拍对齐，配合 `music21` 直接往乐谱上方贴 `Cmaj7` / `F7` / `Bb7` 和弦标记 |

---

### 4. 商业标杆（Klangio / MuseScore Convert）为什么“看起来更省心”？

1. **严格收缩场景**：把功能拆成 *Piano2Notes*（纯钢琴）、*Sing2Notes*（纯人声）、*Guitar2Tabs*（纯吉他），**从不吹嘘一键出完美交响总谱**。
2. **闭环可编辑工作台**：承认 AI 只做到 80%–90%，把最后 10%–20% 交给内置钢琴卷帘窗 / MuseScore 做人工微调，再一键导出 PDF / MusicXML / MIDI。

---

## 三、对我们 `audio2mscz` 工作流的直接升级建议（给 WorkBuddy 复刻用）

建议把未来的稳定工作流固化为 **3 个清晰档位**（默认全部稳定导出四件套 `.mscz / .musicxml / .mid / .pdf`）：

1. **【主力默认】`route1_direct`（不分轨 + `MuScriptor-large`）**
   - 适用：二声部、室内乐、爵士小编制、含弦乐/管乐的任何曲子（已实测在《Shell》和《Pearl》上全面胜出，**~70 秒**出全套）。
   - 必做优化：加可选 `--playback-voice-program`（人声默认用长笛/单簧管/萨克斯回放替代刺耳的 GM 合唱音色）。
2. **【按需启用】`route2_pop_hybrid`（RoFormer + HTDemucs-6s + Transkun）**
   - 适用：**严格符合流行 6 轨编制**（人声 + 钢琴 + 吉他 + 贝斯 + 鼓）且混音偏厚的歌。
   - **必加 3 个护栏**（修复本次实测踩坑）：
     - **`-ExcludeStems` 参数**：Agent 按编制屏蔽不存在的轨（比如无吉他曲直接跳过 `guitar.wav`）；
     - **力度归一化（Velocity Normalization）**：把 `Transkun` 和 `MuScriptor` 统一拉平到相近力度区间（如中位数 `75–85`），彻底消除“贝斯抢戏两倍”；
     - **人声单音化滤波（Monophonic Skyline Filter）**：按最高音/主能量去掉 `vocals` 轨里渗漏的复音低音和弦（根治 `max_poly=7` 这种“人声唱不出来”的问题）。
3. **【下阶段加分】`route3_lead_sheet`（爵士/流行教学神器）**
   - 主旋律（单音） + 自动和弦符号（`madmom` / `Chordino`）+ 贝斯根音线 → 用 `music21` 写入标准 MusicXML Lead Sheet。对音乐学院学生实用度极高！

---

## 四、给浙师大音乐学院研究生课（~40 人）的压轴金句

- **“分轨不是灵丹妙药”**：用同一首《Pearl》对比 `Route 1`（71 秒，大提琴/单簧管/贝斯/人声全在，0 根幽灵吉他）和 `Route 2`（414 秒，大提琴失踪、脑补 1159 个反人类双音吉他音）。
- **“AI 听谱不等于会写谱”**：真正好用的本地流水线 = **听音模型（MuScriptor / Transkun） + 乐理清洗脚本（力度均衡 / 单音化 / 去碎速度 / 三连音量化） + 免费质检台（MuseScore 4）**。
- **“一份输入，三种生态出口”**：`.mscz`（MuseScore 审校）+ `.musicxml`（西贝柳斯 / Dorico 出版）+ `.mid`（Cubase / Logic 编曲混音）+ `.pdf`（直接发谱）。
