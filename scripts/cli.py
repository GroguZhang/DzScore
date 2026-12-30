"""Unified, Agent-ready Python CLI orchestrator for DzScore.

Solves PowerShell ExecutionPolicy friction, isolates logs/temp artifacts inside <OutputDir>,
implements idempotent SHA-256 resume manifests, emits structured run_report.json (and optional
NDJSON --json-events), and integrates all P0 + P1 upgrades with zero new dependencies:
- Route 1: MuScriptor-large direct (--tempo-mode auto|fixed|map, native --grid/--quantize-strength/
  --trim-leading-bars/--bpm/--beats-per-bar/--first-downbeat, single controlled MuseScore -M import)
- Route 2: beat_this regularized linear-fit tempo map + RoFormer/HTDemucs-6s + single-load batch
  MuScriptor + Transkun V2 + bar-line-simplified reversible Timeline + dual Score/DAW MIDI export
- Audio-guided cleaning (WAV 60ms RMS velocity, +/-4s dual-threshold ghost filter, vocal harmonic
  spectral verification before jump filter, playable mono/guitar caps)
- Unified MusicXML polish (all-35-instrument <dynamics>, piano clef lock, part-name dedup,
  auto key signature + transposing respelling, optional <harmony> chords, A4 page layout)
- Built-in MIDI + MusicXML + Audio-offset QA gate (audit_midi.py)
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from audio_guided_clean import clean_midi_file  # noqa: E402
from audit_midi import audit_midi  # noqa: E402
from musescore_runner import (  # noqa: E402
    MuseScoreError,
    build_midi_import_options,
    convert_file,
    export_part_pdfs,
    find_musescore,
    find_notation_backend,
    set_mscx_page_size,
)
from polish_score_generic import polish_musicxml  # noqa: E402

SCHEMA_VERSION = 2
WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}

PROFILES: dict[str, dict[str, Any]] = {
    "chamber": {
        "route": "route1",
        "instruments": "acoustic_piano,cello",
        "polish_level": "playable",
        "audio_guided_clean": True,
        "add_chords": False,
    },
    "jazz": {
        "route": "route1",
        "instruments": "electric_piano,electric_bass,soprano_and_alto_sax,drums",
        "polish_level": "playable",
        "audio_guided_clean": True,
        "add_chords": True,
    },
    "leadsheet": {
        "route": "route1",
        "instruments": "voice,acoustic_piano,electric_bass",
        "polish_level": "playable",
        "audio_guided_clean": True,
        "add_chords": True,
    },
    "pop": {
        "route": "route2",
        "polish_level": "playable",
        "audio_guided_clean": True,
        "add_chords": True,
    },
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def safe_filename(title: str) -> str:
    val = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title).strip(" .")
    if not val or val.upper() in WINDOWS_RESERVED:
        val = f"_{val}" if val else "Score"
    return val[:120].rstrip(" .") or "Score"


def creation_flags() -> int:
    return int(getattr(subprocess, "CREATE_NO_WINDOW", 0)) if os.name == "nt" else 0


class Logger:
    def __init__(self, log_file: Path, json_events: bool = False) -> None:
        self.log_file = log_file
        self.json_events = json_events
        log_file.parent.mkdir(parents=True, exist_ok=True)

    def info(self, msg: str, *, stage: str | None = None, progress: float | None = None) -> None:
        ts = dt.datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        with self.log_file.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        if self.json_events:
            ev: dict[str, Any] = {"type": "log", "time": ts, "message": msg}
            if stage:
                ev["stage"] = stage
            if progress is not None:
                ev["progress"] = round(progress, 3)
            print(json.dumps(ev, ensure_ascii=False), flush=True)
        else:
            print(line, flush=True)

    def write_raw(self, text: str) -> None:
        if not text:
            return
        with self.log_file.open("a", encoding="utf-8") as fh:
            fh.write(text)
            if not text.endswith("\n"):
                fh.write("\n")


def run_cmd(cmd: list[str], *, env: dict[str, str], logger: Logger, label: str) -> tuple[int, float]:
    logger.info(f">>> START: {label}", stage=label)
    t0 = time.monotonic()
    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        creationflags=creation_flags(),
    )
    elapsed = round(time.monotonic() - t0, 2)
    logger.write_raw(proc.stdout or "")
    logger.info(f"<<< END: {label} | ExitCode={proc.returncode} | Elapsed={elapsed}s", stage=label)
    return proc.returncode, elapsed


def compute_fingerprint(input_path: Path, args_dict: dict[str, Any]) -> str:
    keys_for_fp = [
        "route", "instruments", "other_instruments", "exclude_stems", "include_drums",
        "tempo_mode", "beat_scale", "fill_gaps", "grid", "quantize_strength", "trim_leading_bars",
        "bpm", "beats_per_bar", "first_downbeat", "polish_level", "auto_key", "key",
        "add_chords", "audio_guided_clean", "export_daw_midi", "fast_preview", "page",
        "target_velocity", "drum_velocity", "vocal_program", "other_program",
        "disable_vocal_mono", "disable_bass_lowest", "outputs", "keep_parts_pdf",
    ]
    payload = {
        "schema": SCHEMA_VERSION,
        "source_size": input_path.stat().st_size,
        "source_sha256": sha256_file(input_path),
        "options": {k: args_dict.get(k) for k in keys_for_fp},
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def check_resumable(report_path: Path, expected_fp: str, out_dir: Path) -> dict[str, Any] | None:
    if not report_path.is_file():
        return None
    try:
        rep = json.loads(report_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if rep.get("schema_version") != SCHEMA_VERSION or rep.get("status") not in {"succeeded", "audit_warn"}:
        return None
    if rep.get("fingerprint") != expected_fp:
        return None
    artifacts = rep.get("artifacts") or []
    if not artifacts:
        return None
    for art in artifacts:
        p = out_dir / art["path"]
        if not p.is_file() or p.stat().st_size != art["size"] or sha256_file(p) != art["sha256"]:
            return None
    return rep


def _find_tool(name: str, env_var: str, extra_candidates: list[Path]) -> Path | None:
    """Resolve an external executable from env override -> PATH -> common install locations."""
    override = os.environ.get(env_var, "").strip()
    if override:
        p = Path(override).expanduser()
        if p.is_file():
            return p.resolve()
    which_hit = shutil.which(name)
    if which_hit:
        return Path(which_hit).resolve()
    for cand in extra_candidates:
        if cand.is_file():
            return cand.resolve()
    return None


def _detect_uvx() -> Path | None:
    home = Path.home()
    return _find_tool(
        "uvx",
        "UVX_PATH",
        [
            home / ".local" / "bin" / "uvx.exe",
            home / ".local" / "bin" / "uvx",
            home / ".cargo" / "bin" / "uvx.exe",
            home / ".cargo" / "bin" / "uvx",
        ],
    )


def _detect_ffmpeg() -> Path | None:
    home = Path.home()
    cands: list[Path] = [
        home / "scoop" / "shims" / "ffmpeg.exe",
        Path(r"C:\ProgramData\chocolatey\bin\ffmpeg.exe"),
        Path(r"C:\ffmpeg\bin\ffmpeg.exe"),
    ]
    winget_root = home / "AppData" / "Local" / "Microsoft" / "WinGet" / "Packages"
    if winget_root.is_dir():
        for pkg in sorted(winget_root.glob("Gyan.FFmpeg*"), reverse=True):
            cands.extend(sorted(pkg.glob("**/bin/ffmpeg.exe"), reverse=True))
    return _find_tool("ffmpeg", "FFMPEG_PATH", cands)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="DzScore unified Python CLI (Audio -> Playable MuseScore 4 Score + MIDI + PDF + JSON Report)."
    )
    p.add_argument("--config", default=None, help="Optional JSON file providing default CLI options")
    p.add_argument("--profile", choices=sorted(PROFILES.keys()), default=None, help="Preset profile (chamber|jazz|leadsheet|pop)")
    p.add_argument("--route", choices=["route1", "route2"], default="route1")
    p.add_argument("--input", dest="input_file", required=True, help="Input audio file (.wav/.mp3/.flac)")
    p.add_argument("--output-dir", default="", help="Output directory (default: <repo>/output/<stem>)")
    p.add_argument("--log-dir", default="", help="Log directory (default: <output-dir>/_logs; never pollutes repo)")
    p.add_argument("--title", default="")
    p.add_argument("--subtitle", default="")
    p.add_argument("--composer", default="", help="Optional composer credit shown on score")
    p.add_argument("--outputs", default="mscz,musicxml,mid,pdf", help="Comma-separated deliverables")
    p.add_argument("--instruments", default="acoustic_piano,cello", help="Route 1 MuScriptor instrument whitelist")
    p.add_argument("--other-instruments", default="string_ensemble,acoustic_guitar", help="Route 2 'other' stem hint")
    p.add_argument("--exclude-stems", default="", help="Route 2 stems to skip (e.g. guitar)")
    p.add_argument("--include-drums", action="store_true", help="Route 2 include drums stem")
    p.add_argument("--skip-separation", action="store_true", help="Route 2 reuse existing stems_manifest.json")

    # Tempo & quantization (now passed cleanly to BOTH Route 1 and Route 2!)
    p.add_argument("--tempo-mode", choices=["auto", "fixed", "map"], default="auto", help="auto=MuScriptor steady check, fixed=single BPM, map=tempo map")
    p.add_argument("--beat-scale", type=float, default=1.0)
    p.add_argument("--fill-gaps", type=float, default=0.25)
    p.add_argument("--grid", type=int, default=0, help="Steps per beat (0=auto in Route 1 / 4 in Route 2; 4=16th, 3=triplet, 12=mixed)")
    p.add_argument("--quantize-strength", type=float, default=1.0)
    p.add_argument("--trim-leading-bars", action="store_true")
    p.add_argument("--bpm", type=float, default=None, help="Explicit BPM override")
    p.add_argument("--beats-per-bar", type=int, default=None, help="Explicit meter numerator (n/4)")
    p.add_argument("--first-downbeat", type=float, default=None, help="Explicit first downbeat time (sec)")
    p.add_argument("--tempo-label", default="")

    # Velocity & Playability & Key/Chords
    p.add_argument("--polish-level", choices=["basic", "playable"], default="playable")
    p.add_argument("--audio-guided-clean", action="store_true", help="Reconstruct velocity from audio 60ms RMS + local ghost filter + vocal spectral check")
    p.add_argument("--merge-chords", action="store_true", help="Align near-simultaneous piano/guitar chord onsets")
    p.add_argument("--trim-tails", action="store_true", help="Pitch-aware reverb tail trimming")
    p.add_argument("--export-daw-midi", action="store_true", help="Also emit <Title>_daw.mid (same cleaned notes, raw onset timing)")
    p.add_argument("--no-auto-key", action="store_true", help="Disable automatic key signature detection & respelling")
    p.add_argument("--key", default="", help="Explicit key override (e.g. 'F minor', 'Bb')")
    p.add_argument("--add-chords", action="store_true", help="Write detected <harmony> chord symbols into MusicXML")
    p.add_argument("--target-velocity", type=int, default=80)
    p.add_argument("--drum-velocity", type=int, default=52)
    p.add_argument("--vocal-program", type=int, default=53)
    p.add_argument("--other-program", type=int, default=48)
    p.add_argument("--disable-vocal-mono", action="store_true")
    p.add_argument("--disable-bass-lowest", action="store_true")

    # Engraving, Performance, Resume & WorkBuddy
    p.add_argument(
        "--backend",
        choices=["musescore", "bscore", "auto"],
        default="musescore",
        help="Notation CLI backend (default: musescore; bscore/auto are experimental)",
    )
    p.add_argument("--musescore-path", default="", help="Optional explicit MuseScore4.exe or bscore.exe path (auto-detected if empty)")
    p.add_argument("--page", choices=["a4", "letter"], default="a4")
    p.add_argument("--keep-parts-pdf", action="store_true", help="Export per-instrument part PDFs from the polished score")
    p.add_argument("--fast-preview", action="store_true", help="Use --no-prelude-forcing --batch-size 4 (faster preview, lower boundary continuity)")
    p.add_argument("--clean-work", action="store_true", help="Remove intermediate _work/ directory after success")
    p.add_argument("--resume", action="store_true", help="Skip execution if run_report.json matches SHA-256 source+options fingerprint")
    p.add_argument("--strict-audit", action="store_true", help="Exit 6 if audit_midi reports FAIL")
    p.add_argument("--json-events", action="store_true", help="Emit NDJSON progress events to stdout (for Agent/WorkBuddy)")
    p.add_argument("--dry-run", action="store_true", help="Validate environment, resolve MuseScore & print execution plan without running AMT")
    return p


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    # Apply optional JSON config defaults, then preset profile defaults (explicit CLI wins)
    if args.config:
        cfg = json.loads(Path(args.config).read_text(encoding="utf-8-sig"))
        for k, v in cfg.items():
            attr = k.replace("-", "_")
            if hasattr(args, attr) and getattr(args, attr) == parser.get_default(attr):
                setattr(args, attr, v)
    if args.profile:
        for k, v in PROFILES[args.profile].items():
            if hasattr(args, k) and getattr(args, k) == parser.get_default(k):
                setattr(args, k, v)

    input_path = Path(args.input_file).expanduser().resolve()
    if not input_path.is_file():
        print(f"ERROR: Input file not found: {input_path}", file=sys.stderr)
        sys.exit(2)

    title = args.title.strip() or input_path.stem
    safe_title = safe_filename(title)
    out_dir = Path(args.output_dir).expanduser().resolve() if args.output_dir else (REPO_ROOT / "output" / input_path.stem)
    out_dir.mkdir(parents=True, exist_ok=True)
    log_dir = Path(args.log_dir).expanduser().resolve() if args.log_dir else (out_dir / "_logs")
    work_dir = out_dir / "_work"
    work_dir.mkdir(parents=True, exist_ok=True)

    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    logger = Logger(log_dir / f"run_{ts}.log", json_events=args.json_events)

    requested = {x.strip().lower() for x in args.outputs.split(",") if x.strip()}
    want_mscz = "mscz" in requested
    want_xml = ("musicxml" in requested) or ("xml" in requested)
    want_mid = ("mid" in requested) or ("midi" in requested)
    want_pdf = "pdf" in requested
    need_notation = want_mscz or want_xml or want_pdf or args.keep_parts_pdf

    # Preflight: resolve uvx & ffmpeg (supports stripped Agent PATHs via common install locations / env overrides)
    uvx_path = _detect_uvx()
    ffmpeg_path = _detect_ffmpeg()
    need_ffmpeg = bool(args.audio_guided_clean or args.route == "route2" or input_path.suffix.lower() != ".wav")

    if not args.dry_run:
        if uvx_path is None:
            logger.info(
                "ERROR: 'uvx' not found on PATH (or ~/.local/bin). Install uv or set UVX_PATH.",
                stage="preflight",
            )
            sys.exit(3)
        if need_ffmpeg and ffmpeg_path is None:
            logger.info(
                "ERROR: 'ffmpeg' not found on PATH (or WinGet/Scoop/Chocolatey). Install ffmpeg (e.g. 'winget install Gyan.FFmpeg') or set FFMPEG_PATH.",
                stage="preflight",
            )
            sys.exit(3)

    # Resolve notation backend (MuseScore 4 default; experimental BloodScore via --backend bscore|auto)
    backend_used: str = args.backend
    ms_path: Path | None = None
    ms_ver_str: str | None = None
    ms_warnings: list[str] = []
    if need_notation or args.dry_run:
        try:
            backend_used, ms_path, ms_ver, ms_warnings = find_notation_backend(
                args.backend,
                args.musescore_path or None,
            )
            ms_ver_str = ".".join(map(str, ms_ver))
            for w in ms_warnings:
                logger.info(f"[WARN] {w}", stage="preflight")
        except MuseScoreError as exc:
            logger.info(f"ERROR: {exc}", stage="preflight")
            sys.exit(3)

    args_dict = vars(args).copy()
    args_dict["auto_key"] = not args.no_auto_key
    fingerprint = compute_fingerprint(input_path, args_dict)
    report_path = out_dir / "run_report.json"

    if args.dry_run:
        plan = {
            "status": "dry_run",
            "input": str(input_path),
            "output_dir": str(out_dir),
            "log_dir": str(log_dir),
            "route": args.route,
            "profile": args.profile,
            "tempo_mode": args.tempo_mode,
            "polish_level": args.polish_level,
            "auto_key": not args.no_auto_key,
            "add_chords": args.add_chords,
            "audio_guided_clean": args.audio_guided_clean,
            "export_daw_midi": args.export_daw_midi,
            "uvx": str(uvx_path) if uvx_path else None,
            "ffmpeg": str(ffmpeg_path) if ffmpeg_path else None,
            "backend": backend_used,
            "musescore": str(ms_path) if ms_path else None,
            "musescore_version": ms_ver_str,
            "musescore_warnings": ms_warnings,
            "fingerprint": fingerprint,
        }
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        sys.exit(0)

    if args.resume:
        cached = check_resumable(report_path, fingerprint, out_dir)
        if cached is not None:
            logger.info(f"RESUME HIT: verified existing deliverables in {out_dir} (fp={fingerprint[:12]})", stage="resume", progress=1.0)
            sys.exit(0)

    total_t0 = time.monotonic()
    timings: dict[str, float] = {}

    env = os.environ.copy()
    env["HF_HUB_OFFLINE"] = "1"
    env["PYTHONUTF8"] = "1"
    local_hf = REPO_ROOT / "models" / "hf_cache"
    local_torch = REPO_ROOT / "models" / "torch_cache"
    if local_hf.is_dir() and not env.get("HF_HOME"):
        env["HF_HOME"] = str(local_hf)
    if local_torch.is_dir() and not env.get("TORCH_HOME"):
        env["TORCH_HOME"] = str(local_torch)
    local_uv = REPO_ROOT / "models" / "uv_cache"
    if local_uv.is_dir() and not env.get("UV_CACHE_DIR"):
        env["UV_CACHE_DIR"] = str(local_uv)
    if ms_path is not None:
        env["MUSCRIPTOR_MUSESCORE"] = str(ms_path)
    extra_path_dirs = [str(p.parent) for p in (uvx_path, ffmpeg_path) if p is not None]
    if extra_path_dirs:
        cur_path = env.get("PATH", "")
        env["PATH"] = os.pathsep.join(extra_path_dirs + ([cur_path] if cur_path else []))
    uvx_bin = str(uvx_path) if uvx_path is not None else "uvx"

    venv_py = str(REPO_ROOT / ".venv" / "Scripts" / "python.exe")
    if not Path(venv_py).is_file():
        venv_py = sys.executable
    transkun_exe = str(REPO_ROOT / ".venv" / "Scripts" / "transkun.exe")
    model_dir = str(REPO_ROOT / "models")

    mid_path = out_dir / f"{safe_title}.mid"
    daw_mid_path = out_dir / f"{safe_title}_daw.mid" if args.export_daw_midi else None
    raw_xml = work_dir / "_raw.musicxml"
    formal_xml = out_dir / f"{safe_title}.musicxml"
    formal_mscz = out_dir / f"{safe_title}.mscz"
    formal_pdf = out_dir / f"{safe_title}.pdf"

    detected_bpm = float(args.bpm) if args.bpm else 0.0
    preserve_tempo_map = args.tempo_mode == "map"
    clean_report: dict[str, Any] = {}
    polish_report: dict[str, Any] = {}

    logger.info(
        f"=== DzScore Start | Route={args.route} | TempoMode={args.tempo_mode} | "
        f"Polish={args.polish_level} | AudioClean={args.audio_guided_clean} | Chords={args.add_chords} ===",
        stage="start",
        progress=0.0,
    )

    try:
        if args.route == "route1":
            # Route 1: call MuScriptor --format midi --quantize (avoids 6x redundant MuseScore calls!)
            # Optional second unquantized pass is avoided; if export_daw_midi requested we record raw MIDI first or clean directly.
            r1_raw_mid = work_dir / "route1_muscriptor.mid"
            cmd = [
                uvx_bin, "--offline", "--python", "3.12", "--torch-backend=cu128",
                "muscriptor", "transcribe", str(input_path),
                "--model", "large", "--device", "cuda", "--dtype", "bfloat16",
                "--instruments", args.instruments,
                "--beat-scale", str(args.beat_scale),
                "--fill-gaps", str(args.fill_gaps),
                "--quantize",
                "--quantize-strength", str(args.quantize_strength),
                "--format", "midi",
                "--output", str(r1_raw_mid),
            ]
            if args.tempo_mode == "fixed":
                cmd.append("--fixed-tempo")
            elif args.tempo_mode == "map":
                cmd.append("--tempo-map")
            if args.grid and args.grid > 0:
                cmd.extend(["--grid", str(args.grid)])
            if args.trim_leading_bars:
                cmd.append("--trim-leading-bars")
            if args.bpm is not None:
                cmd.extend(["--bpm", str(args.bpm)])
            if args.beats_per_bar is not None:
                cmd.extend(["--beats-per-bar", str(args.beats_per_bar)])
            if args.first_downbeat is not None:
                cmd.extend(["--first-downbeat", str(args.first_downbeat)])
            if args.fast_preview:
                cmd.extend(["--no-prelude-forcing", "--batch-size", "4"])

            rc, sec = run_cmd(cmd, env=env, logger=logger, label=f"Route1 MuScriptor-large ({args.instruments})")
            timings["muscriptor_route1"] = sec
            if rc != 0 or not r1_raw_mid.is_file():
                raise RuntimeError(f"Route 1 MuScriptor failed (exit={rc})")

            # Clean MIDI (playable rules + optional audio-guided 60ms RMS velocity & vocal spectral filter)
            t_c = time.monotonic()
            clean_report = clean_midi_file(
                r1_raw_mid,
                mid_path,
                audio_path=input_path if (args.audio_guided_clean or args.export_daw_midi) else None,
                raw_unquantized_mid=r1_raw_mid if daw_mid_path else None,
                out_daw_mid=daw_mid_path,
                audio_guided=args.audio_guided_clean,
                playable_clean=(args.polish_level == "playable"),
                solo_mono=not args.disable_vocal_mono,
                bass_mono=not args.disable_bass_lowest,
                merge_chords=args.merge_chords,
                trim_tails=args.trim_tails,
            )
            timings["clean_midi"] = round(time.monotonic() - t_c, 2)
            logger.info(f"Cleaned MIDI -> {mid_path.name} ({timings['clean_midi']}s)", stage="clean_midi", progress=0.70)

            # Check actual tempo event count in MIDI to decide XML tempo preservation cleanly
            import mido as _mido

            _m = _mido.MidiFile(str(mid_path))
            _tempos = [_mido.tempo2bpm(msg.tempo) for tr in _m.tracks for msg in tr if msg.type == "set_tempo"]
            if _tempos and detected_bpm <= 0:
                detected_bpm = float(sorted(_tempos)[len(_tempos) // 2])

        else:
            # Route 2: Global tempo map -> 2-stage separation -> Single-load batch MuScriptor + Transkun -> Align & Merge
            tempo_json = work_dir / "tempo_map.json"
            stems_dir = work_dir / "stems"
            midi_stems_dir = work_dir / "midi_stems"
            stems_dir.mkdir(parents=True, exist_ok=True)
            midi_stems_dir.mkdir(parents=True, exist_ok=True)

            rc, sec = run_cmd(
                [
                    uvx_bin, "--offline", "--python", "3.12", "--torch-backend=cu128", "--from", "muscriptor",
                    "python", str(SCRIPT_DIR / "extract_tempo_map.py"),
                    "--input", str(input_path), "--output", str(tempo_json),
                    "--device", "cuda", "--beat-scale", str(args.beat_scale),
                ],
                env=env, logger=logger, label="Global beat_this Tempo Map",
            )
            timings["beat_this_tempo"] = sec
            if rc != 0 or not tempo_json.is_file():
                raise RuntimeError("Tempo map extraction failed")
            tempo_obj = json.loads(tempo_json.read_text(encoding="utf-8-sig"))
            if detected_bpm <= 0:
                detected_bpm = float(tempo_obj.get("median_bpm", 120.0))

            manifest_path = stems_dir / "stems_manifest.json"
            if not args.skip_separation or not manifest_path.is_file():
                rc, sec = run_cmd(
                    [venv_py, str(SCRIPT_DIR / "separate_stems.py"), "--input", str(input_path), "--output-dir", str(stems_dir), "--model-dir", model_dir],
                    env=env, logger=logger, label="2-Stage Separation (RoFormer + HTDemucs-6s)",
                )
                timings["stem_separation"] = sec
                if rc != 0 or not manifest_path.is_file():
                    raise RuntimeError("Stem separation failed")

            manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            excluded = {x.strip().lower() for x in args.exclude_stems.split(",") if x.strip()}
            stems_info = manifest.get("stems", {})

            def stem_active(key: str) -> bool:
                return key not in excluded and key in stems_info and bool(stems_info[key].get("active"))

            # Batch all MuScriptor stems into ONE single-load GPU call!
            mu_jobs: list[dict[str, str]] = []
            stem_specs: list[dict[str, Any]] = []

            if stem_active("vocals"):
                v_mid = midi_stems_dir / "vocals.mid"
                mu_jobs.append({"name": "vocals", "audio_path": stems_info["vocals"]["path"], "output_mid": str(v_mid), "instruments": "voice"})
                stem_specs.append({"name": "Vocals", "midi_path": str(v_mid), "program": args.vocal_program, "is_drum": False, "apply_fill_gaps": True, "target_velocity": min(110, args.target_velocity + 6)})

            if stem_active("piano"):
                p_mid = midi_stems_dir / "piano.mid"
                rc, sec = run_cmd([transkun_exe, stems_info["piano"]["path"], str(p_mid), "--device", "cuda"], env=env, logger=logger, label="AMT piano (Transkun V2)")
                timings["amt_piano_transkun"] = sec
                if p_mid.is_file():
                    stem_specs.append({"name": "Piano", "midi_path": str(p_mid), "program": 0, "is_drum": False, "apply_fill_gaps": False, "target_velocity": args.target_velocity})

            if stem_active("guitar"):
                g_mid = midi_stems_dir / "guitar.mid"
                mu_jobs.append({"name": "guitar", "audio_path": stems_info["guitar"]["path"], "output_mid": str(g_mid), "instruments": "acoustic_guitar,clean_electric_guitar,distorted_electric_guitar"})
                stem_specs.append({"name": "Guitar", "midi_path": str(g_mid), "program": 27, "is_drum": False, "apply_fill_gaps": False, "target_velocity": max(40, args.target_velocity - 6)})

            if stem_active("bass"):
                b_mid = midi_stems_dir / "bass.mid"
                mu_jobs.append({"name": "bass", "audio_path": stems_info["bass"]["path"], "output_mid": str(b_mid), "instruments": "electric_bass,acoustic_bass"})
                stem_specs.append({"name": "Bass", "midi_path": str(b_mid), "program": 33, "is_drum": False, "apply_fill_gaps": True, "target_velocity": max(40, args.target_velocity - 10)})

            if stem_active("other"):
                o_mid = midi_stems_dir / "other.mid"
                mu_jobs.append({"name": "other", "audio_path": stems_info["other"]["path"], "output_mid": str(o_mid), "instruments": args.other_instruments})
                stem_specs.append({"name": "Strings / Other", "midi_path": str(o_mid), "program": args.other_program, "is_drum": False, "apply_fill_gaps": False, "target_velocity": args.target_velocity})

            if args.include_drums and stem_active("drums"):
                d_mid = midi_stems_dir / "drums.mid"
                mu_jobs.append({"name": "drums", "audio_path": stems_info["drums"]["path"], "output_mid": str(d_mid), "instruments": "drums"})
                stem_specs.append({"name": "Drums", "midi_path": str(d_mid), "program": 0, "is_drum": True, "apply_fill_gaps": False, "target_velocity": args.drum_velocity})

            if mu_jobs:
                jobs_json = midi_stems_dir / "muscriptor_batch_jobs.json"
                atomic_write_json(jobs_json, mu_jobs)  # type: ignore[arg-type]
                batch_cmd = [
                    uvx_bin, "--offline", "--python", "3.12", "--torch-backend=cu128", "--from", "muscriptor",
                    "python", str(SCRIPT_DIR / "batch_muscriptor_stems.py"),
                    "--jobs-json", str(jobs_json), "--model", "large", "--device", "cuda", "--dtype", "bfloat16",
                ]
                if args.fast_preview:
                    batch_cmd.append("--fast-preview")
                rc, sec = run_cmd(batch_cmd, env=env, logger=logger, label=f"Batch MuScriptor ({len(mu_jobs)} stems, single load)")
                timings["amt_muscriptor_batch"] = sec
                if rc != 0:
                    raise RuntimeError(f"Batch MuScriptor failed (exit={rc})")

            if not stem_specs:
                raise RuntimeError("No active stems were transcribed.")

            specs_path = midi_stems_dir / "stems_to_merge.json"
            specs_path.write_text(json.dumps(stem_specs, indent=2, ensure_ascii=False), encoding="utf-8")
            r2_grid = args.grid if args.grid > 0 else 4
            merged_pre = work_dir / "merged_pre_clean.mid"
            merge_cmd = [
                venv_py, str(SCRIPT_DIR / "align_and_merge.py"),
                "--tempo-json", str(tempo_json),
                "--stems-json", str(specs_path),
                "--output-mid", str(merged_pre),
                "--quantize-grid", str(r2_grid),
                "--quantize-strength", str(args.quantize_strength),
                "--fill-gaps", str(args.fill_gaps),
                "--target-velocity", str(args.target_velocity),
                "--drum-velocity", str(args.drum_velocity),
                "--tempo-mode", args.tempo_mode,
            ]
            if daw_mid_path is not None:
                merge_cmd.extend(["--out-daw-mid", str(daw_mid_path)])
            if not args.disable_vocal_mono:
                merge_cmd.append("--vocal-mono")
            if not args.disable_bass_lowest:
                merge_cmd.append("--bass-lowest")

            rc, sec = run_cmd(merge_cmd, env=env, logger=logger, label="Align & merge stems")
            timings["align_and_merge"] = sec
            if rc != 0 or not merged_pre.is_file():
                raise RuntimeError("MIDI merge failed")

            t_c = time.monotonic()
            vocal_stem_p = Path(stems_info["vocals"]["path"]) if stem_active("vocals") else None
            clean_report = clean_midi_file(
                merged_pre,
                mid_path,
                audio_path=input_path if args.audio_guided_clean else None,
                vocal_stem_path=vocal_stem_p if args.audio_guided_clean else None,
                audio_guided=args.audio_guided_clean,
                playable_clean=(args.polish_level == "playable"),
                solo_mono=not args.disable_vocal_mono,
                bass_mono=not args.disable_bass_lowest,
                merge_chords=args.merge_chords,
                trim_tails=args.trim_tails,
            )
            timings["clean_midi"] = round(time.monotonic() - t_c, 2)

        # Engraving: MIDI -> raw MusicXML (with controlled -M import options!) -> Polish -> MSCZ -> PDF
        if need_notation and ms_path is not None:
            eff_grid = args.grid if args.grid > 0 else 4
            import_xml = build_midi_import_options(
                quantized=True,
                grid_steps_per_beat=eff_grid,
                triplets=(eff_grid % 3 == 0),
                partial_strength=(0.0 < args.quantize_strength < 1.0),
            )
            timings["musescore_mid_to_xml"] = convert_file(
                ms_path, mid_path, raw_xml, midi_import_xml=import_xml, label="MIDI->MusicXML"
            )
            logger.info(f"MuseScore MIDI->XML ({timings['musescore_mid_to_xml']}s)", stage="engrave", progress=0.80)

            t_p = time.monotonic()
            polish_report = polish_musicxml(
                raw_xml,
                formal_xml,
                title=title,
                subtitle=args.subtitle,
                composer=args.composer,
                bpm=detected_bpm,
                tempo_label=args.tempo_label,
                preserve_tempo_map=preserve_tempo_map,
                polish_level=args.polish_level,
                midi_path=mid_path,
                auto_key=not args.no_auto_key,
                key_override=args.key,
                add_chords=args.add_chords,
            )
            timings["polish_musicxml"] = round(time.monotonic() - t_p, 2)
            logger.info(
                f"Polished MusicXML: key={polish_report.get('harmony', {}).get('applied_key')} "
                f"chords={polish_report.get('harmony', {}).get('chords_written', 0)} "
                f"clefs_fixed={polish_report['clef_churn_removed']} dyns={polish_report['dynamics_added']}",
                stage="polish",
                progress=0.85,
            )

            if want_mscz or want_pdf or args.keep_parts_pdf:
                # Write via uncompressed .mscx first if we want A4/Letter page geometry cleanly embedded
                tmp_mscx = work_dir / f"{safe_title}.mscx"
                timings["musescore_xml_to_mscx"] = convert_file(ms_path, formal_xml, tmp_mscx, label="XML->MSCX")
                set_mscx_page_size(tmp_mscx, args.page)
                timings["musescore_mscx_to_mscz"] = convert_file(ms_path, tmp_mscx, formal_mscz, label="MSCX->MSCZ")
                if want_pdf:
                    timings["musescore_mscz_to_pdf"] = convert_file(ms_path, formal_mscz, formal_pdf, label="MSCZ->PDF")
                if args.keep_parts_pdf:
                    parts_dir = out_dir / "parts_pdf"
                    t_pt = time.monotonic()
                    part_files = export_part_pdfs(ms_path, formal_mscz, parts_dir)
                    timings["musescore_part_pdfs"] = round(time.monotonic() - t_pt, 2)
                    logger.info(f"Exported {len(part_files)} part PDFs -> {parts_dir}", stage="parts", progress=0.93)

        # Automated QA Gate
        t_a = time.monotonic()
        audit_report = audit_midi(
            mid_path,
            xml_path=formal_xml if formal_xml.is_file() else None,
            audio_path=input_path if args.audio_guided_clean else None,
        )
        timings["audit_qa"] = round(time.monotonic() - t_a, 2)
        for msg in audit_report["fails"] + audit_report["warnings"]:
            logger.info(f"[AUDIT] {msg}", stage="audit")

        # Assemble deliverable inventory
        deliverables: list[Path] = []
        if want_mscz and formal_mscz.is_file():
            deliverables.append(formal_mscz)
        if want_xml and formal_xml.is_file():
            deliverables.append(formal_xml)
        if want_mid and mid_path.is_file():
            deliverables.append(mid_path)
        if daw_mid_path and daw_mid_path.is_file():
            deliverables.append(daw_mid_path)
        if want_pdf and formal_pdf.is_file():
            deliverables.append(formal_pdf)

        if args.clean_work and work_dir.exists():
            shutil.rmtree(work_dir, ignore_errors=True)

        total_sec = round(time.monotonic() - total_t0, 2)
        timings["total"] = total_sec
        final_status = "audit_fail" if audit_report["status"] == "fail" else ("audit_warn" if audit_report["status"] == "warn" else "succeeded")

        report_payload = {
            "schema_version": SCHEMA_VERSION,
            "status": final_status,
            "fingerprint": fingerprint,
            "timestamp": dt.datetime.now().isoformat(timespec="seconds"),
            "input": {"path": str(input_path), "size": input_path.stat().st_size},
            "options": {
                "route": args.route,
                "profile": args.profile,
                "tempo_mode": args.tempo_mode,
                "polish_level": args.polish_level,
                "audio_guided_clean": args.audio_guided_clean,
                "add_chords": args.add_chords,
                "auto_key": not args.no_auto_key,
                "export_daw_midi": args.export_daw_midi,
                "fast_preview": args.fast_preview,
            },
            "musescore": {"path": str(ms_path) if ms_path else None, "version": ms_ver_str, "warnings": ms_warnings},
            "timings_sec": timings,
            "clean_midi": clean_report,
            "polish_musicxml": polish_report,
            "audit": audit_report,
            "artifacts": [
                {
                    "path": p.relative_to(out_dir).as_posix(),
                    "ext": p.suffix.lower().lstrip("."),
                    "size": p.stat().st_size,
                    "sha256": sha256_file(p),
                }
                for p in deliverables
            ],
        }
        atomic_write_json(report_path, report_payload)

        logger.info(f"=== COMPLETE | status={final_status} | total={total_sec}s | report={report_path} ===", stage="done", progress=1.0)
        for p in deliverables:
            logger.info(f"  {p} ({round(p.stat().st_size / 1024.0, 1)} KB)")

        if args.strict_audit and audit_report["status"] == "fail":
            sys.exit(6)
        sys.exit(0)

    except Exception as exc:
        err_report = {
            "schema_version": SCHEMA_VERSION,
            "status": "failed",
            "fingerprint": fingerprint,
            "timestamp": dt.datetime.now().isoformat(timespec="seconds"),
            "error": str(exc),
            "timings_sec": timings,
        }
        atomic_write_json(report_path, err_report)
        logger.info(f"ERROR: {exc}", stage="error")
        sys.exit(4)


if __name__ == "__main__":
    main()
