"""Single-process batch stem transcription with MuScriptor (eliminates repeated 5.5 GB reloads in Route 2).

Run inside the uvx muscriptor environment:
  uvx --offline --python 3.12 --torch-backend=cu128 --from muscriptor python scripts/batch_muscriptor_stems.py \
      --jobs-json jobs.json --model large --device cuda --dtype bfloat16
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description="Transcribe multiple stems with a single loaded MuScriptor model.")
    parser.add_argument("--jobs-json", required=True, help="JSON list of {name, audio_path, output_mid, instruments}")
    parser.add_argument("--model", default="large", help="small | medium | large | local safetensors path")
    parser.add_argument("--device", default="cuda")
    parser.add_argument("--dtype", default="bfloat16")
    parser.add_argument("--fast-preview", action="store_true", help="Use batch_size=4 + no_prelude_forcing (faster, lower boundary continuity)")
    args = parser.parse_args()

    from muscriptor.tokenizer.mt3 import resolve_instrument_names
    from muscriptor.transcription_model import TranscriptionModel
    from muscriptor.utils.midi import ExportOptions

    jobs = json.loads(Path(args.jobs_json).read_text(encoding="utf-8-sig"))
    if not jobs:
        print("[batch_muscriptor] No jobs to run.")
        return

    t_load = time.monotonic()
    print(f"[batch_muscriptor] Loading MuScriptor ({args.model}, device={args.device}, dtype={args.dtype}) ONCE for {len(jobs)} stem(s)...")
    model = TranscriptionModel.load_model(weights_path=args.model, device=args.device, dtype=args.dtype)
    print(f"[batch_muscriptor] Model loaded in {time.monotonic() - t_load:.2f}s")

    export_opts = ExportOptions(quantize=False)
    prelude_forcing = not args.fast_preview
    batch_size = 4 if args.fast_preview else None

    for job in jobs:
        name = job.get("name", "stem")
        audio_path = Path(job["audio_path"])
        output_mid = Path(job["output_mid"])
        inst_raw = job.get("instruments", "")
        inst_names = None
        if inst_raw:
            tokens = [t.strip() for t in inst_raw.split(",") if t.strip()]
            if tokens:
                inst_names = resolve_instrument_names(tokens)

        t0 = time.monotonic()
        print(f"[batch_muscriptor] >>> Transcribing stem '{name}' ({audio_path.name}) | instruments={inst_names}")
        midi_bytes, _ = model.transcribe_and_postprocess(
            audio=audio_path,
            instruments=inst_names,
            detect_tempo=False,
            export=export_opts,
            prelude_forcing=prelude_forcing,
            batch_size=batch_size,
        )
        output_mid.parent.mkdir(parents=True, exist_ok=True)
        output_mid.write_bytes(midi_bytes)
        print(f"[batch_muscriptor] <<< Done '{name}' -> {output_mid.name} ({len(midi_bytes)} B, {time.monotonic() - t0:.2f}s)")


if __name__ == "__main__":
    main()
