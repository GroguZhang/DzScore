<#
.SYNOPSIS
  DzScore 一键完整环境部署脚本（Windows PowerShell 5.1 / 7+）
  在本地 clone 仓库后运行：powershell -ExecutionPolicy Bypass -File .\setup.ps1
.DESCRIPTION
  自动检查系统前置要求（NVIDIA GPU / uv / ffmpeg / MuseScore 4），
  创建 Python 3.12 .venv 并安装 PyTorch CUDA 12.8 + Route 2 依赖，
  预下载分轨模型（RoFormer + HTDemucs-6s）以及 Route 1 模型缓存
  （MuScriptor-large + beat_this 双路径缓存，兼容 PyPI 0.4.0 与上游 HEAD）。
#>
[CmdletBinding()]
param(
    [switch]$SkipModels,
    [switch]$SkipMuScriptor,
    [string]$MuseScorePath = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

Write-Host "=== DzScore 完整环境部署与自检 ===" -ForegroundColor Cyan

# 1. Check NVIDIA GPU
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    $gpuInfo = nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>$null
    Write-Host "[OK] NVIDIA GPU: $gpuInfo" -ForegroundColor Green
} else {
    Write-Host "[WARN] 未检测到 nvidia-smi。本流程依赖 NVIDIA GPU (CUDA 12.8，8GB+ 显存理论可用，12GB 已实测)，CPU 会较慢。" -ForegroundColor Yellow
}

# 2. Check disk space (models + venv need ~12-15 GB free)
$drive = (Get-Item $Root).PSDrive
if ($null -ne $drive -and $drive.Free -gt 0) {
    $freeGb = [math]::Round($drive.Free / 1GB, 1)
    if ($freeGb -lt 15) {
        Write-Host "[WARN] 当前盘可用空间仅 ${freeGb} GB（建议预留 >= 15 GB 存放 venv 与模型权重）。" -ForegroundColor Yellow
    } else {
        Write-Host "[OK] 当前盘可用空间: ${freeGb} GB" -ForegroundColor Green
    }
}

# 3. Check uv
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "[ERROR] 未检测到 uv，请先安装后重跑本脚本：" -ForegroundColor Red
    Write-Host '  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"' -ForegroundColor Yellow
    exit 1
} else {
    Write-Host "[OK] uv: $((uv --version) 2>$null)" -ForegroundColor Green
}

# 4. Check ffmpeg
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Host "[WARN] 未检测到 ffmpeg，建议运行: winget install Gyan.FFmpeg" -ForegroundColor Yellow
} else {
    Write-Host "[OK] ffmpeg 已安装" -ForegroundColor Green
}

# 5. Auto-detect MuseScore 4 (explicit -> env -> Program Files)
$msCandidates = @()
if (-not [string]::IsNullOrWhiteSpace($MuseScorePath)) { $msCandidates += $MuseScorePath }
if (-not [string]::IsNullOrWhiteSpace($env:MUSCRIPTOR_MUSESCORE)) { $msCandidates += $env:MUSCRIPTOR_MUSESCORE }
$msCandidates += @(
    "C:\Program Files\MuseScore 4\bin\MuseScore4.exe",
    "C:\Program Files (x86)\MuseScore 4\bin\MuseScore4.exe"
)
$FoundMs = $null
foreach ($c in $msCandidates) {
    if (Test-Path -LiteralPath $c) { $FoundMs = $c; break }
}
if ($null -ne $FoundMs) {
    $msVer = (& $FoundMs --version 2>&1) -join " "
    Write-Host "[OK] MuseScore 4: $FoundMs ($msVer)" -ForegroundColor Green
    if ($msVer -match "4\.7\.(4|5)") {
        Write-Host "[WARN] 检测到 MuseScore 4.7.4/4.7.5（上游已知偶发 Windows 退出崩溃 #34445，4.7.6+ 已修复）。" -ForegroundColor Yellow
    }
} else {
    Write-Host "[WARN] 未找到 MuseScore 4，请从 https://musescore.org 安装（运行时会自动探测或用 --musescore-path 指定）。" -ForegroundColor Yellow
}

# 6. Create directories & keep model caches self-contained inside repo models\
New-Item -ItemType Directory -Force -Path "$Root\input", "$Root\output", "$Root\logs", "$Root\models", "$Root\models\hf_cache", "$Root\models\torch_cache" | Out-Null
if (-not $env:HF_HOME)    { $env:HF_HOME    = "$Root\models\hf_cache" }
if (-not $env:TORCH_HOME) { $env:TORCH_HOME = "$Root\models\torch_cache" }

# 7. Create Python 3.12 venv & install Route 2 dependencies
if (-not (Test-Path -LiteralPath "$Root\.venv\Scripts\python.exe")) {
    Write-Host ">>> 创建 Python 3.12 虚拟环境 (.venv)..." -ForegroundColor Cyan
    uv venv --python 3.12 "$Root\.venv"
}

Write-Host ">>> 安装 PyTorch (CUDA 12.8)..." -ForegroundColor Cyan
uv pip install --python "$Root\.venv\Scripts\python.exe" "torch==2.11.0" --index-url https://download.pytorch.org/whl/cu128

Write-Host ">>> 安装 Route 2 依赖 (requirements.txt)..." -ForegroundColor Cyan
uv pip install --python "$Root\.venv\Scripts\python.exe" -r "$Root\requirements.txt"

# 8. Pre-download separation models (optional)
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

# 9. Pre-warm Route 1 (MuScriptor-large + beat_this BOTH torch cache & HF assets cache)
if (-not $SkipMuScriptor) {
    Write-Host ">>> 预热 Route 1 环境与模型缓存（MuScriptor-large ~5.1 GB + beat_this 双路径 ~81 MB）..." -ForegroundColor Cyan
    $prevOffline = $env:HF_HUB_OFFLINE
    Remove-Item Env:HF_HUB_OFFLINE -ErrorAction SilentlyContinue
    try {
        uvx --python 3.12 --torch-backend=cu128 --from muscriptor python -c "from huggingface_hub import snapshot_download, hf_hub_download; print('Downloading MuScriptor-large...'); snapshot_download('MuScriptor/muscriptor-large'); print('Pre-warming HF beat_this asset...'); hf_hub_download('MuScriptor/assets', 'beat_this-final0.ckpt'); print('MUSCRIPTOR_CACHE_READY')"
        uvx --python 3.12 --torch-backend=cu128 --from muscriptor python -c "from beat_this.inference import Audio2Beats; Audio2Beats(checkpoint_path='final0', device='cpu'); print('BEAT_THIS_TORCH_CACHE_READY')"
    } catch {
        Write-Host "[WARN] Route 1 模型预热未完全成功（可能是网络/HuggingFace 限制），可稍后联网重跑 .\setup.ps1 -SkipModels" -ForegroundColor Yellow
    } finally {
        if ($null -ne $prevOffline) { $env:HF_HUB_OFFLINE = $prevOffline }
    }
}

Write-Host ">>> 验证 CUDA..." -ForegroundColor Cyan
& "$Root\.venv\Scripts\python.exe" -c "import torch; print('torch:', torch.__version__, '| cuda:', torch.cuda.is_available(), '| gpu:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'CPU')"

$sampleAudio = Join-Path $Root "examples\shell_the_quiet_guardian\Shell_the_Quiet_Guardian_original.mp3"
if (Test-Path -LiteralPath $sampleAudio) {
    Write-Host ">>> 运行 1 秒环境自检 (--dry-run)..." -ForegroundColor Cyan
    & "$Root\.venv\Scripts\python.exe" "$Root\scripts\cli.py" --input $sampleAudio --dry-run
}

Write-Host ""
Write-Host "=== 部署完成！ ===" -ForegroundColor Green
Write-Host "最快上手（双击 / 拖放）：直接把 .mp3/.wav/.flac 拖到 transcribe_drop.bat 上即可"
Write-Host "内置示例端到端自检（约 86s，12GB GPU 实测）："
Write-Host '  .\.venv\Scripts\python.exe .\scripts\cli.py --profile chamber --input ".\examples\shell_the_quiet_guardian\Shell_the_Quiet_Guardian_original.mp3" --output-dir ".\output\self_check_shell" --title "Shell, the Quiet Guardian" --audio-guided-clean --export-daw-midi'
Write-Host "遇到问题请查看：docs\FAQ.md"
