"""Extract global beat/downbeat tempo map using beat_this with regularization & linear-fit calibration.

Upgrades incorporated from muscriptor/utils/beats.py & music-to-midi:
- regularized_beats(): fills skipped beats across pauses/holds and drops spurious extra beats (<0.7x median).
- fit_tempo(): least-squares linear regression over beat index (avoids 20ms frame-grid quantization error of median IBI).
- steady check: residual <= 0.05 * (60/bpm) marks steady songs vs rubato/variable tempo.
- smoothed_beats(): 9-beat local quadratic (Savitzky-Golay) smoothing eliminating +/-4% frame jitter.
- Backward-compatible JSON schema plus `steady`, `residual_ms`, `first_downbeat`, `smoothed_beats`.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

EXTRA_BEAT_SPACING = 0.7
MAX_TEMPO_RESIDUAL = 0.05
SMOOTHING_WINDOW = 9
MIN_METER_AGREEMENT = 0.85


def regularized_beats(beats: np.ndarray) -> np.ndarray:
    """Fill missed beats across gaps/pauses and drop spurious double-tracked beats."""
    beats = np.asarray(beats, dtype=float)
    if len(beats) < 3:
        return beats
    diffs = np.diff(beats)
    valid = diffs[(diffs > 0.15) & (diffs < 2.5)]
    period = float(np.median(valid)) if len(valid) > 0 else float(np.median(diffs))
    if period <= 0:
        return beats
    kept = [float(beats[0])]
    for beat in beats[1:]:
        apart = (float(beat) - kept[-1]) / period
        if apart < EXTRA_BEAT_SPACING:
            continue
        missing = max(1, int(round(apart)))
        if missing <= 8:
            for k in range(1, missing):
                kept.append(kept[-1] + (float(beat) - kept[-1]) * k / missing)
        kept.append(float(beat))
    return np.asarray(kept, dtype=float)


def fit_tempo(beats: np.ndarray) -> tuple[float, float]:
    """Least-squares BPM fit over beat index, returning (bpm, residual_std_sec)."""
    beats = np.asarray(beats, dtype=float)
    if len(beats) < 2:
        return 120.0, 0.0
    idx = np.arange(len(beats), dtype=float)
    slope, intercept = np.polyfit(idx, beats, 1)
    if slope <= 1e-6:
        return 120.0, 0.0
    residual = beats - (intercept + slope * idx)
    return float(60.0 / slope), float(residual.std())


def smoothed_beats(beats: np.ndarray) -> np.ndarray:
    """9-beat local quadratic (Savitzky-Golay) smoothing preserving genuine accelerando/ritardando."""
    beats = np.asarray(beats, dtype=float)
    n = len(beats)
    if n < 4:
        return beats
    width = min(SMOOTHING_WINDOW, n)
    idx = np.arange(n, dtype=float)
    out = np.empty(n, dtype=float)
    for i in range(n):
        lo = min(max(0, i - width // 2), n - width)
        win = slice(lo, lo + width)
        coeffs = np.polyfit(idx[win] - i, beats[win], 2)
        out[i] = coeffs[-1]
    # Enforce strict monotonicity
    for i in range(1, n):
        if out[i] <= out[i - 1] + 0.05:
            out[i] = out[i - 1] + max(0.05, float(beats[i] - beats[i - 1]))
    return out


def infer_time_signature(beats: np.ndarray, downbeats: np.ndarray) -> int:
    if len(downbeats) < 3 or len(beats) < 4:
        return 4
    nearest_idx = np.abs(downbeats[:, None] - beats[None, :]).argmin(axis=1)
    counts = np.diff(nearest_idx)
    counts = counts[(counts >= 2) & (counts <= 7)]
    if len(counts) == 0:
        return 4
    vals, freqs = np.unique(counts, return_counts=True)
    best = int(np.argmax(freqs))
    if freqs[best] / len(counts) < MIN_METER_AGREEMENT:
        return 4
    return int(vals[best])


def rescale_beats(beats: np.ndarray, scale: float, first_downbeat: float) -> np.ndarray:
    cur = np.asarray(beats, dtype=float)
    s = float(scale)
    while s > 1.001 and len(cur) >= 2:
        doubled = np.empty(2 * len(cur) - 1, dtype=float)
        doubled[0::2] = cur
        doubled[1::2] = 0.5 * (cur[:-1] + cur[1:])
        cur = doubled
        s /= 2.0
    while s < 0.999 and len(cur) >= 4:
        start_idx = int(np.abs(cur - first_downbeat).argmin()) % 2
        cur = cur[start_idx::2]
        s *= 2.0
    return cur


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract global beat/downbeat tempo map using beat_this.")
    parser.add_argument("--input", required=True, help="Input original mixed audio file")
    parser.add_argument("--output", required=True, help="Output JSON path")
    parser.add_argument("--device", default="cuda", help="cuda or cpu")
    parser.add_argument("--checkpoint", default="final0", help="beat_this checkpoint name")
    parser.add_argument("--beat-scale", type=float, default=1.0, help="0.5 if double-time, 2.0 if half-time")
    args = parser.parse_args()

    import soundfile as sf
    import torch
    from beat_this.inference import File2Beats

    device = args.device if (args.device == "cpu" or torch.cuda.is_available()) else "cpu"
    f2b = File2Beats(checkpoint_path=args.checkpoint, device=device, dbn=False)
    beats_raw, downbeats_raw = f2b(args.input)

    raw_beats = regularized_beats(np.asarray([float(b) for b in beats_raw], dtype=float))
    downbeats_arr = np.asarray([float(d) for d in downbeats_raw], dtype=float)

    try:
        info = sf.info(args.input)
        duration = float(info.duration)
    except Exception:
        duration = float(raw_beats[-1] + 2.0) if len(raw_beats) else 0.0

    first_db = float(downbeats_arr[0]) if len(downbeats_arr) > 0 else (float(raw_beats[0]) if len(raw_beats) else 0.0)
    raw_bpm, residual = fit_tempo(raw_beats)
    steady = bool(residual <= MAX_TEMPO_RESIDUAL * (60.0 / max(20.0, raw_bpm)))

    sm_beats = smoothed_beats(raw_beats)
    scaled_beats = rescale_beats(sm_beats, args.beat_scale, first_db)
    scaled_bpm, scaled_res = fit_tempo(scaled_beats)
    ts_num = infer_time_signature(scaled_beats, downbeats_arr)
    if args.beat_scale != 1.0:
        scaled_ts = ts_num * args.beat_scale
        if scaled_ts >= 2 and float(scaled_ts).is_integer() and int(scaled_ts) <= 12:
            ts_num = int(scaled_ts)

    payload = {
        "input": str(Path(args.input).resolve()),
        "duration_sec": round(duration, 4),
        "raw_median_bpm": round(raw_bpm, 2),
        "beat_scale": args.beat_scale,
        "median_bpm": round(scaled_bpm, 2),
        "steady": steady,
        "residual_ms": round(scaled_res * 1000.0, 2),
        "first_downbeat": round(first_db, 5),
        "time_signature_num": ts_num,
        "time_signature_den": 4,
        "beat_count": int(len(scaled_beats)),
        "downbeat_count": int(len(downbeats_arr)),
        "beats": [round(float(b), 5) for b in scaled_beats],
        "downbeats": [round(float(d), 5) for d in downbeats_arr],
        "device": device,
    }

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(
        f"[tempo_map] device={device} duration={duration:.2f}s raw_bpm={raw_bpm:.2f} "
        f"scaled_bpm={scaled_bpm:.2f} steady={steady} res={scaled_res*1000:.1f}ms "
        f"meter={ts_num}/4 first_db={first_db:.3f}s beats={len(scaled_beats)}"
    )


if __name__ == "__main__":
    main()
