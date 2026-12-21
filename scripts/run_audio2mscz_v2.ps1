[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("route1", "route2")]
    [string]$Route,

    [Parameter(Mandatory = $true)]
    [string]$InputFile,

    [Parameter(Mandatory = $false)]
    [string]$OutputDir = "",

    [Parameter(Mandatory = $false)]
    [string]$Title = "",

    [Parameter(Mandatory = $false)]
    [string]$Subtitle = "",

    [Parameter(Mandatory = $false)]
    [string]$Composer = "DoctorZhang",

    # Route 1 (direct MuScriptor) instruments
    [Parameter(Mandatory = $false)]
    [string]$Instruments = "acoustic_piano,cello",

    # Route 2 (separated 'other' stem) allowed instruments hint
    [Parameter(Mandatory = $false)]
    [string]$OtherInstruments = "string_ensemble,acoustic_guitar",

    # Configurable output bundle! Default = full 4-piece deliverable (3-piece editable + PDF)
    [Parameter(Mandatory = $false)]
    [string]$Outputs = "mscz,musicxml,mid,pdf",

    [Parameter(Mandatory = $false)]
    [double]$BeatScale = 1.0,

    [Parameter(Mandatory = $false)]
    [double]$FillGaps = 0.25,

    [Parameter(Mandatory = $false)]
    [int]$QuantizeGrid = 4,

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

    [Parameter(Mandatory = $false)]
    [string]$MuseScorePath = "Z:\MuseScore 4\bin\MuseScore4.exe"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$WorkspaceRoot = Split-Path -Parent $ScriptDir
$VenvPy = Join-Path $WorkspaceRoot ".venv\Scripts\python.exe"
$TranskunExe = Join-Path $WorkspaceRoot ".venv\Scripts\transkun.exe"
$ModelDir = Join-Path $WorkspaceRoot "models"

if ([string]::IsNullOrWhiteSpace($OutputDir)) {
    $baseName = [System.IO.Path]::GetFileNameWithoutExtension($InputFile)
    $OutputDir = Join-Path $WorkspaceRoot "output\$baseName"
}
if ([string]::IsNullOrWhiteSpace($Title)) {
    $Title = [System.IO.Path]::GetFileNameWithoutExtension($InputFile)
}
$SafeTitle = ($Title -replace '[<>:"/\\|?*]', '_').Trim()
if ([string]::IsNullOrWhiteSpace($SafeTitle)) { $SafeTitle = "Score" }

$Requested = @($Outputs.ToLower().Split(",") | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne "" })
$Excluded = @($ExcludeStems.ToLower().Split(",") | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne "" })
$WantMscz = $Requested -contains "mscz"
$WantXml  = $Requested -contains "musicxml" -or $Requested -contains "xml"
$WantMid  = $Requested -contains "mid" -or $Requested -contains "midi"
$WantPdf  = $Requested -contains "pdf"

$LogDir = Join-Path $WorkspaceRoot "logs"
New-Item -ItemType Directory -Force -Path $OutputDir, $LogDir | Out-Null
$Timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$LogFile = Join-Path $LogDir "run_v2_${Timestamp}.log"

function Write-Log {
    param([string]$Message)
    $line = "[$(Get-Date -Format 'HH:mm:ss')] $Message"
    Write-Host $line
    Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8
}

function Invoke-Logged {
    param([string]$Label, [scriptblock]$Block)
    Write-Log ">>> START: $Label"
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $out = & $Block 2>&1
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prev
    }
    $sw.Stop()
    foreach ($line in @($out)) {
        $s = "$line"
        if ($s.Length -gt 0) { Add-Content -LiteralPath $LogFile -Value $s -Encoding UTF8 }
    }
    Write-Log "<<< END: $Label | ExitCode=$code | Elapsed=$([math]::Round($sw.Elapsed.TotalSeconds, 2))s"
    return [PSCustomObject]@{ ExitCode = $code; ElapsedSec = [math]::Round($sw.Elapsed.TotalSeconds, 2) }
}

function Invoke-MuseScore {
    param([string]$Label, [string]$OutFile, [string]$InFile)
    Write-Log ">>> START: $Label"
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $proc = Start-Process -FilePath $MuseScorePath -ArgumentList "-o `"$OutFile`" `"$InFile`"" -Wait -PassThru -NoNewWindow
    $sw.Stop()
    $sec = [math]::Round($sw.Elapsed.TotalSeconds, 2)
    Write-Log "<<< END: $Label | ExitCode=$($proc.ExitCode) | Elapsed=${sec}s"
    if ($proc.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $OutFile)) {
        Write-Log "ERROR: $Label failed."
        exit 10
    }
    return [PSCustomObject]@{ Step = $Label; Sec = $sec; Exit = $proc.ExitCode }
}

$env:HF_HUB_OFFLINE = "1"
$env:PYTHONUTF8 = "1"
$env:MUSCRIPTOR_MUSESCORE = $MuseScorePath

$TotalSw = [System.Diagnostics.Stopwatch]::StartNew()
$Timings = @()

Write-Log "=== audio2mscz_v2 Start ==="
Write-Log "Route=$Route | Input=$InputFile"
Write-Log "OutputDir=$OutputDir | Outputs=$($Requested -join ',')"
Write-Log "Title=$Title | BeatScale=$BeatScale | FillGaps=$FillGaps"

if (-not (Test-Path -LiteralPath $InputFile)) { Write-Log "ERROR: InputFile not found"; exit 1 }
if (-not (Test-Path -LiteralPath $MuseScorePath)) { Write-Log "ERROR: MuseScore not found: $MuseScorePath"; exit 1 }

$PolishGeneric = Join-Path $ScriptDir "polish_score_generic.py"
$TempoScript = Join-Path $ScriptDir "extract_tempo_map.py"
$SeparateScript = Join-Path $ScriptDir "separate_stems.py"
$MergeScript = Join-Path $ScriptDir "align_and_merge.py"

$MidPath = Join-Path $OutputDir "$SafeTitle.mid"
$RawXml  = Join-Path $OutputDir "_raw.musicxml"
$FormalXml  = Join-Path $OutputDir "$SafeTitle.musicxml"
$FormalMscz = Join-Path $OutputDir "$SafeTitle.mscz"
$FormalPdf  = Join-Path $OutputDir "$SafeTitle.pdf"

$DetectedBpm = 0.0

if ($Route -eq "route1") {
    $r1Dir = Join-Path $OutputDir "_route1_muscriptor"
    New-Item -ItemType Directory -Force -Path $r1Dir | Out-Null
    $r = Invoke-Logged -Label "Route1 MuScriptor-large ($Instruments)" -Block {
        uvx --offline --python 3.12 --torch-backend=cu128 muscriptor transcribe "$InputFile" `
            --model large --device cuda --dtype bfloat16 `
            --instruments "$Instruments" `
            --tempo-map --beat-scale $BeatScale --fill-gaps $FillGaps `
            --format sheets --output "$r1Dir"
    }
    $Timings += [PSCustomObject]@{ Step = "MuScriptor route1"; Sec = $r.ElapsedSec; Exit = $r.ExitCode }
    if ($r.ExitCode -ne 0) { Write-Log "ERROR: Route1 failed"; exit 2 }
    Copy-Item -LiteralPath (Join-Path $r1Dir "score.musicxml") -Destination $RawXml -Force
    Copy-Item -LiteralPath (Join-Path $r1Dir "score.mid") -Destination $MidPath -Force
} else {
    # === ROUTE 2: Global Tempo Map + 2-Stage Separation + Targeted AMT Routing ===
    $TempoJson = Join-Path $OutputDir "tempo_map.json"
    $StemsDir = Join-Path $OutputDir "stems"
    $MidiStemsDir = Join-Path $OutputDir "midi_stems"
    New-Item -ItemType Directory -Force -Path $StemsDir, $MidiStemsDir | Out-Null

    # Step 1: Global beat_this tempo map from ORIGINAL unseparated mix (prevents drift!)
    $rt = Invoke-Logged -Label "Global beat_this Tempo Map" -Block {
        uvx --offline --python 3.12 --torch-backend=cu128 --from muscriptor python "$TempoScript" `
            --input "$InputFile" --output "$TempoJson" --device cuda --beat-scale $BeatScale
    }
    $Timings += [PSCustomObject]@{ Step = "beat_this tempo map"; Sec = $rt.ElapsedSec; Exit = $rt.ExitCode }
    if ($rt.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $TempoJson)) {
        Write-Log "ERROR: Tempo map extraction failed"
        exit 3
    }
    $TempoObj = Get-Content -LiteralPath $TempoJson -Raw -Encoding UTF8 | ConvertFrom-Json
    $DetectedBpm = [double]$TempoObj.median_bpm
    Write-Log "Global Tempo Map: median_bpm=$DetectedBpm | meter=$($TempoObj.time_signature_num)/4 | beats=$($TempoObj.beat_count)"

    # Step 2: 2-stage hybrid separation (MelBand RoFormer + HTDemucs-6s)
    $ManifestPath = Join-Path $StemsDir "stems_manifest.json"
    if (-not $SkipSeparation -or -not (Test-Path -LiteralPath $ManifestPath)) {
        $rs = Invoke-Logged -Label "2-Stage Separation (RoFormer + HTDemucs-6s)" -Block {
            & $VenvPy "$SeparateScript" --input "$InputFile" --output-dir "$StemsDir" --model-dir "$ModelDir"
        }
        $Timings += [PSCustomObject]@{ Step = "Stem separation"; Sec = $rs.ElapsedSec; Exit = $rs.ExitCode }
        if ($rs.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $ManifestPath)) {
            Write-Log "ERROR: Stem separation failed"
            exit 4
        }
    } else {
        Write-Log "Skipping separation; reusing $ManifestPath"
    }

    $Manifest = Get-Content -LiteralPath $ManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $StemSpecs = @()

    # Step 3: Targeted AMT Model Routing per active stem
    # Vocals -> MuScriptor-large locked to voice (cleanest melodic vocal line)
    if (-not ($Excluded -contains "vocals") -and $Manifest.stems.PSObject.Properties.Name -contains "vocals" -and $Manifest.stems.vocals.active) {
        $vWav = $Manifest.stems.vocals.path
        $vMid = Join-Path $MidiStemsDir "vocals.mid"
        $rv = Invoke-Logged -Label "Transcribe vocals (MuScriptor-large: voice)" -Block {
            uvx --offline --python 3.12 --torch-backend=cu128 muscriptor transcribe "$vWav" `
                --model large --device cuda --dtype bfloat16 --instruments "voice" `
                --detect-tempo false --format midi --output "$vMid"
        }
        $Timings += [PSCustomObject]@{ Step = "AMT vocals"; Sec = $rv.ElapsedSec; Exit = $rv.ExitCode }
        if (Test-Path -LiteralPath $vMid) {
            $StemSpecs += @{ name = "Vocals"; midi_path = $vMid; program = $VocalProgram; is_drum = $false; apply_fill_gaps = $true; target_velocity = [math]::Min(110, $TargetVelocity + 6) }
        }
    }

    # Piano -> Transkun V2 (specialized Semi-CRF piano model!)
    if (-not ($Excluded -contains "piano") -and $Manifest.stems.PSObject.Properties.Name -contains "piano" -and $Manifest.stems.piano.active) {
        $pWav = $Manifest.stems.piano.path
        $pMid = Join-Path $MidiStemsDir "piano.mid"
        $rp = Invoke-Logged -Label "Transcribe piano (Transkun V2)" -Block {
            & $TranskunExe "$pWav" "$pMid" --device cuda
        }
        $Timings += [PSCustomObject]@{ Step = "AMT piano (Transkun)"; Sec = $rp.ElapsedSec; Exit = $rp.ExitCode }
        if (Test-Path -LiteralPath $pMid) {
            $StemSpecs += @{ name = "Piano"; midi_path = $pMid; program = 0; is_drum = $false; apply_fill_gaps = $false; target_velocity = $TargetVelocity }
        }
    }

    # Guitar -> MuScriptor-large locked to acoustic/electric guitar
    if (-not ($Excluded -contains "guitar") -and $Manifest.stems.PSObject.Properties.Name -contains "guitar" -and $Manifest.stems.guitar.active) {
        $gWav = $Manifest.stems.guitar.path
        $gMid = Join-Path $MidiStemsDir "guitar.mid"
        $rg = Invoke-Logged -Label "Transcribe guitar (MuScriptor-large: acoustic/electric)" -Block {
            uvx --offline --python 3.12 --torch-backend=cu128 muscriptor transcribe "$gWav" `
                --model large --device cuda --dtype bfloat16 `
                --instruments "acoustic_guitar,clean_electric_guitar,distorted_electric_guitar" `
                --detect-tempo false --format midi --output "$gMid"
        }
        $Timings += [PSCustomObject]@{ Step = "AMT guitar"; Sec = $rg.ElapsedSec; Exit = $rg.ExitCode }
        if (Test-Path -LiteralPath $gMid) {
            $StemSpecs += @{ name = "Guitar"; midi_path = $gMid; program = 27; is_drum = $false; apply_fill_gaps = $false; target_velocity = [math]::Max(40, $TargetVelocity - 6) }
        }
    }

    # Bass -> MuScriptor-large locked to acoustic/electric bass
    if (-not ($Excluded -contains "bass") -and $Manifest.stems.PSObject.Properties.Name -contains "bass" -and $Manifest.stems.bass.active) {
        $bWav = $Manifest.stems.bass.path
        $bMid = Join-Path $MidiStemsDir "bass.mid"
        $rb = Invoke-Logged -Label "Transcribe bass (MuScriptor-large: bass)" -Block {
            uvx --offline --python 3.12 --torch-backend=cu128 muscriptor transcribe "$bWav" `
                --model large --device cuda --dtype bfloat16 --instruments "electric_bass,acoustic_bass" `
                --detect-tempo false --format midi --output "$bMid"
        }
        $Timings += [PSCustomObject]@{ Step = "AMT bass"; Sec = $rb.ElapsedSec; Exit = $rb.ExitCode }
        if (Test-Path -LiteralPath $bMid) {
            $StemSpecs += @{ name = "Bass"; midi_path = $bMid; program = 33; is_drum = $false; apply_fill_gaps = $true; target_velocity = [math]::Max(40, $TargetVelocity - 10) }
        }
    }

    # Other (strings/synth/winds) -> MuScriptor-large locked to OtherInstruments
    if (-not ($Excluded -contains "other") -and $Manifest.stems.PSObject.Properties.Name -contains "other" -and $Manifest.stems.other.active) {
        $oWav = $Manifest.stems.other.path
        $oMid = Join-Path $MidiStemsDir "other.mid"
        $ro = Invoke-Logged -Label "Transcribe other (MuScriptor-large: $OtherInstruments)" -Block {
            uvx --offline --python 3.12 --torch-backend=cu128 muscriptor transcribe "$oWav" `
                --model large --device cuda --dtype bfloat16 --instruments "$OtherInstruments" `
                --detect-tempo false --format midi --output "$oMid"
        }
        $Timings += [PSCustomObject]@{ Step = "AMT other"; Sec = $ro.ElapsedSec; Exit = $ro.ExitCode }
        if (Test-Path -LiteralPath $oMid) {
            $StemSpecs += @{ name = "Strings / Other"; midi_path = $oMid; program = $OtherProgram; is_drum = $false; apply_fill_gaps = $false; target_velocity = $TargetVelocity }
        }
    }

    # Drums (optional) -> MuScriptor-large locked to drums
    if ($IncludeDrums -and -not ($Excluded -contains "drums") -and $Manifest.stems.PSObject.Properties.Name -contains "drums" -and $Manifest.stems.drums.active) {
        $dWav = $Manifest.stems.drums.path
        $dMid = Join-Path $MidiStemsDir "drums.mid"
        $rd = Invoke-Logged -Label "Transcribe drums (MuScriptor-large: drums)" -Block {
            uvx --offline --python 3.12 --torch-backend=cu128 muscriptor transcribe "$dWav" `
                --model large --device cuda --dtype bfloat16 --instruments "drums" `
                --detect-tempo false --format midi --output "$dMid"
        }
        $Timings += [PSCustomObject]@{ Step = "AMT drums"; Sec = $rd.ElapsedSec; Exit = $rd.ExitCode }
        if (Test-Path -LiteralPath $dMid) {
            $StemSpecs += @{ name = "Drums"; midi_path = $dMid; program = 0; is_drum = $true; apply_fill_gaps = $false; target_velocity = $DrumVelocity }
        }
    }

    if ($StemSpecs.Count -eq 0) {
        Write-Log "ERROR: No active stems were transcribed."
        exit 5
    }

    # Step 4: Align ALL stems to the ONE global tempo map & merge to multi-track MIDI
    $StemsSpecPath = Join-Path $MidiStemsDir "stems_to_merge.json"
    ConvertTo-Json -InputObject @($StemSpecs) -Depth 5 | Set-Content -LiteralPath $StemsSpecPath -Encoding UTF8

    $mergeArgs = @(
        "$MergeScript",
        "--tempo-json", "$TempoJson",
        "--stems-json", "$StemsSpecPath",
        "--output-mid", "$MidPath",
        "--quantize-grid", "$QuantizeGrid",
        "--fill-gaps", "$FillGaps",
        "--target-velocity", "$TargetVelocity",
        "--drum-velocity", "$DrumVelocity"
    )
    if (-not $DisableVocalMono) { $mergeArgs += "--vocal-mono" }
    if (-not $DisableBassLowest) { $mergeArgs += "--bass-lowest" }

    $rm = Invoke-Logged -Label "Align & merge stems to global tempo map" -Block {
        & $VenvPy @mergeArgs
    }
    $Timings += [PSCustomObject]@{ Step = "Align & merge MIDI"; Sec = $rm.ElapsedSec; Exit = $rm.ExitCode }
    if ($rm.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $MidPath)) {
        Write-Log "ERROR: MIDI merge failed."
        exit 6
    }

    # Step 5: MuseScore 4 converts aligned multi-track MIDI -> raw MusicXML
    if ($WantXml -or $WantMscz -or $WantPdf) {
        $Timings += Invoke-MuseScore -Label "MuseScore MID->XML" -OutFile $RawXml -InFile $MidPath
    }
}

# Step 6: Generic MusicXML polish + configurable final bundle export
if ($WantXml -or $WantMscz -or $WantPdf) {
    $polishArgs = @(
        "$PolishGeneric",
        "--input", "$RawXml",
        "--output", "$FormalXml",
        "--title", "$Title",
        "--composer", "$Composer",
        "--bpm", "$DetectedBpm"
    )
    if (-not [string]::IsNullOrWhiteSpace($Subtitle)) {
        $polishArgs += @("--subtitle", "$Subtitle")
    }
    if (-not [string]::IsNullOrWhiteSpace($TempoLabel)) {
        $polishArgs += @("--tempo-label", "$TempoLabel")
    }
    $rp2 = Invoke-Logged -Label "polish_score_generic.py" -Block {
        & $VenvPy @polishArgs
    }
    $Timings += [PSCustomObject]@{ Step = "polish_score_generic"; Sec = $rp2.ElapsedSec; Exit = $rp2.ExitCode }
    if ($rp2.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $FormalXml)) {
        Write-Log "ERROR: polish_score_generic.py failed."
        exit 7
    }
}

if ($WantMscz -or $WantPdf) {
    $Timings += Invoke-MuseScore -Label "MuseScore XML->MSCZ" -OutFile $FormalMscz -InFile $FormalXml
}
if ($WantPdf) {
    $Timings += Invoke-MuseScore -Label "MuseScore MSCZ->PDF" -OutFile $FormalPdf -InFile $FormalMscz
}

# Clean up intermediate/unrequested outputs cleanly (move to OutputDir\_tmp or delete only unrequested export)
$FinalList = @()
if ($WantMscz -and (Test-Path -LiteralPath $FormalMscz)) { $FinalList += $FormalMscz }
if ($WantXml  -and (Test-Path -LiteralPath $FormalXml))  { $FinalList += $FormalXml }
if ($WantMid  -and (Test-Path -LiteralPath $MidPath))    { $FinalList += $MidPath }
if ($WantPdf  -and (Test-Path -LiteralPath $FormalPdf))  { $FinalList += $FormalPdf }

$TotalSw.Stop()
Write-Log "=== SUMMARY: TIMINGS ==="
foreach ($t in $Timings) {
    Write-Log ("  {0,-26} : {1,6:N2}s (Exit={2})" -f $t.Step, $t.Sec, $t.Exit)
}
Write-Log ("  {0,-26} : {1,6:N2}s" -f "TOTAL", $TotalSw.Elapsed.TotalSeconds)

Write-Log "=== SUMMARY: FINAL DELIVERABLES ($($Requested -join ',')) ==="
foreach ($f in $FinalList) {
    $fi = Get-Item -LiteralPath $f
    Write-Log ("  {0} ({1} KB)" -f $fi.FullName, [math]::Round($fi.Length / 1KB, 1))
}
Write-Log "=== audio2mscz_v2 Complete ==="
exit 0
