import argparse
import xml.etree.ElementTree as ET
from pathlib import Path

import mido


def apply_mono_lowest_and_cap(
    notes: list[tuple[int, int, int, int, int]],
    tpb: int,
    max_pitch: int = 58,  # A#3 upper bound for electric bass
    onset_win_frac: float = 0.15,
) -> list[tuple[int, int, int, int, int]]:
    """Keep lowest note per onset window and drop high leaked chords above max_pitch."""
    filtered = [n for n in notes if n[2] <= max_pitch]
    if not filtered:
        return []
    win = int(round(tpb * onset_win_frac))
    filtered.sort(key=lambda x: (x[0], x[2]))
    clusters: list[list[tuple[int, int, int, int, int]]] = []
    for n in filtered:
        if clusters and (n[0] - clusters[-1][0][0]) <= win:
            clusters[-1].append(n)
        else:
            clusters.append([n])
    chosen = [min(cl, key=lambda x: (x[2], -(x[1] - x[0]))) for cl in clusters]
    out = []
    for i, (s, e, p, v, ch) in enumerate(chosen):
        if i + 1 < len(chosen) and e > chosen[i + 1][0]:
            e = max(s + tpb // 16, chosen[i + 1][0])
        out.append((s, e, p, v, ch))
    return out


def cap_guitar_polyphony(
    notes: list[tuple[int, int, int, int, int]],
    tpb: int,
    min_pitch: int = 40,  # E2 (low E string)
    max_poly: int = 4,
    onset_win_frac: float = 0.12,
) -> list[tuple[int, int, int, int, int]]:
    """Make guitar voicings playable: drop below E2 and cap simultaneous onset notes to max_poly."""
    filtered = [n for n in notes if n[2] >= min_pitch]
    if not filtered:
        return []
    win = int(round(tpb * onset_win_frac))
    filtered.sort(key=lambda x: (x[0], x[2]))
    clusters: list[list[tuple[int, int, int, int, int]]] = []
    for n in filtered:
        if clusters and (n[0] - clusters[-1][0][0]) <= win:
            clusters[-1].append(n)
        else:
            clusters.append([n])
    out = []
    for cl in clusters:
        if len(cl) <= max_poly:
            out.extend(cl)
        else:
            # Keep lowest anchor + top (max_poly - 1) melody/guide tones
            cl_sorted = sorted(cl, key=lambda x: x[2])
            picked = [cl_sorted[0]] + cl_sorted[-(max_poly - 1):]
            out.extend(picked)
    out.sort(key=lambda x: (x[0], x[2]))
    return out


def clean_midi(in_mid: Path, out_mid: Path) -> None:
    mid = mido.MidiFile(str(in_mid))
    tpb = mid.ticks_per_beat
    new_mid = mido.MidiFile(type=mid.type, ticks_per_beat=tpb)

    vel_map = {
        "drum": 46,
        "bass": 68,
        "guitar": 58,
        "piano": 78,
        "sax": 96,
    }

    for tr in mid.tracks:
        name = ""
        for m in tr:
            if m.type == "track_name":
                name = m.name
                break
        lname = name.lower()

        # Check if track has notes
        has_notes = any(m.type == "note_on" and m.velocity > 0 for m in tr)
        if not has_notes:
            new_mid.tracks.append(tr.copy())
            continue

        # Parse notes & keep non-note headers
        headers = []
        abs_tick = 0
        active: dict[tuple[int, int], list[tuple[int, int]]] = {}
        notes: list[tuple[int, int, int, int, int]] = []
        for m in tr:
            abs_tick += m.time
            if m.type in {"track_name", "program_change", "set_tempo", "time_signature", "key_signature"}:
                headers.append(m.copy(time=0))
            elif m.type == "note_on" and m.velocity > 0:
                active.setdefault((m.channel, m.note), []).append((abs_tick, m.velocity))
            elif m.type == "note_off" or (m.type == "note_on" and m.velocity == 0):
                stack = active.get((m.channel, m.note))
                if stack:
                    st, vel = stack.pop(0)
                    notes.append((st, abs_tick, m.note, vel, m.channel))

        orig_n = len(notes)
        if "bass" in lname:
            notes = apply_mono_lowest_and_cap(notes, tpb, max_pitch=58)
        elif "guitar" in lname:
            notes = cap_guitar_polyphony(notes, tpb, min_pitch=40, max_poly=4)

        # Pick target velocity
        target_vel = 78
        for k, v in vel_map.items():
            if k in lname:
                target_vel = v
                break

        nt = mido.MidiTrack()
        for h in headers:
            nt.append(h)

        events = []
        for st, et, pitch, _, ch in notes:
            et = max(st + 1, et)
            events.append((st, 1, mido.Message("note_on", note=pitch, velocity=target_vel, channel=ch, time=0)))
            events.append((et, 0, mido.Message("note_off", note=pitch, velocity=0, channel=ch, time=0)))
        events.sort(key=lambda x: (x[0], x[1]))
        prev = 0
        for tk, _, msg in events:
            msg.time = max(0, tk - prev)
            nt.append(msg)
            prev = tk
        nt.append(mido.MetaMessage("end_of_track", time=0))
        new_mid.tracks.append(nt)
        print(f"[clean_mid] '{name}': {orig_n} -> {len(notes)} notes | vel={target_vel}")

    out_mid.parent.mkdir(parents=True, exist_ok=True)
    new_mid.save(str(out_mid))
    print(f"[clean_mid] Saved -> {out_mid}")


def make_dynamics_dir(dyn_tag: str, staff: int = 1) -> ET.Element:
    d = ET.Element("direction", {"placement": "below"})
    dt = ET.SubElement(d, "direction-type")
    dyn = ET.SubElement(dt, "dynamics")
    ET.SubElement(dyn, dyn_tag)
    if staff > 0:
        ET.SubElement(d, "staff").text = str(staff)
    return d


def insert_after_attributes(measure: ET.Element, elem: ET.Element) -> None:
    idx = 0
    for i, ch in enumerate(list(measure)):
        if ch.tag == "attributes":
            idx = i + 1
            break
    measure.insert(idx, elem)


def polish_musicxml(in_xml: Path, out_xml: Path, title: str, subtitle: str, bpm: int) -> None:
    tree = ET.parse(str(in_xml))
    root = tree.getroot()

    # Title / Subtitle
    work = root.find("work")
    if work is None:
        work = ET.Element("work")
        root.insert(0, work)
    wt = work.find("work-title")
    if wt is None:
        wt = ET.SubElement(work, "work-title")
    wt.text = title

    for cr in root.findall("credit"):
        ctype = cr.findtext("credit-type")
        cw = cr.find("credit-words")
        if cw is None:
            continue
        if ctype == "title":
            cw.text = title
        elif ctype == "subtitle":
            cw.text = subtitle

    # Map part id -> name
    part_names: dict[str, str] = {}
    pl = root.find("part-list")
    if pl is not None:
        for sp in pl.findall("score-part"):
            pid = sp.attrib.get("id", "")
            part_names[pid] = sp.findtext("part-name") or ""

    # Dynamics per instrument (MuseScore 4 actually respects <dynamics>!)
    dyn_rules = [
        ("drum", "pp"),
        ("bass", "mp"),
        ("guitar", "p"),
        ("piano", "mf"),
        ("sax", "f"),
    ]

    for part in root.findall("part"):
        pid = part.attrib.get("id", "")
        pname = part_names.get(pid, "").lower()
        is_piano = "piano" in pname

        # Pick dynamic tag
        dyn_tag = "mf"
        for k, v in dyn_rules:
            if k in pname:
                dyn_tag = v
                break

        measures = part.findall("measure")
        clef_removed = 0
        for mi, m in enumerate(measures):
            # Remove mid-score clef churn on Piano (keep Staff 1 Treble / Staff 2 Bass locked)
            if is_piano and mi > 0:
                for attrs in list(m.findall("attributes")):
                    for cl in list(attrs.findall("clef")):
                        attrs.remove(cl)
                        clef_removed += 1
                    if len(attrs) == 0:
                        m.remove(attrs)

            # Remove stray existing dynamics to avoid duplicates
            for d in list(m.findall("direction")):
                if d.find("./direction-type/dynamics") is not None:
                    m.remove(d)

        # Ensure Piano measure 1 has Staff 1 = G2, Staff 2 = F4
        if is_piano and measures:
            attrs1 = measures[0].find("attributes")
            if attrs1 is not None:
                for cl in attrs1.findall("clef"):
                    num = cl.attrib.get("number", "1")
                    sign = cl.find("sign")
                    line = cl.find("line")
                    if num == "1" and sign is not None and line is not None:
                        sign.text = "G"
                        line.text = "2"
                    elif num == "2" and sign is not None and line is not None:
                        sign.text = "F"
                        line.text = "4"

        # Insert clean dynamic marking at measure 1
        if measures:
            insert_after_attributes(measures[0], make_dynamics_dir(dyn_tag, staff=1 if is_piano else 0))

        print(f"[polish_xml] '{part_names.get(pid, pid)}': dynamics=<{dyn_tag}/> clef_churn_removed={clef_removed}")

    # Ensure single clean tempo on Part 1 Measure 1
    first_part = root.find("part")
    if first_part is not None:
        for p in root.findall("part"):
            for m in p.findall("measure"):
                for d in list(m.findall("direction")):
                    if d.find("./sound[@tempo]") is not None or d.find("./direction-type/metronome") is not None:
                        m.remove(d)
                for pr in list(m.findall("print")):
                    pr.attrib.pop("new-system", None)
                    pr.attrib.pop("new-page", None)
                    if len(pr) == 0 and len(pr.attrib) == 0:
                        m.remove(pr)
        m1 = first_part.find("measure")
        if m1 is not None:
            d = ET.Element("direction", {"placement": "above"})
            dt = ET.SubElement(d, "direction-type")
            met = ET.SubElement(dt, "metronome", {"parentheses": "no"})
            ET.SubElement(met, "beat-unit").text = "quarter"
            ET.SubElement(met, "per-minute").text = str(bpm)
            ET.SubElement(d, "sound", {"tempo": str(bpm)})
            insert_after_attributes(m1, d)

    out_xml.parent.mkdir(parents=True, exist_ok=True)
    ET.indent(tree, space="  ")
    tree.write(str(out_xml), encoding="utf-8", xml_declaration=True)
    print(f"[polish_xml] Saved -> {out_xml}")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--in-mid", required=True)
    p.add_argument("--out-mid", required=True)
    p.add_argument("--raw-xml", required=True)
    p.add_argument("--out-xml", required=True)
    p.add_argument("--title", default="Autumn Stroll v2 (Polished)")
    p.add_argument("--subtitle", default="Piano / E-Guitar (4-note) / E-Bass (mono) / Sax / Drums")
    p.add_argument("--bpm", type=int, default=120)
    args = p.parse_args()
    clean_midi(Path(args.in_mid), Path(args.out_mid))
    polish_musicxml(Path(args.raw_xml), Path(args.out_xml), args.title, args.subtitle, args.bpm)


if __name__ == "__main__":
    main()
