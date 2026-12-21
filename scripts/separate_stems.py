import argparse
import json
import shutil
from pathlib import Path

import numpy as np
import soundfile as sf


VOCAL_MODEL = "melband_roformer_instvox_duality_v2.ckpt"
MULTI_MODEL = "htdemucs_6s.yaml"


def compute_rms_db(wav_path: Path) -> float:
    data, _ = sf.read(str(wav_path), always_2d=True)
    if data.size == 0:
        return -120.0
    rms = float(np.sqrt(np.mean(np.square(data, dtype=np.float64))))
    if rms < 1e-8:
        return -120.0
    return float(20.0 * np.log10(rms))


def classify_stem(filename: str) -> str | None:
    low = filename.lower()
    if "(vocals)" in low:
        return "vocals"
    if "(instrumental)" in low:
        return "instrumental"
    if "(piano)" in low:
        return "piano"
    if "(guitar)" in low:
        return "guitar"
    if "(bass)" in low:
        return "bass"
    if "(drums)" in low:
        return "drums"
    if "(other)" in low:
        return "other"
    return None


def main() -> None:
    parser = argparse.ArgumentParser(
        description="2-stage hybrid stem separation: MelBand RoFormer (vocals) + HTDemucs-6s (accompaniment)."
    )
    parser.add_argument("--input", required=True, help="Input mixed audio file")
    parser.add_argument("--output-dir", required=True, help="Directory for separated stems")
    parser.add_argument(
        "--model-dir",
        default=str(Path(__file__).resolve().parent.parent / "models"),
        help="Model cache directory",
    )
    parser.add_argument("--silence-db", type=float, default=-42.0, help="Mark stems quieter than this dBFS as inactive")
    parser.add_argument("--download-only", action="store_true", help="Only download/cache the model weights")
    args = parser.parse_args()

    from audio_separator.separator import Separator

    model_dir = Path(args.model_dir)
    model_dir.mkdir(parents=True, exist_ok=True)

    if args.download_only:
        sep = Separator(model_file_dir=str(model_dir))
        print(f"[separate] Downloading/loading vocal model: {VOCAL_MODEL}")
        sep.load_model(model_filename=VOCAL_MODEL)
        print(f"[separate] Downloading/loading 6-stem model: {MULTI_MODEL}")
        sep.load_model(model_filename=MULTI_MODEL)
        print("[separate] All Route 2 separation models cached successfully.")
        return

    in_path = Path(args.input).resolve()
    out_dir = Path(args.output_dir).resolve()
    stage1_dir = out_dir / "_stage1_roformer"
    stage2_dir = out_dir / "_stage2_demucs6s"
    for d in (out_dir, stage1_dir, stage2_dir):
        d.mkdir(parents=True, exist_ok=True)

    # Stage 1: MelBand RoFormer -> vocals + instrumental
    print(f"[separate] Stage 1: {VOCAL_MODEL} on {in_path.name}")
    sep1 = Separator(
        model_file_dir=str(model_dir),
        output_dir=str(stage1_dir),
        output_format="WAV",
    )
    sep1.load_model(model_filename=VOCAL_MODEL)
    s1_files = sep1.separate(str(in_path))

    vocals_src = None
    inst_src = None
    for f in s1_files:
        fp = Path(f) if Path(f).is_absolute() else (stage1_dir / f)
        kind = classify_stem(fp.name)
        if kind == "vocals":
            vocals_src = fp
        elif kind == "instrumental":
            inst_src = fp

    if vocals_src is None or inst_src is None:
        raise RuntimeError(f"Stage 1 did not yield vocals/instrumental stems. Got: {s1_files}")

    vocals_dst = out_dir / "vocals.wav"
    inst_dst = out_dir / "instrumental.wav"
    shutil.copy2(vocals_src, vocals_dst)
    shutil.copy2(inst_src, inst_dst)

    # Stage 2: HTDemucs-6s on instrumental -> piano, guitar, bass, drums, other
    print(f"[separate] Stage 2: {MULTI_MODEL} on instrumental.wav")
    sep2 = Separator(
        model_file_dir=str(model_dir),
        output_dir=str(stage2_dir),
        output_format="WAV",
    )
    sep2.load_model(model_filename=MULTI_MODEL)
    s2_files = sep2.separate(str(inst_dst))

    stem_files: dict[str, Path] = {
        "vocals": vocals_dst,
        "instrumental": inst_dst,
    }
    for f in s2_files:
        fp = Path(f) if Path(f).is_absolute() else (stage2_dir / f)
        kind = classify_stem(fp.name)
        if kind in {"piano", "guitar", "bass", "drums", "other"}:
            dst = out_dir / f"{kind}.wav"
            shutil.copy2(fp, dst)
            stem_files[kind] = dst

    manifest = {
        "input": str(in_path),
        "vocal_model": VOCAL_MODEL,
        "multi_model": MULTI_MODEL,
        "silence_db_threshold": args.silence_db,
        "stems": {},
    }
    for name in ["vocals", "piano", "guitar", "bass", "drums", "other", "instrumental"]:
        p = stem_files.get(name)
        if p and p.is_file():
            rms_db = compute_rms_db(p)
            active = (name != "instrumental") and (rms_db >= args.silence_db)
            manifest["stems"][name] = {
                "path": str(p),
                "rms_db": round(rms_db, 2),
                "active": active,
            }
            print(f"[separate]   {name:<12} : {rms_db:6.1f} dBFS | active={active}")

    manifest_path = out_dir / "stems_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[separate] Saved manifest -> {manifest_path}")


if __name__ == "__main__":
    main()
