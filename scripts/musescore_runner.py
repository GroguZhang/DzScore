"""Robust, headless, popup-free MuseScore 4 runner for Windows/Linux/macOS.

Engineering practices incorporated:
- Auto-detects MuseScore 4+ (explicit path -> $MUSCRIPTOR_MUSESCORE -> PATH -> standard Windows/macOS/Linux installs).
- Isolates child Qt environment so parent PyQt/GUI paths never cause Qt plugin dialogs.
- Uses Windows CREATE_NO_WINDOW and bounded timeouts with process-tree cleanup.
- Validates exit code, file existence, non-zero size, and format magic bytes.
- Warns on MuseScore 4.7.4 / 4.7.5 (known upstream Windows shutdown crash #34445, fixed in 4.7.6).
- Generates explicit -M MidiOptions XML disabling HumanPerformance / RecognizePickupBar / SimplifyDurations
  when importing already-quantized MIDI so MuseScore preserves the exact beat grid.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

MUSESCORE_ENV_VAR = "MUSCRIPTOR_MUSESCORE"
BSCORE_ENV_VAR = "BSCORE_PATH"
DEFAULT_TIMEOUT_SEC = 120.0
WARN_CRASH_VERSIONS = {(4, 7, 4), (4, 7, 5)}

_BSCORE_BINARY_NAMES = ("bscore",)
_BSCORE_FALLBACK_PATHS = (
    "/Applications/BloodScore.app/Contents/MacOS/bscore",
    "~/BloodScore/bscore.exe",
    "~/BloodScore/bscore",
)

PAGE_SIZES_IN = {
    "a4": (8.27, 11.69),
    "letter": (8.5, 11.0),
}
PAGE_MARGIN_IN = 0.59

_BINARY_NAMES = (
    "MuseScore4",
    "musescore4",
    "mscore4portable",
    "mscore",
    "musescore",
)

_FALLBACK_PATHS = (
    r"C:\Program Files\MuseScore 4\bin\MuseScore4.exe",
    r"C:\Program Files (x86)\MuseScore 4\bin\MuseScore4.exe",
    "/Applications/MuseScore 4.app/Contents/MacOS/mscore",
    "~/MuseScore.AppImage",
    "~/Applications/MuseScore.AppImage",
)

_MAGIC_BY_EXT: dict[str, bytes] = {
    ".pdf": b"%PDF-",
    ".mscz": b"PK",
    ".musicxml": b"<",
    ".xml": b"<",
    ".mscx": b"<",
}


class MuseScoreError(RuntimeError):
    """Raised when MuseScore is missing, crashes, times out, or produces invalid output."""


def creation_flags() -> int:
    if os.name == "nt":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return 0


def get_musescore_env() -> dict[str, str]:
    """Return a clean child environment so MuseScore uses its own bundled Qt runtime."""
    env = os.environ.copy()
    for var in (
        "QT_PLUGIN_PATH",
        "QT_QPA_PLATFORM_PLUGIN_PATH",
        "QT_QPA_PLATFORMTHEME",
        "QML_IMPORT_PATH",
        "QML2_IMPORT_PATH",
        "QT_QPA_PLATFORM",
        "MU_QT_QPA_PLATFORM",
    ):
        env.pop(var, None)
    if sys.platform.startswith("linux"):
        env["QT_QPA_PLATFORM"] = "offscreen"
        env["MU_QT_QPA_PLATFORM"] = "offscreen"
    elif sys.platform == "win32":
        env["QT_QPA_PLATFORM"] = "windows"
        env["MU_QT_QPA_PLATFORM"] = "windows"
    return env


def _stop_process(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def run_musescore_raw(
    binary: str | Path,
    args: list[str],
    *,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
) -> subprocess.CompletedProcess[str]:
    """Run MuseScore headless with timeout and clean environment."""
    proc = subprocess.Popen(
        [str(binary), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=get_musescore_env(),
        creationflags=creation_flags(),
    )
    deadline = time.monotonic() + timeout_sec
    while True:
        try:
            stdout, stderr = proc.communicate(timeout=0.25)
            return subprocess.CompletedProcess(
                proc.args,
                int(proc.returncode or 0),
                stdout,
                stderr,
            )
        except subprocess.TimeoutExpired:
            if time.monotonic() >= deadline:
                _stop_process(proc)
                raise MuseScoreError(
                    f"MuseScore timed out after {timeout_sec:.0f}s: {args!r}"
                )


def probe_version(binary: str | Path) -> tuple[int, ...] | None:
    path = Path(binary).expanduser()
    if not path.is_file():
        return None
    try:
        proc = run_musescore_raw(path, ["--version"], timeout_sec=30.0)
    except (OSError, MuseScoreError):
        return None
    combined = f"{proc.stdout}\n{proc.stderr}"
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", combined)
    if not m:
        return None
    return tuple(int(g) for g in m.groups() if g is not None)


def find_musescore(explicit_path: str | Path | None = None) -> tuple[Path, tuple[int, ...], list[str]]:
    """Locate a MuseScore 4+ executable. Returns (path, version_tuple, warnings)."""
    warnings: list[str] = []
    candidates: list[Path] = []

    if explicit_path:
        p = Path(explicit_path).expanduser()
        if p.is_file():
            candidates.append(p)
        else:
            warnings.append(f"Specified MuseScorePath not found ({explicit_path}); trying auto-detection.")

    env_override = os.environ.get(MUSESCORE_ENV_VAR)
    if env_override:
        p = Path(env_override).expanduser()
        if p.is_file() and p not in candidates:
            candidates.append(p)

    for name in _BINARY_NAMES:
        found = shutil.which(name)
        if found:
            p = Path(found)
            if p not in candidates:
                candidates.append(p)

    for raw in _FALLBACK_PATHS:
        p = Path(raw).expanduser()
        if p.is_file() and p not in candidates:
            candidates.append(p)

    too_old: list[str] = []
    for cand in candidates:
        ver = probe_version(cand)
        if ver is None:
            continue
        if ver[0] >= 4:
            if ver[:3] in WARN_CRASH_VERSIONS:
                vstr = ".".join(map(str, ver))
                warnings.append(
                    f"MuseScore {vstr} detected on Windows: known intermittent CLI shutdown race "
                    f"(upstream #34445, fixed in 4.7.6+). Consider upgrading if intermittent exits occur."
                )
            return cand.resolve(), ver, warnings
        too_old.append(f"{cand} (v{'.'.join(map(str, ver))})")

    msg = "MuseScore 4+ executable not found."
    if too_old:
        msg += " Found older versions: " + ", ".join(too_old)
    raise MuseScoreError(msg)


def find_bscore(explicit_path: str | Path | None = None) -> tuple[Path, tuple[int, ...], list[str]]:
    """Locate an experimental BloodScore `bscore` CLI executable.

    Returns (path, version_tuple, warnings).
    """
    warnings: list[str] = [
        "Experimental backend: BloodScore Windows preview is unsigned and not yet the default; "
        "verify output against MuseScore 4 for critical engraving jobs."
    ]
    candidates: list[Path] = []

    if explicit_path:
        p = Path(explicit_path).expanduser()
        if p.is_file():
            candidates.append(p)
        else:
            warnings.append(f"Specified bscore path not found ({explicit_path}); trying auto-detection.")

    env_override = os.environ.get(BSCORE_ENV_VAR)
    if env_override:
        p = Path(env_override).expanduser()
        if p.is_file() and p not in candidates:
            candidates.append(p)

    for name in _BSCORE_BINARY_NAMES:
        found = shutil.which(name)
        if found:
            p = Path(found)
            if p not in candidates:
                candidates.append(p)

    for raw in _BSCORE_FALLBACK_PATHS:
        p = Path(raw).expanduser()
        if p.is_file() and p not in candidates:
            candidates.append(p)

    for cand in candidates:
        ver = probe_version(cand)
        if ver is not None and ver[0] >= 4:
            return cand.resolve(), ver, warnings

    raise MuseScoreError(
        "BloodScore `bscore` executable not found. Set BSCORE_PATH or pass --musescore-path <path-to-bscore>."
    )


def find_notation_backend(
    backend: str = "musescore",
    explicit_path: str | Path | None = None,
) -> tuple[str, Path, tuple[int, ...], list[str]]:
    """Resolve notation CLI backend: 'musescore' (default), 'bscore' (experimental), or 'auto'."""
    mode = (backend or "musescore").strip().lower()
    if mode == "bscore":
        path, ver, warns = find_bscore(explicit_path)
        return "bscore", path, ver, warns
    if mode == "auto":
        try:
            path, ver, warns = find_bscore(explicit_path)
            return "bscore", path, ver, warns
        except MuseScoreError:
            pass
    path, ver, warns = find_musescore(explicit_path)
    return "musescore", path, ver, warns


def build_midi_import_options(
    *,
    quantized: bool = True,
    grid_steps_per_beat: int = 4,
    triplets: bool = False,
    partial_strength: bool = False,
) -> str:
    """Build MuseScore -M MidiOptions XML.

    MuseScore QuantValue index is power-of-two subdivision (0=1/4, 1=1/8, 2=1/16, 3=1/32, 4=1/64, 8=1/1024).
    When the MIDI is already quantized on our beat grid, we explicitly disable HumanPerformance,
    RecognizePickupBar, and SimplifyDurations so MuseScore never re-estimates beats or shifts notes.
    """
    if partial_strength:
        quant_value = 8
    elif grid_steps_per_beat >= 16:
        quant_value = 4
    elif grid_steps_per_beat >= 8:
        quant_value = 3
    elif grid_steps_per_beat >= 4:
        quant_value = 4 if quantized else 2
    else:
        quant_value = 3 if quantized else 2

    human_perf = "false" if quantized else "true"
    pickup = "false" if quantized else "true"
    simplify = "false" if quantized else "true"
    trip_str = "true" if triplets else "false"

    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<MidiOptions>\n"
        f"  <QuantValue>{quant_value}</QuantValue>\n"
        f"  <HumanPerformance>{human_perf}</HumanPerformance>\n"
        f"  <RecognizePickupBar>{pickup}</RecognizePickupBar>\n"
        "  <Duplets>false</Duplets>\n"
        f"  <Triplets>{trip_str}</Triplets>\n"
        "  <Quadruplets>false</Quadruplets>\n"
        "  <Quintuplets>false</Quintuplets>\n"
        "  <Septuplets>false</Septuplets>\n"
        "  <Nonuplets>false</Nonuplets>\n"
        f"  <SimplifyDurations>{simplify}</SimplifyDurations>\n"
        "  <DottedNotes>true</DottedNotes>\n"
        "</MidiOptions>\n"
    )


def _validate_output(out_path: Path, proc: subprocess.CompletedProcess[str], label: str) -> None:
    tail = "\n".join(
        line for line in ((proc.stderr or "") + "\n" + (proc.stdout or "")).splitlines()[-8:] if line.strip()
    )
    detail = f"\n  {tail}" if tail else ""
    if proc.returncode != 0:
        raise MuseScoreError(f"MuseScore failed during {label} (exit={proc.returncode}).{detail}")
    if not out_path.is_file() or out_path.stat().st_size <= 0:
        raise MuseScoreError(f"MuseScore produced missing/empty output for {label}: {out_path}.{detail}")

    magic = _MAGIC_BY_EXT.get(out_path.suffix.lower())
    if magic is not None:
        with out_path.open("rb") as fh:
            prefix = fh.read(max(16, len(magic))).lstrip()
        if not prefix.startswith(magic):
            raise MuseScoreError(
                f"MuseScore output failed header magic check for {label}: {out_path}"
            )


def set_mscx_page_size(mscx_path: Path, page: str = "a4") -> None:
    """Inject clean A4 or Letter page dimensions into an uncompressed .mscx score."""
    key = page.lower()
    if key not in PAGE_SIZES_IN:
        return
    width, height = PAGE_SIZES_IN[key]
    printable = round(width - 2 * PAGE_MARGIN_IN, 4)
    text = mscx_path.read_text(encoding="utf-8")
    style = (
        f"<pageWidth>{width}</pageWidth>"
        f"<pageHeight>{height}</pageHeight>"
        f"<pagePrintableWidth>{printable}</pagePrintableWidth>"
    )
    text = re.sub(r"<(pageWidth|pageHeight|pagePrintableWidth)>[^<]*</\1>\s*", "", text)
    if "<Style>" in text:
        text = text.replace("<Style>", f"<Style>{style}", 1)
    elif "<Style/>" in text:
        text = text.replace("<Style/>", f"<Style>{style}</Style>", 1)
    elif "<Score>" in text:
        text = text.replace("<Score>", f"<Score><Style>{style}</Style>", 1)
    mscx_path.write_text(text, encoding="utf-8")


def convert_file(
    binary: str | Path,
    in_path: Path,
    out_path: Path,
    *,
    midi_import_xml: str | None = None,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    label: str = "convert",
) -> float:
    """Convert in_path -> out_path via MuseScore CLI with strict validation. Returns elapsed seconds."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="a2m-ms-") as tmp:
        args: list[str] = []
        if midi_import_xml is not None:
            opt_file = Path(tmp) / "midi_import.xml"
            opt_file.write_text(midi_import_xml, encoding="utf-8")
            args.extend(["-M", str(opt_file)])
        args.extend(["-o", str(out_path), str(in_path)])
        proc = run_musescore_raw(binary, args, timeout_sec=timeout_sec)
        _validate_output(out_path, proc, label)
    return round(time.monotonic() - t0, 3)


def _slug(name: str) -> str:
    segments = [re.sub(r"[^A-Za-z0-9]+", "_", p).strip("_").lower() for p in name.split(",")]
    segments = [s for s in segments if s]
    words = [set(s.split("_")) for s in segments]
    keep = [
        seg
        for i, seg in enumerate(segments)
        if not any(words[i] < other or (words[i] == other and j < i) for j, other in enumerate(words) if j != i)
    ]
    return "_".join(keep) or "part"


def export_part_pdfs(
    binary: str | Path,
    score_path: Path,
    out_dir: Path,
    *,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
) -> list[Path]:
    """Export one PDF per instrument part from a polished .mscz/.mscx via --score-parts-pdf."""
    out_dir.mkdir(parents=True, exist_ok=True)
    proc = run_musescore_raw(binary, ["--score-parts-pdf", str(score_path)], timeout_sec=timeout_sec)
    if proc.returncode != 0:
        raise MuseScoreError(f"MuseScore --score-parts-pdf failed (exit={proc.returncode}): {proc.stderr[-300:]}")
    try:
        payload = json.loads(proc.stdout)
        names, blobs = payload["parts"], payload["partsBin"]
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        raise MuseScoreError(f"Invalid --score-parts-pdf JSON from MuseScore: {exc}") from exc

    written: list[Path] = []
    for idx, (name, b64) in enumerate(zip(names, blobs), start=1):
        pdf_bytes = base64.b64decode(b64)
        if not pdf_bytes.startswith(b"%PDF-"):
            continue
        dest = out_dir / f"{idx:02d}_{_slug(name)}.pdf"
        dest.write_bytes(pdf_bytes)
        written.append(dest)
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description="Popup-free, validated MuseScore 4 CLI wrapper.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_det = sub.add_parser("detect", help="Detect MuseScore 4 executable and version")
    p_det.add_argument("--musescore", default=None)
    p_det.add_argument("--json", action="store_true")

    p_conv = sub.add_parser("convert", help="Convert score/MIDI via MuseScore 4")
    p_conv.add_argument("--in", dest="in_file", required=True)
    p_conv.add_argument("--out", dest="out_file", required=True)
    p_conv.add_argument("--musescore", default=None)
    p_conv.add_argument("--quantized", action="store_true")
    p_conv.add_argument("--grid", type=int, default=4)
    p_conv.add_argument("--triplets", action="store_true")
    p_conv.add_argument("--partial-strength", action="store_true")
    p_conv.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SEC)

    p_parts = sub.add_parser("parts", help="Export per-instrument part PDFs from .mscz/.mscx")
    p_parts.add_argument("--in", dest="in_file", required=True)
    p_parts.add_argument("--out-dir", required=True)
    p_parts.add_argument("--musescore", default=None)
    p_parts.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SEC)

    args = parser.parse_args()
    binary, ver, warnings = find_musescore(args.musescore)
    for w in warnings:
        print(f"[musescore][WARN] {w}", file=sys.stderr)

    if args.cmd == "detect":
        info = {"path": str(binary), "version": ".".join(map(str, ver)), "warnings": warnings}
        if args.json:
            print(json.dumps(info, ensure_ascii=False))
        else:
            print(f"[musescore] {binary} (v{info['version']})")
        return

    if args.cmd == "convert":
        in_p = Path(args.in_file)
        out_p = Path(args.out_file)
        import_xml = None
        if in_p.suffix.lower() in {".mid", ".midi"}:
            import_xml = build_midi_import_options(
                quantized=args.quantized,
                grid_steps_per_beat=args.grid,
                triplets=args.triplets,
                partial_strength=args.partial_strength,
            )
        sec = convert_file(
            binary,
            in_p,
            out_p,
            midi_import_xml=import_xml,
            timeout_sec=args.timeout,
            label=f"{in_p.suffix}->{out_p.suffix}",
        )
        print(f"[musescore] {in_p.name} -> {out_p.name} ({sec:.2f}s)")
        return

    if args.cmd == "parts":
        written = export_part_pdfs(binary, Path(args.in_file), Path(args.out_dir), timeout_sec=args.timeout)
        print(f"[musescore] Exported {len(written)} part PDFs -> {args.out_dir}")


if __name__ == "__main__":
    main()
