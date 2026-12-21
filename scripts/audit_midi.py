import argparse
import json
import statistics
from pathlib import Path

import mido

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def midi_to_name(p: int) -> str:
    return f"{NOTE_NAMES[p % 12]}{p // 12 - 1}"


def audit_midi(path: Path) -> dict:
    mid = mido.MidiFile(str(path))
    tpb = mid.ticks_per_beat
    tempos = []
    time_sigs = []
    tracks_report = []

    for idx, tr in enumerate(mid.tracks):
        name = f"Track {idx}"
        programs = set()
        abs_tick = 0
        active: dict[tuple[int, int], list[tuple[int, int]]] = {}
        notes: list[tuple[int, int, int, int, int]] = []  # (start_t, end_t, pitch, vel, ch)
        for msg in tr:
            abs_tick += msg.time
            if msg.type == "track_name":
                name = msg.name
            elif msg.type == "set_tempo":
                tempos.append(round(mido.tempo2bpm(msg.tempo), 2))
            elif msg.type == "time_signature":
                time_sigs.append(f"{msg.numerator}/{msg.denominator}")
            elif msg.type == "program_change":
                programs.add(msg.program)
            elif msg.type == "note_on" and msg.velocity > 0:
                active.setdefault((msg.channel, msg.note), []).append((abs_tick, msg.velocity))
            elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
                stack = active.get((msg.channel, msg.note))
                if stack:
                    st, vel = stack.pop(0)
                    notes.append((st, abs_tick, msg.note, vel, msg.channel))

        if not notes:
            continue

        notes.sort(key=lambda x: (x[0], x[2]))
        pitches = sorted(n[2] for n in notes)
        vels = [n[3] for n in notes]
        n = len(notes)
        p5 = pitches[max(0, int(0.05 * (n - 1)))]
        p95 = pitches[min(n - 1, int(0.95 * (n - 1)))]

        # Polyphony sweep
        events = []
        for st, et, pitch, _, _ in notes:
            events.append((st, 1))
            events.append((et, -1))
        events.sort(key=lambda x: (x[0], x[1]))
        cur = 0
        max_poly = 0
        for _, d in events:
            cur += d
            if cur > max_poly:
                max_poly = cur

        # % of notes overlapping at least one other note at onset
        poly_notes = 0
        ends: list[int] = []
        for st, et, _, _, _ in notes:
            ends = [e for e in ends if e > st + max(1, tpb // 32)]
            if ends:
                poly_notes += 1
            ends.append(et)

        channels = sorted({x[4] for x in notes})
        tracks_report.append({
            "track": name,
            "channels": channels,
            "programs": sorted(programs),
            "notes": n,
            "range": f"{midi_to_name(pitches[0])}..{midi_to_name(pitches[-1])}",
            "p5_p95": f"{midi_to_name(p5)}..{midi_to_name(p95)}",
            "max_poly": max_poly,
            "poly_pct": round(100.0 * poly_notes / n, 1),
            "avg_vel": round(statistics.mean(vels), 1),
            "vel_range": f"{min(vels)}..{max(vels)}",
        })

    return {
        "file": str(path),
        "tpb": tpb,
        "median_bpm": round(statistics.median(tempos), 2) if tempos else None,
        "bpm_events": len(tempos),
        "time_sigs": sorted(set(time_sigs)),
        "tracks": tracks_report,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit MIDI note counts, pitch ranges, polyphony, and velocity.")
    parser.add_argument("midi", nargs="+", help="One or more .mid files")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    reports = [audit_midi(Path(p)) for p in args.midi]
    if args.json:
        print(json.dumps(reports, ensure_ascii=False, indent=2))
        return

    for r in reports:
        print(f"=== {Path(r['file']).name} | bpm={r['median_bpm']} ({r['bpm_events']} evts) | ts={','.join(r['time_sigs'])} ===")
        warnings = []
        guitar_notes = 0
        piano_notes = 0
        for t in r["tracks"]:
            lname = t["track"].lower()
            print(
                f"  {t['track']:<22} ch={t['channels']} prog={t['programs']} "
                f"notes={t['notes']:>4} range={t['range']:<8} p5-95={t['p5_p95']:<8} "
                f"max_poly={t['max_poly']:>2} ({t['poly_pct']:>4.1f}%) "
                f"vel={t['avg_vel']:>5.1f} [{t['vel_range']}]"
            )
            if "guitar" in lname:
                guitar_notes += t["notes"]
                if t["max_poly"] > 6:
                    warnings.append(f"FAIL [guitar]: max_poly={t['max_poly']} > 6 (impossible on 6-string guitar!)")
            if "piano" in lname:
                piano_notes += t["notes"]
            if "drum" in lname and t["avg_vel"] > 70:
                warnings.append(f"WARN [drums]: avg_vel={t['avg_vel']} > 70 (drums likely overpower mix)")
            if any(k in lname for k in ("sax", "clarinet", "violin", "cello", "flute", "voice", "vocal")):
                if t["max_poly"] > 3 or t["poly_pct"] > 25.0:
                    warnings.append(
                        f"WARN [{t['track']}]: max_poly={t['max_poly']} ({t['poly_pct']}%) looks polyphonic/bleeding"
                    )
        if guitar_notes > 800 and piano_notes < 0.4 * guitar_notes:
            warnings.append(
                f"FAIL [piano-eaten]: piano={piano_notes} vs guitar={guitar_notes} (piano chords likely dumped into guitar!)"
            )
        for w in warnings:
            print(f"  >>> {w}")


if __name__ == "__main__":
    main()
