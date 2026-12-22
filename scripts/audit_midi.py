"""Automated playability & notation QA gate for MIDI + optional MusicXML + optional Audio offset."""

from __future__ import annotations

import argparse
import collections
import json
import statistics
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import mido

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def midi_to_name(p: int) -> str:
    return f"{NOTE_NAMES[p % 12]}{p // 12 - 1}"


def audit_musicxml(xml_path: Path) -> dict[str, Any]:
    tree = ET.parse(str(xml_path))
    root = tree.getroot()
    parts = root.findall("part")
    pl = {sp.attrib.get("id", ""): (sp.findtext("part-name") or "") for sp in root.findall("./part-list/score-part")}

    mid_clefs = 0
    rest_only_measures = 0
    total_measures = 0
    duplicate_names = []
    for p in parts:
        pid = p.attrib.get("id", "")
        pname = pl.get(pid, "")
        if "," in pname:
            duplicate_names.append(pname)
        ms = p.findall("measure")
        total_measures += len(ms)
        for mi, m in enumerate(ms):
            if mi > 0:
                mid_clefs += len(m.findall("./attributes/clef"))
            notes = m.findall("note")
            if notes and all(n.find("rest") is not None for n in notes):
                rest_only_measures += 1

    note_types = collections.Counter(
        n.findtext("type") for n in root.findall(".//note") if n.find("rest") is None
    )
    key_fifths = [k.findtext("fifths") for k in root.findall(".//attributes/key") if k.findtext("fifths") is not None]
    sound_tempos = [s.attrib.get("tempo") for s in root.findall(".//sound[@tempo]")]

    return {
        "file": str(xml_path),
        "parts": len(parts),
        "total_measures": total_measures,
        "rest_only_measures": rest_only_measures,
        "mid_score_clefs": mid_clefs,
        "dynamics_count": len(root.findall(".//dynamics")),
        "harmony_chords": len(root.findall(".//harmony")),
        "ties_count": len(root.findall('.//tie[@type="start"]')),
        "tuplets_count": len(root.findall(".//time-modification")),
        "key_fifths_first": key_fifths[0] if key_fifths else None,
        "sound_tempo_events": len(sound_tempos),
        "duplicate_part_names": duplicate_names,
        "note_types": dict(note_types),
    }


def audit_midi(path: Path, *, xml_path: Path | None = None, audio_path: Path | None = None) -> dict[str, Any]:
    mid = mido.MidiFile(str(path))
    tpb = max(1, mid.ticks_per_beat)
    tempos: list[float] = []
    time_sigs: list[str] = []
    markers: list[str] = []
    tracks_report: list[dict[str, Any]] = []

    for idx, tr in enumerate(mid.tracks):
        name = f"Track {idx}"
        programs: set[int] = set()
        abs_tick = 0
        active: dict[tuple[int, int], list[tuple[int, int]]] = {}
        notes: list[tuple[int, int, int, int, int]] = []
        for msg in tr:
            abs_tick += msg.time
            if msg.type == "track_name":
                name = msg.name
            elif msg.type == "set_tempo":
                tempos.append(round(mido.tempo2bpm(msg.tempo), 2))
            elif msg.type == "time_signature":
                time_sigs.append(f"{msg.numerator}/{msg.denominator}")
            elif msg.type == "marker":
                markers.append(msg.text)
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

        events = []
        for st, et, _, _, _ in notes:
            events.append((st, 1))
            events.append((et, -1))
        events.sort(key=lambda x: (x[0], x[1]))
        cur = 0
        max_poly = 0
        for _, d in events:
            cur += d
            if cur > max_poly:
                max_poly = cur

        poly_notes = 0
        ends: list[int] = []
        for st, et, _, _, _ in notes:
            ends = [e for e in ends if e > st + max(1, tpb // 32)]
            if ends:
                poly_notes += 1
            ends.append(et)

        channels = sorted({x[4] for x in notes})
        tracks_report.append(
            {
                "track": name,
                "channels": channels,
                "programs": sorted(programs),
                "notes": n,
                "range": f"{midi_to_name(pitches[0])}..{midi_to_name(pitches[-1])}",
                "p5_p95": f"{midi_to_name(p5)}..{midi_to_name(p95)}",
                "max_poly": max_poly,
                "poly_pct": round(100.0 * poly_notes / n, 1),
                "avg_vel": round(statistics.mean(vels), 1),
                "vel_std": round(statistics.pstdev(vels), 1) if n > 1 else 0.0,
                "vel_range": f"{min(vels)}..{max(vels)}",
            }
        )

    warnings: list[str] = []
    fails: list[str] = []
    guitar_notes = 0
    piano_notes = 0
    for t in tracks_report:
        lname = t["track"].lower()
        if "guitar" in lname:
            guitar_notes += t["notes"]
            if t["max_poly"] > 6:
                fails.append(f"FAIL [guitar]: max_poly={t['max_poly']} > 6 (impossible on 6-string guitar!)")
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
        fails.append(
            f"FAIL [piano-eaten]: piano={piano_notes} vs guitar={guitar_notes} (piano chords likely dumped into guitar!)"
        )

    xml_report = None
    if xml_path is not None and xml_path.is_file():
        xml_report = audit_musicxml(xml_path)
        if xml_report["mid_score_clefs"] > 4:
            warnings.append(f"WARN [xml-clefs]: {xml_report['mid_score_clefs']} mid-score clef changes detected")
        if xml_report["dynamics_count"] == 0:
            warnings.append("WARN [xml-dynamics]: 0 <dynamics> markings in MusicXML (MuseScore playback will be flat)")

    offset_report = None
    if audio_path is not None and audio_path.is_file():
        try:
            from audio_guided_clean import load_audio_mono, measure_audio_midi_offset_ms

            mono, sr = load_audio_mono(audio_path)
            offset_report = measure_audio_midi_offset_ms(mono, sr, mid)
            if abs(offset_report["offset_ms"]) > 35.0 and offset_report["confidence"] >= 2.0:
                warnings.append(
                    f"WARN [audio-offset]: WAV-MIDI offset={offset_report['offset_ms']:+.1f}ms "
                    f"(conf={offset_report['confidence']}; shift WAV in DAW, keep MIDI on barlines)"
                )
        except Exception as exc:
            offset_report = {"error": str(exc)}

    status = "fail" if fails else ("warn" if warnings else "pass")
    return {
        "file": str(path),
        "status": status,
        "tpb": tpb,
        "median_bpm": round(statistics.median(tempos), 2) if tempos else None,
        "bpm_events": len(tempos),
        "time_sigs": sorted(set(time_sigs)),
        "markers": markers[:5],
        "tracks": tracks_report,
        "musicxml": xml_report,
        "audio_offset": offset_report,
        "fails": fails,
        "warnings": warnings,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit MIDI (+ optional MusicXML & Audio offset) playability QA gate.")
    parser.add_argument("midi", nargs="+", help="One or more .mid files")
    parser.add_argument("--xml", default=None, help="Optional MusicXML to audit alongside the first MIDI")
    parser.add_argument("--audio", default=None, help="Optional audio (.wav/.mp3) for +/-600ms offset check")
    parser.add_argument("--json", action="store_true", help="Print JSON to stdout")
    parser.add_argument("--json-out", default=None, help="Write JSON report to file")
    parser.add_argument("--strict", action="store_true", help="Exit with code 6 if any FAIL is triggered")
    args = parser.parse_args()

    reports = []
    for i, p in enumerate(args.midi):
        reports.append(
            audit_midi(
                Path(p),
                xml_path=Path(args.xml) if (i == 0 and args.xml) else None,
                audio_path=Path(args.audio) if (i == 0 and args.audio) else None,
            )
        )

    if args.json_out:
        out_p = Path(args.json_out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(reports[0] if len(reports) == 1 else reports, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(reports, ensure_ascii=False, indent=2))
    else:
        for r in reports:
            print(
                f"=== {Path(r['file']).name} | status={r['status'].upper()} | "
                f"bpm={r['median_bpm']} ({r['bpm_events']} evts) | ts={','.join(r['time_sigs'])} ==="
            )
            for t in r["tracks"]:
                print(
                    f"  {t['track']:<22} ch={t['channels']} prog={t['programs']} "
                    f"notes={t['notes']:>4} range={t['range']:<8} p5-95={t['p5_p95']:<8} "
                    f"max_poly={t['max_poly']:>2} ({t['poly_pct']:>4.1f}%) "
                    f"vel={t['avg_vel']:>5.1f} [{t['vel_range']}]"
                )
            if r.get("musicxml"):
                x = r["musicxml"]
                print(
                    f"  [MusicXML] parts={x['parts']} measures={x['total_measures']} rest_m={x['rest_only_measures']} "
                    f"mid_clefs={x['mid_score_clefs']} dyns={x['dynamics_count']} chords={x['harmony_chords']} "
                    f"key_fifths={x['key_fifths_first']} tempos={x['sound_tempo_events']}"
                )
            if r.get("audio_offset") and "offset_ms" in r["audio_offset"]:
                ao = r["audio_offset"]
                print(f"  [AudioOffset] WAV-MIDI={ao['offset_ms']:+.1f}ms (conf={ao['confidence']}, bar_offset={ao['bar_offset_sec']}s)")
            for msg in r["fails"] + r["warnings"]:
                print(f"  >>> {msg}")

    if args.strict and any(r["status"] == "fail" for r in reports):
        sys.exit(6)


if __name__ == "__main__":
    main()
