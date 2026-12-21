<#
.SYNOPSIS
  audio2mscz_v2 一键环境部署脚本（Windows PowerShell 5.1 / 7+）
  在办公室新电脑上 clone 仓库后运行：.\setup.ps1
#>
[CmdletBinding()]
param(
    [switch]$SkipModels,
    [string]$MuseScorePath = "Z:\MuseScore 4\bin\MuseScore4.exe"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

Write-Host "=== audio2mscz_v2 Setup ===" -ForegroundColor Cyan

# 1. Check uv
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "[ERROR] 未检测到 uv，请先安装: powershell -ExecutionPolicy ByPass -c `"irm https://astral.sh/uv/install.ps1 | iex`"" -ForegroundColor Red
    exit 1
}

# 2. Check ffmpeg
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Host "[WARN] 未检测到 ffmpeg，建议安装（winget install Gyan.FFmpeg）以便 MP3/FLAC 转码和 PNG 缩略图。" -ForegroundColor Yellow
}

# 3. Check MuseScore 4
if (-not (Test-Path -LiteralPath $MuseScorePath)) {
    $DefaultMs = "C:\Program Files\MuseScore 4\bin\MuseScore4.exe"
    if (Test-Path -LiteralPath $DefaultMs) {
        Write-Host "[INFO] 检测到默认路径 MuseScore 4: $DefaultMs（运行时请传入 -MuseScorePath `"$DefaultMs`"）" -ForegroundColor Green
    } else {
        Write-Host "[WARN] 未找到 MuseScore 4，请从 https://musescore.org 安装后通过 -MuseScorePath 指定路径。" -ForegroundColor Yellow
    }
} else {
    Write-Host "[OK] MuseScore 4: $MuseScorePath" -ForegroundColor Green
}

# 4. Create directories
New-Item -ItemType Directory -Force -Path "$Root\input", "$Root\output", "$Root\logs", "$Root\models" | Out-Null

# 5. Create Python 3.12 venv & install Route 2 dependencies
if (-not (Test-Path -LiteralPath "$Root\.venv\Scripts\python.exe")) {
    Write-Host ">>> 创建 Python 3.12 虚拟环境 (.venv)..." -ForegroundColor Cyan
    uv venv --python 3.12 "$Root\.venv"
}

Write-Host ">>> 安装 PyTorch (CUDA 12.8)..." -ForegroundColor Cyan
uv pip install --python "$Root\.venv\Scripts\python.exe" "torch==2.11.0" --index-url https://download.pytorch.org/whl/cu128

Write-Host ">>> 安装 Route 2 依赖 (requirements.txt)..." -ForegroundColor Cyan
uv pip install --python "$Root\.venv\Scripts\python.exe" -r "$Root\requirements.txt"

# 6. Pre-download separation models (optional)
if (-not $SkipModels) {
    Write-Host ">>> 预下载分轨模型到 models\（约 1.8 GB，仅首次需要）..." -ForegroundColor Cyan
    $dlCode = @"
from audio_separator.separator import Separator
s = Separator(model_file_dir=r'$Root\models')
s.load_model(model_filename='melband_roformer_instvox_duality_v2.ckpt')
s.load_model(model_filename='htdemucs_6s.yaml')
print('MODELS_READY')
"@
    & "$Root\.venv\Scripts\python.exe" -c $dlCode
}

Write-Host ">>> 验证 CUDA..." -ForegroundColor Cyan
& "$Root\.venv\Scripts\python.exe" -c "import torch; print('torch:', torch.__version__, '| cuda:', torch.cuda.is_available(), '| gpu:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'CPU')"

Write-Host ""
Write-Host "=== 部署完成！ ===" -ForegroundColor Green
Write-Host "首次运行 Route 1 会自动通过 uvx 拉取 muscriptor 与模型权重（约 5 GB，需联网一次）。"
Write-Host "后续可离线稳定运行。示例命令见 README.md。"
