"""Align & merge multiple stem MIDIs onto ONE reversible global tempo timeline.

Upgrades incorporated from muscriptor/utils/midi.py, music-to-midi, and MIDI Seion (#6):
- Bar-line-simplified reversible Timeline (tolerance 25ms, tempo changes ONLY on bar lines when unsteady;
  clean constant BPM when steady or --tempo-mode fixed).
- Downbeat bar alignment: pads whole bars so first_downbeat lands cleanly on a bar line, writing the shared
  `muscriptor:bar_offset=<sec>` marker on Track 0 (Type 1 conductor track).
- Clean-once, dual-export (--out-daw-mid): runs all filtering/monophonic/velocity logic once on the quantized grid
  for Score MIDI, then restores raw performance onset ticks for DAW Mix MIDI (100% identical note set).
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
from dataclasses import dataclass
from pathlib import Path

import mido
import numpy as np

BAR_OFFSET_MARKER = "muscriptor:bar_offset="
TEMPO_SIMPLIFY_TOLERANCE_SEC = 0.025


@dataclass
class NoteEvent:
    start_sec: float
    end_sec: float
    pitch: int
    velocity: int
    channel: int


@dataclass
class BeatNoteItem:
    sb: float        # quantized/cleaned start beat
    eb: float        # quantized/cleaned end beat
    raw_sb: float    # unquantized start beat (for DAW dual export)
    raw_eb: float    # unquantized end beat
    pitch: int
    velocity: int


def extract_notes_in_seconds(midi_path: Path) -> list[NoteEvent]:
    """Read any MIDI file (even with its own tempo map) and return exact note intervals in seconds."""
    mid = mido.MidiFile(str(midi_path))
    ticks_per_beat = max(1, mid.ticks_per_beat)

    events: list[tuple[int, int, mido.Message]] = []
    seq = 0
    for track in mid.tracks:
        abs_tick = 0
        for msg in track:
            abs_tick += msg.time
            events.append((abs_tick, seq, msg))
            seq += 1
    events.sort(key=lambda x: (x[0], x[1]))

    tempo = 500000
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
            active.setdefault((msg.channel, msg.note), []).append((cur_sec, msg.velocity))
        elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
            stack = active.get((msg.channel, msg.note))
            if stack:
                start_sec, vel = stack.pop(0)
                if cur_sec > start_sec + 0.01:
                    notes.append(NoteEvent(start_sec, cur_sec, msg.note, vel, msg.channel))

    for (ch, pitch), stack in active.items():
        for start_sec, vel in stack:
            notes.append(NoteEvent(start_sec, cur_sec + 0.2, pitch, vel, ch))

    notes.sort(key=lambda n: (n.start_sec, n.pitch))
    return notes


def _extrapolated(x: float, xp: np.ndarray, fp: np.ndarray) -> float:
    if x < xp[0]:
        return float(fp[0] + (x - xp[0]) * (fp[1] - fp[0]) / max(1e-9, xp[1] - xp[0]))
    if x > xp[-1]:
        return float(fp[-1] + (x - xp[-1]) * (fp[-1] - fp[-2]) / max(1e-9, xp[-1] - xp[-2]))
    return float(np.interp(x, xp, fp))


@dataclass(frozen=True)
class ReversibleTimeline:
    times: np.ndarray      # recording seconds (increasing)
    positions: np.ndarray  # score beats from tick 0 (increasing)

    def beats_at(self, sec: float) -> float:
        return _extrapolated(sec, self.times, self.positions)

    def seconds_at(self, beat: float) -> float:
        return _extrapolated(beat, self.positions, self.times)

    def shifted(self, delta_beats: float) -> "ReversibleTimeline":
        return ReversibleTimeline(self.times, self.positions + delta_beats)

    def simplified(self, tolerance: float, bar_beats: int) -> "ReversibleTimeline":
        """Keep minimal bar-line anchors so every tracked beat stays within `tolerance` seconds."""
        times, positions = self.times, self.positions
        last = len(times) - 1
        if last <= 1:
            return self
        bar = max(1, bar_beats)
        candidates = [i for i in range(1, last) if int(round(positions[i])) % bar == 0] + [last]

        def fits(a: int, b: int) -> bool:
            line = np.interp(positions[a : b + 1], positions[[a, b]], times[[a, b]])
            return bool(np.abs(times[a : b + 1] - line).max() <= tolerance)

        kept = [0]
        for idx, b in enumerate(candidates):
            if b == last or not fits(kept[-1], candidates[idx + 1]):
                kept.append(b)
        return ReversibleTimeline(times[kept], positions[kept])

    def tempo_changes(self, tpb: int) -> list[tuple[int, int]]:
        """Return list of (abs_tick, tempo_us) starting at tick 0."""
        dt = np.diff(self.times)
        db = np.diff(self.positions)
        spb = np.clip(dt / np.maximum(1e-6, db), 60.0 / 240.0, 60.0 / 40.0)
        tempi = np.round(spb * 1_000_000.0).astype(int)
        changes: list[tuple[int, int]] = [(0, int(tempi[0]))]
        for pos, tempo in zip(self.positions[:-1], tempi):
            tk = max(0, int(round(pos * tpb)))
            if int(tempo) == changes[-1][1]:
                continue
            if tk == changes[-1][0]:
                changes[-1] = (tk, int(tempo))
            else:
                changes.append((tk, int(tempo)))
        return changes


def build_reversible_timeline(
    beats: list[float],
    median_bpm: float,
    first_downbeat: float,
    beats_per_bar: int,
    steady: bool,
    tempo_mode: str,
    earliest_sec: float = 0.0,
) -> ReversibleTimeline:
    """Build a bar-aligned reversible timeline (bar 1 at tick 0, first_downbeat on a bar line)."""
    use_map = (tempo_mode == "map") or (tempo_mode == "auto" and not steady)
    bar = max(1, beats_per_bar)
    bpm = max(20.0, min(400.0, median_bpm))
    period = 60.0 / bpm

    if not use_map or len(beats) < 3:
        bar_sec = bar * period
        offset = (bar_sec - (first_downbeat % bar_sec)) % bar_sec
        if offset < -earliest_sec:
            offset += bar_sec * math.ceil((-earliest_sec - offset) / bar_sec)
        start = -offset
        return ReversibleTimeline(np.array([start, start + period]), np.array([0.0, 1.0]))

    arr = np.asarray(sorted(beats), dtype=float)
    # Deduplicate any accidental near-identical beats
    dedup = [arr[0]]
    for b in arr[1:]:
        if b > dedup[-1] + 0.05:
            dedup.append(b)
    arr = np.asarray(dedup, dtype=float)
    if len(arr) < 3:
        return build_reversible_timeline([], bpm, first_downbeat, bar, True, "fixed", earliest_sec)

    db_idx = int(np.abs(arr - first_downbeat).argmin())
    positions = np.arange(len(arr), dtype=float) - float(db_idx)
    tl = ReversibleTimeline(arr, positions).simplified(TEMPO_SIMPLIFY_TOLERANCE_SEC, bar)
    pad_bars = math.ceil(-tl.beats_at(min(0.0, earliest_sec)) / bar)
    return tl.shifted(float(pad_bars * bar))


def apply_fill_gaps(items: list[BeatNoteItem], max_gap_beats: float) -> list[BeatNoteItem]:
    if max_gap_beats <= 0.0 or len(items) < 2:
        return items
    items.sort(key=lambda x: (x.sb, x.pitch))
    out: list[BeatNoteItem] = []
    for i, it in enumerate(items):
        eb = it.eb
        if i + 1 < len(items):
            gap = items[i + 1].sb - eb
            if 0.0 < gap <= max_gap_beats:
                eb = items[i + 1].sb
        out.append(BeatNoteItem(it.sb, eb, it.raw_sb, it.raw_eb, it.pitch, it.velocity))
    return out


def apply_monophonic_filter(
    items: list[BeatNoteItem],
    mode: str = "highest",
    onset_window_beats: float = 0.15,
) -> list[BeatNoteItem]:
    if mode not in {"highest", "lowest"} or not items:
        return items
    items = sorted(items, key=lambda x: (x.sb, x.pitch))
    clusters: list[list[BeatNoteItem]] = []
    for n in items:
        if clusters and (n.sb - clusters[-1][0].sb) <= onset_window_beats:
            clusters[-1].append(n)
        else:
            clusters.append([n])
    chosen: list[BeatNoteItem] = []
    for cl in clusters:
        if mode == "highest":
            chosen.append(max(cl, key=lambda x: (x.pitch, x.eb - x.sb)))
        else:
            chosen.append(min(cl, key=lambda x: (x.pitch, -(x.eb - x.sb))))
    out: list[BeatNoteItem] = []
    for i, it in enumerate(chosen):
        eb = it.eb
        if i + 1 < len(chosen) and eb > chosen[i + 1].sb:
            eb = max(it.sb + 0.0625, chosen[i + 1].sb)
        out.append(BeatNoteItem(it.sb, eb, it.raw_sb, it.raw_eb, it.pitch, it.velocity))
    return out


def normalize_velocities(items: list[BeatNoteItem], target_velocity: int) -> list[BeatNoteItem]:
    if target_velocity <= 0 or not items:
        return items
    vels = [n.velocity for n in items]
    mean_v = statistics.mean(vels)
    std_v = statistics.pstdev(vels) if len(vels) > 1 else 0.0
    if mean_v <= 0:
        return items
    if std_v < 3.0:
        tv = max(1, min(127, target_velocity))
        return [BeatNoteItem(n.sb, n.eb, n.raw_sb, n.raw_eb, n.pitch, tv) for n in items]
    scale = float(target_velocity) / mean_v
    return [
        BeatNoteItem(n.sb, n.eb, n.raw_sb, n.raw_eb, n.pitch, max(20, min(120, int(round(n.velocity * scale)))))
        for n in items
    ]


def _build_track(name: str, ch: int, program: int, is_drum: bool, items: list[BeatNoteItem], tpb: int, use_raw: bool) -> mido.MidiTrack:
    track = mido.MidiTrack()
    track.append(mido.MetaMessage("track_name", name=name, time=0))
    if not is_drum:
        track.append(mido.Message("program_change", program=program, channel=ch, time=0))

    raw_events: list[tuple[int, int, mido.Message]] = []
    for it in items:
        s_b = it.raw_sb if use_raw else it.sb
        e_b = it.raw_eb if use_raw else it.eb
        s_tick = max(0, int(round(s_b * tpb)))
        e_tick = max(s_tick + 1, int(round(e_b * tpb)))
        raw_events.append((s_tick, 1, mido.Message("note_on", note=it.pitch, velocity=max(1, min(127, it.velocity)), channel=ch, time=0)))
        raw_events.append((e_tick, 0, mido.Message("note_off", note=it.pitch, velocity=0, channel=ch, time=0)))

    raw_events.sort(key=lambda x: (x[0], x[1]))
    prev_tick = 0
    for tick, _, msg in raw_events:
        msg.time = max(0, tick - prev_tick)
        track.append(msg)
        prev_tick = tick
    track.append(mido.MetaMessage("end_of_track", time=0))
    return track


def main() -> None:
    parser = argparse.ArgumentParser(description="Align & merge stem MIDIs onto ONE reversible global tempo timeline.")
    parser.add_argument("--tempo-json", required=True, help="Path to tempo_map.json")
    parser.add_argument("--stems-json", required=True, help="JSON list of stem specs")
    parser.add_argument("--output-mid", required=True, help="Output merged quantized Score .mid path")
    parser.add_argument("--out-daw-mid", default=None, help="Optional DAW .mid path (same notes, raw performance timing)")
    parser.add_argument("--quantize-grid", type=int, default=4, help="Steps per beat (4=16th, 12=triplet, 0=none)")
    parser.add_argument("--quantize-strength", type=float, default=1.0, help="0.0..1.0 pull strength toward grid")
    parser.add_argument("--fill-gaps", type=float, default=0.25, help="Fill micro gaps in beats (0 disables)")
    parser.add_argument("--min-duration-beats", type=float, default=0.125, help="Minimum note duration in beats")
    parser.add_argument("--target-velocity", type=int, default=80)
    parser.add_argument("--drum-velocity", type=int, default=52)
    parser.add_argument("--vocal-mono", action="store_true")
    parser.add_argument("--bass-lowest", action="store_true")
    parser.add_argument("--tempo-mode", choices=["auto", "fixed", "map"], default="auto")
    parser.add_argument("--use-constant-tempo", action="store_true", help="Legacy alias for --tempo-mode fixed")
    args = parser.parse_args()

    tempo_data = json.loads(Path(args.tempo_json).read_text(encoding="utf-8-sig"))
    stems = json.loads(Path(args.stems_json).read_text(encoding="utf-8-sig"))

    beats = tempo_data.get("beats", [])
    median_bpm = float(tempo_data.get("median_bpm", 120.0))
    ts_num = int(tempo_data.get("time_signature_num", 4))
    ts_den = int(tempo_data.get("time_signature_den", 4))
    steady = bool(tempo_data.get("steady", True))
    downbeats = tempo_data.get("downbeats", [])
    first_db = float(tempo_data.get("first_downbeat", downbeats[0] if downbeats else (beats[0] if beats else 0.0)))
    tempo_mode = "fixed" if args.use_constant_tempo else args.tempo_mode

    tl = build_reversible_timeline(beats, median_bpm, first_db, ts_num, steady, tempo_mode, earliest_sec=0.0)
    bar_offset_sec = max(0.0, -tl.seconds_at(0.0))

    tpb = 480
    score_mid = mido.MidiFile(type=1, ticks_per_beat=tpb)
    daw_mid = mido.MidiFile(type=1, ticks_per_beat=tpb) if args.out_daw_mid else None

    def make_meta_track() -> mido.MidiTrack:
        mt = mido.MidiTrack()
        mt.append(mido.MetaMessage("track_name", name="Tempo Map", time=0))
        mt.append(mido.MetaMessage("marker", text=f"{BAR_OFFSET_MARKER}{bar_offset_sec:.4f}", time=0))
        mt.append(mido.MetaMessage("time_signature", numerator=ts_num, denominator=ts_den, time=0))
        prev = 0
        for tk, tmp in tl.tempo_changes(tpb):
            mt.append(mido.MetaMessage("set_tempo", tempo=tmp, time=max(0, tk - prev)))
            prev = tk
        mt.append(mido.MetaMessage("end_of_track", time=0))
        return mt

    score_mid.tracks.append(make_meta_track())
    if daw_mid is not None:
        daw_mid.tracks.append(make_meta_track())

    summary = {
        "median_bpm": median_bpm,
        "steady": steady,
        "tempo_mode": tempo_mode,
        "tempo_events": len(tl.tempo_changes(tpb)),
        "bar_offset_sec": round(bar_offset_sec, 4),
        "time_signature": f"{ts_num}/{ts_den}",
        "tracks": [],
    }

    used_channels: set[int] = set()
    strength = max(0.0, min(1.0, float(args.quantize_strength)))

    for idx, spec in enumerate(stems):
        midi_path = Path(spec["midi_path"])
        if not midi_path.is_file():
            print(f"[merge] SKIP missing: {midi_path}")
            continue
        name = spec.get("name", f"Track {idx + 1}")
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
        items: list[BeatNoteItem] = []
        for n in notes:
            raw_sb = tl.beats_at(n.start_sec)
            raw_eb = tl.beats_at(n.end_sec)
            sb, eb = raw_sb, raw_eb
            if args.quantize_grid > 0 and strength > 0.0:
                q = float(args.quantize_grid)
                q_sb = round(sb * q) / q
                q_eb = max(q_sb + 1.0 / q, round(eb * q) / q)
                sb = sb + strength * (q_sb - sb)
                eb = eb + strength * (q_eb - eb)
            if eb - sb < args.min_duration_beats:
                eb = sb + args.min_duration_beats
            if raw_eb - raw_sb < 0.03125:
                raw_eb = raw_sb + 0.03125
            items.append(BeatNoteItem(sb, eb, raw_sb, raw_eb, n.pitch, n.velocity))

        if fill_this and fill_gaps > 0 and not is_drum:
            items = apply_fill_gaps(items, fill_gaps)

        raw_count = len(items)
        mono_mode = spec.get("monophonic", "")
        if not mono_mode and not is_drum:
            lname = name.lower()
            if args.vocal_mono and lname in {"vocals", "voice"}:
                mono_mode = "highest"
            elif args.bass_lowest and "bass" in lname:
                mono_mode = "lowest"
        if mono_mode in {"highest", "lowest"}:
            items = apply_monophonic_filter(items, mode=mono_mode)

        stem_target_vel = int(spec.get("target_velocity", args.drum_velocity if is_drum else args.target_velocity))
        if stem_target_vel > 0:
            items = normalize_velocities(items, stem_target_vel)

        score_mid.tracks.append(_build_track(name, ch, program, is_drum, items, tpb, use_raw=False))
        if daw_mid is not None:
            daw_mid.tracks.append(_build_track(name, ch, program, is_drum, items, tpb, use_raw=True))

        summary["tracks"].append(
            {
                "name": name,
                "channel": ch,
                "program": program,
                "raw_notes": raw_count,
                "notes": len(items),
                "monophonic": mono_mode or "none",
                "target_velocity": stem_target_vel,
            }
        )
        print(
            f"[merge] Track '{name}' (ch={ch}, prog={program}, mono={mono_mode or 'off'}, "
            f"target_vel={stem_target_vel}): {raw_count} -> {len(items)} notes"
        )

    out_path = Path(args.output_mid)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    score_mid.save(str(out_path))
    print(f"[merge] Saved Score MIDI -> {out_path} ({out_path.stat().st_size} bytes)")
    if daw_mid is not None and args.out_daw_mid:
        daw_path = Path(args.out_daw_mid)
        daw_path.parent.mkdir(parents=True, exist_ok=True)
        daw_mid.save(str(daw_path))
        print(f"[merge] Saved DAW MIDI   -> {daw_path} ({daw_path.stat().st_size} bytes)")
    print(f"[merge] Summary: {json.dumps(summary, ensure_ascii=False)}")


if __name__ == "__main__":
    main()
