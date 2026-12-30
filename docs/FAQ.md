# DzScore 常见安装与运行问题（FAQ）

> 如果以下条目没有解决你的问题，欢迎在 [Issues](https://github.com/GroguZhang/DzScore/issues/new/choose) 选择 **Bug Report** 并附上 `run_report.json`、显卡型号/显存和 MuseScore 版本。

---

## 1. 双击 `setup.bat` 提示找不到 `uv`

- **原因**：系统未安装 Astral `uv`，或刚安装但当前终端未刷新 `PATH`。
- **解决**：打开 PowerShell 运行官方安装命令，完成后重新双击 `setup.bat`：
  ```powershell
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  ```
- 如果在 Agent 精简 Shell 下运行，`scripts/cli.py` 会自动扫描 `%USERPROFILE%\.local\bin\uvx.exe`；也可以设置环境变量 `UVX_PATH` 指向 `uvx.exe`。

## 2. 提示找不到 `ffmpeg`

- **原因**：系统未安装 FFmpeg，或安装路径不在 `PATH` 中。
- **解决**：运行 `winget install Gyan.FFmpeg`，安装完重开终端即可。
- 也可设置环境变量 `FFMPEG_PATH` 指向 `ffmpeg.exe`。

## 3. 提示找不到 MuseScore 4 / 偶发退出崩溃

- **原因**：未安装 MuseScore 4，或装在了非默认盘符；另外 Windows 上 `MuseScore 4.7.4 / 4.7.5` 存在已知 CLI 退出竞态崩溃（上游 `#34445`）。
- **解决**：
  1. 前往 [musescore.org](https://musescore.org/) 安装最新 **MuseScore 4.7.6+**（推荐）；
  2. 如果安装在自定义路径，运行时传入 `--musescore-path "你的路径\MuseScore4.exe"` 或设置环境变量 `MUSCRIPTOR_MUSESCORE`。

## 4. CUDA 不可用或 PyTorch 识别成 CPU

- **原因**：未安装 NVIDIA 显卡驱动，或驱动版本过旧不兼容 CUDA 12.8。
- **解决**：
  1. 运行 `nvidia-smi` 检查显卡与驱动状态；
  2. 更新至最新版 NVIDIA Game Ready / Studio 驱动（建议 Driver 550+）；
  3. 重跑 `setup.bat` 验证末尾输出 `cuda: True`。

## 5. 显存不足（CUDA Out of Memory）

- **真实显存说明**：`MuScriptor-large` 在 `bfloat16` 下权重约 **2.6 GB**，推理峰值约 **6–8 GB**；作者仅在 **12 GB 显存（RTX 4070）** 上完成全量实测，**8 GB 理论可跑但尚未由作者实测**。
- **排查建议**：
  1. 关闭浏览器硬件加速、游戏、本地大模型或其他占显存程序后再试；
  2. Route 1 相比 Route 2 更省显存，优先使用 `--profile chamber` / `jazz` / `leadsheet`；
  3. 如果你是 8 GB / 6 GB 显卡用户，欢迎把实际峰值/报错贴到 [Discussions](https://github.com/GroguZhang/DzScore/discussions) 帮助社区完善数据。

## 6. 模型下载失败 / HuggingFace 连接超时

- **原因**：首次部署需要从 HuggingFace 下载模型权重（仓库本身不打包权重以遵守上游协议）。
- **解决**：
  1. `setup.ps1` 支持断点续传，直接重跑 `setup.bat` 即可继续下载；
  2. 如果暂时只需要 Route 1，可跳过 1.8 GB 分轨模型：
     ```powershell
     powershell -ExecutionPolicy Bypass -File .\setup.ps1 -SkipModels
     ```
  3. 确认网络环境可正常访问 `huggingface.co`（或自行配置 `HF_ENDPOINT` 镜像变量后再重跑）。

## 7. Windows SmartScreen / 杀毒软件拦截

- **原因**：`.bat`、PowerShell 脚本或新下载的工具链未经过商业代码签名。
- **解决**：
  - `setup.bat` 与 `transcribe_drop.bat` 均为纯文本脚本，可用记事本查看完整内容；
  - 若 SmartScreen 弹出提示，确认项目来自 `github.com/GroguZhang/DzScore` 后点「更多信息 → 仍要运行」；
  - 若误报隔离了 `.venv` 内的 `.exe`，可将仓库目录加入杀毒软件排除列表。

## 8. 跑完后如何只重跑失败任务或验证环境？

- **1 秒环境体检（不启动 GPU）**：
  ```powershell
  .\.venv\Scripts\python.exe .\scripts\cli.py --input ".\examples\shell_the_quiet_guardian\Shell_the_Quiet_Guardian_original.mp3" --dry-run
  ```
- **内置快速端到端自检（约 86 秒，12 GB GPU 实测）**：
  ```powershell
  .\.venv\Scripts\python.exe .\scripts\cli.py --profile chamber --input ".\examples\shell_the_quiet_guardian\Shell_the_Quiet_Guardian_original.mp3" --output-dir ".\output\self_check_shell" --title "Shell, the Quiet Guardian" --audio-guided-clean --export-daw-midi
  ```
- **注意**：`--resume` 只会跳过「已成功且成品 SHA-256 完整」的任务；失败的任务修复环境后直接重跑即可。
