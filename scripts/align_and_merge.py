import argparse
import json
import statistics
from dataclasses import dataclass
from pathlib import Path

import mido


@dataclass
class NoteEvent:
    start_sec: float
    end_sec: float
    pitch: int
    velocity: int
    channel: int


def extract_notes_in_seconds(midi_path: Path) -> list[NoteEvent]:
    """Read any MIDI file (even with its own tempo map) and return exact note intervals in seconds."""
    mid = mido.MidiFile(str(midi_path))
    ticks_per_beat = mid.ticks_per_beat

    # Merge all events with global tick timeline
    events: list[tuple[int, int, mido.Message]] = []
    seq = 0
    for track in mid.tracks:
        abs_tick = 0
        for msg in track:
            abs_tick += msg.time
            events.append((abs_tick, seq, msg))
            seq += 1
    events.sort(key=lambda x: (x[0], x[1]))

    tempo = 500000  # default 120 BPM
    last_tick = 0
    cur_sec = 0.0
    active: dict[tuple[int, int], list[tuple[float, int]]] = {}
    notes: list[NoteEvent] = []

    for abs_tick, _, msg in events:
        dt_ticks = abs_tick - last_tick
        if dt_ticks > 0:
            cur_sec += mido.tick2second(dt_ticks, ticks_per_beat, tempo)
            last_tick = abs_tick

        if msg.type == "set_tempo":
            tempo = msg.tempo
        elif msg.type == "note_on" and msg.velocity > 0:
            key = (msg.channel, msg.note)
            active.setdefault(key, []).append((cur_sec, msg.velocity))
        elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
            key = (msg.channel, msg.note)
            stack = active.get(key)
            if stack:
                start_sec, vel = stack.pop(0)
                if cur_sec > start_sec + 0.01:
                    notes.append(NoteEvent(start_sec, cur_sec, msg.note, vel, msg.channel))

    # Close any hanging notes
    for (ch, pitch), stack in active.items():
        for start_sec, vel in stack:
            notes.append(NoteEvent(start_sec, cur_sec + 0.2, pitch, vel, ch))

    notes.sort(key=lambda n: (n.start_sec, n.pitch))
    return notes


def build_tempo_grid(beats: list[float], median_bpm: float, duration_sec: float) -> tuple[list[tuple[float, float]], float]:
    """
    Returns piecewise anchors: list of (time_sec, beat_pos) covering [0, duration_sec + margin],
    plus median_ibi in seconds.
    """
    median_ibi = 60.0 / max(20.0, min(400.0, median_bpm))
    if len(beats) < 2:
        # Fallback uniform grid
        anchors = [(0.0, 0.0), (duration_sec + 10.0, (duration_sec + 10.0) / median_ibi)]
        return anchors, median_ibi

    clean_beats = sorted(beats)
    anchors: list[tuple[float, float]] = []
    # Extrapolate back to 0.0 if first beat > 0
    if clean_beats[0] > 0.001:
        lead_beats = clean_beats[0] / median_ibi
        anchors.append((0.0, 0.0))
        offset = lead_beats
    else:
        offset = 0.0

    for i, bt in enumerate(clean_beats):
        if anchors and bt <= anchors[-1][0] + 0.05:
            continue
        anchors.append((bt, offset + float(i)))

    end_t = max(duration_sec + 5.0, anchors[-1][0] + median_ibi * 4)
    tail_beats = (end_t - anchors[-1][0]) / median_ibi
    anchors.append((end_t, anchors[-1][1] + tail_beats))
    return anchors, median_ibi


def sec_to_beat(t: float, anchors: list[tuple[float, float]]) -> float:
    if t <= anchors[0][0]:
        return anchors[0][1]
    if t >= anchors[-1][0]:
        return anchors[-1][1]
    lo, hi = 0, len(anchors) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if anchors[mid][0] <= t:
            lo = mid
        else:
            hi = mid
    t0, b0 = anchors[lo]
    t1, b1 = anchors[hi]
    frac = (t - t0) / max(1e-9, t1 - t0)
    return b0 + frac * (b1 - b0)


def apply_fill_gaps_beats(
    note_beats: list[tuple[float, float, int, int]],
    max_gap_beats: float,
) -> list[tuple[float, float, int, int]]:
    """Extend a note's end beat to the next onset if the silence gap is <= max_gap_beats (monophonic-friendly)."""
    if max_gap_beats <= 0.0 or len(note_beats) < 2:
        return note_beats
    note_beats.sort(key=lambda x: (x[0], x[2]))
    out = []
    for i, (s, e, p, v) in enumerate(note_beats):
        if i + 1 < len(note_beats):
            next_s = note_beats[i + 1][0]
            gap = next_s - e
            if 0.0 < gap <= max_gap_beats:
                e = next_s
        out.append((s, e, p, v))
    return out


def apply_monophonic_filter(
    note_beats: list[tuple[float, float, int, int]],
    mode: str = "highest",
    onset_window_beats: float = 0.15,
) -> list[tuple[float, float, int, int]]:
    """Collapse polyphonic bleed to a clean monophonic line ('highest' for vocals/leads, 'lowest' for bass)."""
    if mode not in {"highest", "lowest"} or not note_beats:
        return note_beats

    note_beats = sorted(note_beats, key=lambda x: (x[0], x[2]))
    clusters: list[list[tuple[float, float, int, int]]] = []
    for n in note_beats:
        if clusters and (n[0] - clusters[-1][0][0]) <= onset_window_beats:
            clusters[-1].append(n)
        else:
            clusters.append([n])

    chosen: list[tuple[float, float, int, int]] = []
    for cl in clusters:
        if mode == "highest":
            # Prefer highest pitch; break ties by longest duration
            pick = max(cl, key=lambda x: (x[2], x[1] - x[0]))
        else:
            # Prefer lowest pitch; break ties by longest duration
            pick = min(cl, key=lambda x: (x[2], -(x[1] - x[0])))
        chosen.append(pick)

    # Trim overlaps strictly so each note ends at or before the next onset
    monophonic: list[tuple[float, float, int, int]] = []
    for i, (s, e, p, v) in enumerate(chosen):
        if i + 1 < len(chosen):
            next_s = chosen[i + 1][0]
            if e > next_s:
                e = max(s + 0.0625, next_s)
        monophonic.append((s, e, p, v))
    return monophonic


def normalize_velocities(
    note_beats: list[tuple[float, float, int, int]],
    target_velocity: int,
) -> list[tuple[float, float, int, int]]:
    """
    Normalize track velocities toward target_velocity while preserving dynamics:
    - Flat tracks (std < 3, e.g. MuScriptor vel=100) are shifted cleanly to target_velocity.
    - Expressive tracks (std >= 3, e.g. Transkun V2 avg=52) are scaled proportionally.
    """
    if target_velocity <= 0 or not note_beats:
        return note_beats

    vels = [n[3] for n in note_beats]
    mean_v = statistics.mean(vels)
    std_v = statistics.pstdev(vels) if len(vels) > 1 else 0.0
    if mean_v <= 0:
        return note_beats

    out: list[tuple[float, float, int, int]] = []
    if std_v < 3.0:
        tv = max(1, min(127, target_velocity))
        for s, e, p, _ in note_beats:
            out.append((s, e, p, tv))
    else:
        scale = float(target_velocity) / mean_v
        for s, e, p, v in note_beats:
            nv = int(round(v * scale))
            out.append((s, e, p, max(20, min(120, nv))))
    return out


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Align & merge multiple stem MIDIs onto ONE global beat_this tempo map."
    )
    parser.add_argument("--tempo-json", required=True, help="Path to tempo_map.json")
    parser.add_argument("--stems-json", required=True, help="JSON list of stem specs")
    parser.add_argument("--output-mid", required=True, help="Output merged multi-track .mid path")
    parser.add_argument("--quantize-grid", type=int, default=4, help="Steps per beat (4 = 16ths, 12 = triplet-friendly, 0 = none)")
    parser.add_argument("--fill-gaps", type=float, default=0.25, help="Fill micro gaps in beats (0 disables)")
    parser.add_argument("--min-duration-beats", type=float, default=0.125, help="Drop tiny ghost notes")
    parser.add_argument("--target-velocity", type=int, default=80, help="Normalize velocities toward this value (0 disables)")
    parser.add_argument("--drum-velocity", type=int, default=52, help="Normalize drum velocities toward this value so drums don't overpower (0 disables)")
    parser.add_argument("--vocal-mono", action="store_true", help="Apply highest-note skyline monophonic filter to Vocals")
    parser.add_argument("--bass-lowest", action="store_true", help="Apply lowest-note monophonic filter to Bass")
    parser.add_argument("--use-constant-tempo", action="store_true", help="Write single median BPM instead of tempo map")
    args = parser.parse_args()

    tempo_data = json.loads(Path(args.tempo_json).read_text(encoding="utf-8-sig"))
    stems = json.loads(Path(args.stems_json).read_text(encoding="utf-8-sig"))

    beats = tempo_data.get("beats", [])
    median_bpm = float(tempo_data.get("median_bpm", 120.0))
    duration_sec = float(tempo_data.get("duration_sec", 0.0))
    ts_num = int(tempo_data.get("time_signature_num", 4))
    ts_den = int(tempo_data.get("time_signature_den", 4))

    anchors, _ = build_tempo_grid(beats, median_bpm, duration_sec)
    tpb = 480
    out_mid = mido.MidiFile(type=1, ticks_per_beat=tpb)

    # Track 0: Global Tempo Map + Time Signature
    meta_track = mido.MidiTrack()
    meta_track.append(mido.MetaMessage("track_name", name="Tempo Map", time=0))
    meta_track.append(mido.MetaMessage("time_signature", numerator=ts_num, denominator=ts_den, time=0))

    if args.use_constant_tempo or len(anchors) < 3:
        meta_track.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(median_bpm), time=0))
    else:
        last_tick = 0
        # Write smooth per-beat tempo events clamped to reasonable [40, 240] BPM
        for i in range(len(anchors) - 1):
            t0, b0 = anchors[i]
            t1, b1 = anchors[i + 1]
            db = b1 - b0
            dt = t1 - t0
            if db <= 0.01 or dt <= 0.01:
                continue
            bpm = max(40.0, min(240.0, 60.0 * db / dt))
            cur_tick = int(round(b0 * tpb))
            delta = max(0, cur_tick - last_tick)
            meta_track.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(bpm), time=delta))
            last_tick = cur_tick
    meta_track.append(mido.MetaMessage("end_of_track", time=0))
    out_mid.tracks.append(meta_track)

    summary = {"median_bpm": median_bpm, "time_signature": f"{ts_num}/{ts_den}", "tracks": []}

    # Add each stem track
    used_channels: set[int] = set()
    for idx, spec in enumerate(stems):
        midi_path = Path(spec["midi_path"])
        if not midi_path.is_file():
            print(f"[merge] SKIP missing: {midi_path}")
            continue
        name = spec.get("name", f"Track {idx+1}")
        program = int(spec.get("program", 0))
        is_drum = bool(spec.get("is_drum", False))
        fill_gaps = float(spec.get("fill_gaps", args.fill_gaps))
        fill_this = bool(spec.get("apply_fill_gaps", name.lower() in {"vocals", "bass", "cello", "violin"}))

        if is_drum:
            ch = 9
        else:
            ch = int(spec.get("channel", idx if idx < 9 else idx + 1))
            while ch in used_channels or ch == 9:
                ch = (ch + 1) % 16
            used_channels.add(ch)

        notes = extract_notes_in_seconds(midi_path)
        note_beats: list[tuple[float, float, int, int]] = []
        for n in notes:
            sb = sec_to_beat(n.start_sec, anchors)
            eb = sec_to_beat(n.end_sec, anchors)
            if args.quantize_grid > 0:
                q = float(args.quantize_grid)
                sb = round(sb * q) / q
                eb = round(eb * q) / q
            if eb - sb < args.min_duration_beats:
                eb = sb + args.min_duration_beats
            note_beats.append((sb, eb, n.pitch, n.velocity))

        if fill_this and fill_gaps > 0:
            note_beats = apply_fill_gaps_beats(note_beats, fill_gaps)

        raw_count = len(note_beats)
        mono_mode = spec.get("monophonic", "")
        if not mono_mode:
            lname = name.lower()
            if args.vocal_mono and lname in {"vocals", "voice"}:
                mono_mode = "highest"
            elif args.bass_lowest and "bass" in lname:
                mono_mode = "lowest"
        if mono_mode in {"highest", "lowest"}:
            note_beats = apply_monophonic_filter(note_beats, mode=mono_mode)

        stem_target_vel = int(spec.get("target_velocity", args.drum_velocity if is_drum else args.target_velocity))
        if stem_target_vel > 0:
            note_beats = normalize_velocities(note_beats, stem_target_vel)

        track = mido.MidiTrack()
        track.append(mido.MetaMessage("track_name", name=name, time=0))
        if not is_drum:
            track.append(mido.Message("program_change", program=program, channel=ch, time=0))

        raw_events: list[tuple[int, int, mido.Message]] = []
        for sb, eb, pitch, vel in note_beats:
            s_tick = max(0, int(round(sb * tpb)))
            e_tick = max(s_tick + 1, int(round(eb * tpb)))
            raw_events.append((s_tick, 1, mido.Message("note_on", note=pitch, velocity=max(1, min(127, vel)), channel=ch, time=0)))
            raw_events.append((e_tick, 0, mido.Message("note_off", note=pitch, velocity=0, channel=ch, time=0)))

        raw_events.sort(key=lambda x: (x[0], x[1]))
        prev_tick = 0
        for tick, _, msg in raw_events:
            msg.time = max(0, tick - prev_tick)
            track.append(msg)
            prev_tick = tick
        track.append(mido.MetaMessage("end_of_track", time=0))
        out_mid.tracks.append(track)

        summary["tracks"].append({
            "name": name,
            "channel": ch,
            "program": program,
            "raw_notes": raw_count,
            "notes": len(note_beats),
            "monophonic": mono_mode or "none",
            "target_velocity": stem_target_vel if not is_drum else 0,
        })
        print(
            f"[merge] Track '{name}' (ch={ch}, prog={program}, mono={mono_mode or 'off'}, "
            f"target_vel={stem_target_vel if not is_drum else 'orig'}): {raw_count} -> {len(note_beats)} notes"
        )

    out_path = Path(args.output_mid)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_mid.save(str(out_path))
    print(f"[merge] Saved merged MIDI -> {out_path} ({out_path.stat().st_size} bytes)")
    print(f"[merge] Summary: {json.dumps(summary, ensure_ascii=False)}")


if __name__ == "__main__":
    main()
