# 音频转乐谱（Audio → Editable Score）开源生态与工程实践调研

> 结合多轮本地实测结果，系统性对比 GitHub 开源生态与商业方案（Klangio / MuseScore Convert / MVSEP），总结 **DzScore** 架构设计背后的核心工程结论。

---

## 一、核心结论

1. **端到端直转（Route 1）往往优于盲目先分轨**：
   `MuScriptor` 官方架构刻意不使用 Demucs 预分轨，而是直接用 ~1.3B 参数的 Decoder-only Transformer 处理原始混音，依靠 `--instruments` 锁编制和 `--prelude-forcing`（跨 5 秒块教师强制前导）保持乐器身份与长音连贯。
2. **业界最大痛点不是“听不准音”，而是「Performance MIDI → Readable Score（可读乐谱）」**：
   绝大多数开源方案只做到 `Audio → MIDI`，真正决定谱子能不能看、能不能弹的，是后续的 **单音化、力度重建、和弦符号提取、量化容错（三连音/Swing）、谱号锁定与排版**。
3. **爵士 / 流行人声场景下，Lead Sheet（主旋律 + 和弦标记 + 贝斯线条）实用度极高**：
   这也是 DzScore 内置 `--profile leadsheet` 与自动和弦标注的原因。

---

## 二、开源生态横向对比

### 1. 多乐器端到端转谱（Audio → Multi-Track MIDI）

| 项目 | 定位与强项 | 已知边界 |
| :--- | :--- | :--- |
| **[muscriptor/muscriptor](https://github.com/muscriptor/muscriptor)**（Kyutai & Mirelo） | 开源最强通用多乐器转谱（34 种旋律乐器 + 鼓）；支持 `--instruments` 锁编制、`--prelude-forcing` 跨块延续 | **不预测力度（固定 `velocity=100`）**；鼓只记起音无时值；不建议对非标准编制盲目先跑 Demucs |
| **[mimbres/YourMT3](https://github.com/mimbres/YourMT3)**（YourMT3+） | Google MT3 升级版，采用 Hierarchical Attention + MoE 强化跨数据集泛化 | 仅输出多轨 MIDI，不含制谱与节奏排版逻辑 |
| **[chrisdonahue/sheetsage](https://github.com/chrisdonahue/sheetsage)** | 流行 / 爵士 Lead Sheet 标杆：直接输出主旋律 + 和弦进行 | 专攻“唱 + 和弦”结构，不适合复杂复调器乐 |
| **[Yujia-Yan/Transkun](https://github.com/Yujia-Yan/Transkun)**（V2） | 独奏钢琴高精度转录：精准捕捉延音踏板、动态力度、密集和弦起止 | 仅限纯钢琴干声；与其他模型混拼时必须做力度归一化 |

> **实测调参经验（`MuScriptor`）**：
> - 默认 `--beam-size 1` 已足够稳定，无需开高 beam 拖慢数倍速度；
> - 保持 `--prelude-forcing` 开启，否则 5 秒分块边界处弦乐/管乐长音易断开；
> - 遇到 Rubato / 慢板爵士，优先使用 `--tempo-mode map` 或轻度量化。

---

### 2. 分轨模型的边界：为什么 `HTDemucs-6s` 会切碎弦乐与管乐？

- **`HTDemucs-6s`** 只有 `{vocals, drums, bass, guitar, piano, other}` 6 个固定桶，对标准流行乐队很有效，但面对大提琴、单簧管、萨克斯、弦乐四重奏时，会把混响与泛音劈进 `guitar` 和 `other`。
- **进阶方向**：社区专项权重（MVSEP 独立弦乐/木管/萨克斯模型）以及 Query-Based 任意乐器分离（如 `Banquet`、`AudioSep`）。
- **输入建议**：优先使用 **无损 WAV / FLAC** 输入，尽量避免低码率 MP3（压缩伪影容易诱发鬼音）。

---

### 3. MIDI → 可读乐谱相关开源项目

| 项目 | 解决的核心痛点 |
| :--- | :--- |
| **`cheriell/PM2S`** | 用 CRNN 神经网络做性能 MIDI 转乐谱：自动量化、预测调号/拍号、钢琴左右手分谱 |
| **`TimFelixBeyer/MIDI2ScoreTransformer`** | 端到端 Transformer 版 PM2S，处理装饰音、声部流向与符干朝向更自然 |
| **`music21`** | 量化容错、小节划分、临时升降号与 MusicXML 编程处理 |
| **`CPJKU/madmom` / `Chordino`** | 自动和弦识别（ACR）与节拍对齐 |

---

## 三、DzScore 的设计取舍

1. **默认主力 `Route 1`（直出多轨 + 乐器白名单）**：覆盖室内乐、爵士、管弦及常规多轨曲目，速度快（通常 1–3 分钟）、独奏声部串音极低。
2. **按需 `Route 2`（RoFormer + HTDemucs-6s + Transkun V2）**：面向标准流行 6 轨厚混音或需要极细腻钢琴动态的场景，并配套单音/低音滤波、`--exclude-stems` 与力度均衡护栏。
3. **一份输入，多种生态出口**：`.mscz`（MuseScore 审校）+ `.musicxml`（Sibelius / Dorico 出版）+ `.mid / _daw.mid`（Cubase / Logic / Ableton 编曲）+ `.pdf`（总谱与分谱直接打印）。
