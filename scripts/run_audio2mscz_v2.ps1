<#
.SYNOPSIS
  DzScore PowerShell 兼容入口（100% 向后兼容旧版 audio2mscz_v2 参数，并透传全部能力给 scripts\cli.py）。
.DESCRIPTION
  建议在自动化/WorkBuddy 环境下直接调用：
    .\.venv\Scripts\python.exe .\scripts\cli.py --route route1 --input ...
  也可继续使用本 PowerShell 脚本（若系统禁用脚本签名，可加 -ExecutionPolicy Bypass）。
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $false)]
    [ValidateSet("route1", "route2")]
    [string]$Route = "route1",

    [Parameter(Mandatory = $true)]
    [string]$InputFile,

    [Parameter(Mandatory = $false)]
    [string]$OutputDir = "",

    [Parameter(Mandatory = $false)]
    [string]$LogDir = "",

    [Parameter(Mandatory = $false)]
    [ValidateSet("", "chamber", "jazz", "leadsheet", "pop")]
    [string]$Profile = "",

    [Parameter(Mandatory = $false)]
    [string]$Title = "",

    [Parameter(Mandatory = $false)]
    [string]$Subtitle = "",

    [Parameter(Mandatory = $false)]
    [string]$Composer = "",

    # Route 1 (direct MuScriptor) instruments
    [Parameter(Mandatory = $false)]
    [string]$Instruments = "acoustic_piano,cello",

    # Route 2 (separated 'other' stem) allowed instruments hint
    [Parameter(Mandatory = $false)]
    [string]$OtherInstruments = "string_ensemble,acoustic_guitar",

    # Configurable output bundle! Default = full 4-piece deliverable
    [Parameter(Mandatory = $false)]
    [string]$Outputs = "mscz,musicxml,mid,pdf",

    # Tempo & Quantization (now applies cleanly to BOTH Route 1 & Route 2!)
    [Parameter(Mandatory = $false)]
    [ValidateSet("auto", "fixed", "map")]
    [string]$TempoMode = "auto",

    [Parameter(Mandatory = $false)]
    [double]$BeatScale = 1.0,

    [Parameter(Mandatory = $false)]
    [double]$FillGaps = 0.25,

    [Parameter(Mandatory = $false)]
    [int]$QuantizeGrid = 0,

    [Parameter(Mandatory = $false)]
    [double]$QuantizeStrength = 1.0,

    [Parameter(Mandatory = $false)]
    [switch]$TrimLeadingBars,

    [Parameter(Mandatory = $false)]
    [double]$Bpm = 0.0,

    [Parameter(Mandatory = $false)]
    [int]$BeatsPerBar = 0,

    [Parameter(Mandatory = $false)]
    [double]$FirstDownbeat = -1.0,

    # Playability, Key/Chords & Audio-guided cleaning
    [Parameter(Mandatory = $false)]
    [ValidateSet("basic", "playable")]
    [string]$PolishLevel = "playable",

    [Parameter(Mandatory = $false)]
    [switch]$AudioGuidedClean,

    [Parameter(Mandatory = $false)]
    [switch]$MergeChords,

    [Parameter(Mandatory = $false)]
    [switch]$TrimTails,

    [Parameter(Mandatory = $false)]
    [switch]$ExportDawMidi,

    [Parameter(Mandatory = $false)]
    [switch]$AddChords,

    [Parameter(Mandatory = $false)]
    [switch]$DisableAutoKey,

    [Parameter(Mandatory = $false)]
    [string]$Key = "",

    [Parameter(Mandatory = $false)]
    [int]$TargetVelocity = 80,

    [Parameter(Mandatory = $false)]
    [int]$DrumVelocity = 52,

    [Parameter(Mandatory = $false)]
    [int]$VocalProgram = 53,

    [Parameter(Mandatory = $false)]
    [int]$OtherProgram = 48,

    [Parameter(Mandatory = $false)]
    [string]$ExcludeStems = "",

    [Parameter(Mandatory = $false)]
    [switch]$DisableVocalMono,

    [Parameter(Mandatory = $false)]
    [switch]$DisableBassLowest,

    [Parameter(Mandatory = $false)]
    [string]$TempoLabel = "",

    [Parameter(Mandatory = $false)]
    [switch]$IncludeDrums,

    [Parameter(Mandatory = $false)]
    [switch]$SkipSeparation,

    # Engraving, Performance & Resume
    [Parameter(Mandatory = $false)]
    [ValidateSet("a4", "letter")]
    [string]$Page = "a4",

    [Parameter(Mandatory = $false)]
    [switch]$KeepPartsPdf,

    [Parameter(Mandatory = $false)]
    [switch]$FastPreview,

    [Parameter(Mandatory = $false)]
    [switch]$CleanWork,

    [Parameter(Mandatory = $false)]
    [switch]$Resume,

    [Parameter(Mandatory = $false)]
    [switch]$StrictAudit,

    [Parameter(Mandatory = $false)]
    [switch]$JsonEvents,

    [Parameter(Mandatory = $false)]
    [string]$MuseScorePath = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$WorkspaceRoot = Split-Path -Parent $ScriptDir
$VenvPy = Join-Path $WorkspaceRoot ".venv\Scripts\python.exe"
$CliPy = Join-Path $ScriptDir "cli.py"

if (-not (Test-Path -LiteralPath $VenvPy)) {
    Write-Error "Virtual environment python not found: $VenvPy (run .\setup.ps1 first)"
    exit 1
}

$cliArgs = @(
    $CliPy,
    "--route", $Route,
    "--input", $InputFile,
    "--instruments", $Instruments,
    "--other-instruments", $OtherInstruments,
    "--outputs", $Outputs,
    "--tempo-mode", $TempoMode,
    "--beat-scale", "$BeatScale",
    "--fill-gaps", "$FillGaps",
    "--grid", "$QuantizeGrid",
    "--quantize-strength", "$QuantizeStrength",
    "--polish-level", $PolishLevel,
    "--target-velocity", "$TargetVelocity",
    "--drum-velocity", "$DrumVelocity",
    "--vocal-program", "$VocalProgram",
    "--other-program", "$OtherProgram",
    "--page", $Page
)

if (-not [string]::IsNullOrWhiteSpace($Profile))       { $cliArgs += @("--profile", $Profile) }
if (-not [string]::IsNullOrWhiteSpace($OutputDir))     { $cliArgs += @("--output-dir", $OutputDir) }
if (-not [string]::IsNullOrWhiteSpace($LogDir))        { $cliArgs += @("--log-dir", $LogDir) }
if (-not [string]::IsNullOrWhiteSpace($Title))         { $cliArgs += @("--title", $Title) }
if (-not [string]::IsNullOrWhiteSpace($Subtitle))      { $cliArgs += @("--subtitle", $Subtitle) }
if (-not [string]::IsNullOrWhiteSpace($Composer))      { $cliArgs += @("--composer", $Composer) }
if (-not [string]::IsNullOrWhiteSpace($ExcludeStems))  { $cliArgs += @("--exclude-stems", $ExcludeStems) }
if (-not [string]::IsNullOrWhiteSpace($TempoLabel))    { $cliArgs += @("--tempo-label", $TempoLabel) }
if (-not [string]::IsNullOrWhiteSpace($Key))           { $cliArgs += @("--key", $Key) }
if (-not [string]::IsNullOrWhiteSpace($MuseScorePath)) { $cliArgs += @("--musescore-path", $MuseScorePath) }
if ($Bpm -gt 0.0)          { $cliArgs += @("--bpm", "$Bpm") }
if ($BeatsPerBar -gt 0)    { $cliArgs += @("--beats-per-bar", "$BeatsPerBar") }
if ($FirstDownbeat -ge 0.0){ $cliArgs += @("--first-downbeat", "$FirstDownbeat") }

if ($TrimLeadingBars)   { $cliArgs += "--trim-leading-bars" }
if ($AudioGuidedClean)  { $cliArgs += "--audio-guided-clean" }
if ($MergeChords)       { $cliArgs += "--merge-chords" }
if ($TrimTails)         { $cliArgs += "--trim-tails" }
if ($ExportDawMidi)     { $cliArgs += "--export-daw-midi" }
if ($AddChords)         { $cliArgs += "--add-chords" }
if ($DisableAutoKey)    { $cliArgs += "--no-auto-key" }
if ($DisableVocalMono)  { $cliArgs += "--disable-vocal-mono" }
if ($DisableBassLowest) { $cliArgs += "--disable-bass-lowest" }
if ($IncludeDrums)      { $cliArgs += "--include-drums" }
if ($SkipSeparation)    { $cliArgs += "--skip-separation" }
if ($KeepPartsPdf)      { $cliArgs += "--keep-parts-pdf" }
if ($FastPreview)       { $cliArgs += "--fast-preview" }
if ($CleanWork)         { $cliArgs += "--clean-work" }
if ($Resume)            { $cliArgs += "--resume" }
if ($StrictAudit)       { $cliArgs += "--strict-audit" }
if ($JsonEvents)        { $cliArgs += "--json-events" }

& $VenvPy @cliArgs
exit $LASTEXITCODE
