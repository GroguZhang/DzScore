import argparse
import json
from pathlib import Path

import numpy as np


def infer_time_signature(beats: list[float], downbeats: list[float]) -> int:
    if len(downbeats) < 2 or len(beats) < 4:
        return 4
    counts = []
    for i in range(len(downbeats) - 1):
        d0, d1 = downbeats[i], downbeats[i + 1]
        c = sum(1 for b in beats if (d0 - 0.08) <= b < (d1 - 0.08))
        if 2 <= c <= 6:
            counts.append(c)
    if not counts:
        return 4
    vals, freqs = np.unique(counts, return_counts=True)
    return int(vals[int(np.argmax(freqs))])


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
    beats, downbeats = f2b(args.input)

    beats_list = [float(b) for b in beats]
    downbeats_list = [float(d) for d in downbeats]

    info = sf.info(args.input)
    duration = float(info.duration)

    if len(beats_list) >= 2:
        ibis = np.diff(beats_list)
        ibis = ibis[(ibis > 0.15) & (ibis < 2.5)]
        median_ibi = float(np.median(ibis)) if len(ibis) > 0 else 0.5
        raw_bpm = 60.0 / median_ibi
    else:
        raw_bpm = 120.0

    # Apply beat_scale by thinning or interpolating beats
    scaled_beats = beats_list
    if args.beat_scale == 0.5 and len(beats_list) >= 4:
        # Keep beats aligned with downbeats when possible
        start_idx = 0
        if downbeats_list:
            d0 = downbeats_list[0]
            start_idx = int(np.argmin([abs(b - d0) for b in beats_list])) % 2
        scaled_beats = beats_list[start_idx::2]
    elif args.beat_scale == 2.0 and len(beats_list) >= 2:
        expanded = []
        for i in range(len(beats_list) - 1):
            expanded.append(beats_list[i])
            expanded.append(0.5 * (beats_list[i] + beats_list[i + 1]))
        expanded.append(beats_list[-1])
        scaled_beats = expanded

    scaled_bpm = raw_bpm * args.beat_scale
    ts_num = infer_time_signature(scaled_beats, downbeats_list)

    payload = {
        "input": str(Path(args.input).resolve()),
        "duration_sec": round(duration, 4),
        "raw_median_bpm": round(raw_bpm, 2),
        "beat_scale": args.beat_scale,
        "median_bpm": round(scaled_bpm, 2),
        "time_signature_num": ts_num,
        "time_signature_den": 4,
        "beat_count": len(scaled_beats),
        "downbeat_count": len(downbeats_list),
        "beats": [round(b, 5) for b in scaled_beats],
        "downbeats": [round(d, 5) for d in downbeats_list],
        "device": device,
    }

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(
        f"[tempo_map] device={device} duration={duration:.2f}s raw_bpm={raw_bpm:.1f} "
        f"scaled_bpm={scaled_bpm:.1f} meter={ts_num}/4 beats={len(scaled_beats)} downbeats={len(downbeats_list)}"
    )


if __name__ == "__main__":
    main()
