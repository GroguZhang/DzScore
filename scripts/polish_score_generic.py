"""Unified MusicXML polisher for DzScore (integrates score engraving + key/chord detection).

Capabilities:
- Sets clean title, subtitle, composer, and final light-heavy barlines.
- Removes forced new-system / new-page breaks so MuseScore lays out cleanly.
- Tempo hygiene:
  * Fixed mode (default): writes one clean metronome + <sound tempo> on Part 1 Measure 1.
  * --preserve-tempo-map: keeps all playback <sound tempo> events while dropping redundant visual
    <metronome> markings after Measure 1 (prevents PDF clutter while keeping MIDI/XML playback in sync!).
- Playable polish (--polish-level playable, default):
  * Deduplicates MuseScore's repeated <part-name> ("Electric Piano, electric piano" -> "Electric Piano").
  * Locks Piano / Electric Piano grand staff clefs (Staff 1 = G2, Staff 2 = F4), eliminating mid-score clef churn.
  * Writes real MusicXML <dynamics> markings (pp/p/mp/mf/f) across all 35 MuScriptor instrument families
    so MuseScore 4 plays with balanced ensemble hierarchy out-of-the-box.
- Automatic Key Signature + Transposing-Instrument Pitch Respelling + Optional Chord Symbols (<harmony>),
  powered by scripts/harmony_and_key.py (zero new dependencies!).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

# Ensure sibling script imports work regardless of CWD
_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from harmony_and_key import apply_key_and_chords  # noqa: E402

# Real <dynamics> markings respected by MuseScore 4 across all 35 MuScriptor instrument groups
DYNAMICS_RULES: list[tuple[tuple[str, ...], str]] = [
    (("drum", "percussion", "timpani"), "pp"),
    (("guitar",), "p"),
    (("bass", "contrabass", "tuba", "synth_pad", "pad", "organ"), "mp"),
    (("piano", "string_ensemble", "synth_strings", "strings", "harp", "chromatic", "brass", "trombone", "horn", "viola", "cello", "bassoon"), "mf"),
    (("sax", "voice", "vocal", "tenor", "soprano", "alto", "violin", "flute", "clarinet", "oboe", "trumpet", "synth_lead", "lead"), "f"),
]


def _pick_dynamic(part_name: str) -> str:
    low = part_name.lower()
    for keys, dyn in DYNAMICS_RULES:
        if any(k in low for k in keys):
            return dyn
    return "mf"


def deduplicate_part_name(name: str) -> str:
    """Turn 'Electric Piano, electric piano' -> 'Electric Piano' and 'Soprano Saxophone, soprano and alto sax' -> 'Soprano Saxophone'."""
    if "," not in name:
        return name.strip()
    parts = [p.strip() for p in name.split(",") if p.strip()]
    if len(parts) <= 1:
        return name.strip()
    # Keep first segment if second segment's core words overlap strongly with the first
    w0 = set(re.findall(r"[a-z0-9]+", parts[0].lower()))
    w1 = set(re.findall(r"[a-z0-9]+", parts[1].lower()))
    if w1 <= w0 or (w0 & w1 and len(w0 & w1) >= min(len(w0), len(w1)) * 0.5):
        return parts[0]
    if any(k in parts[0].lower() for k in ("saxophone", "bass", "guitar", "piano", "percussion", "drum", "voice", "tenor", "soprano")):
        return parts[0]
    return name.strip()


def make_credit(
    page: int,
    text: str,
    font_size: int,
    justify: str,
    valign: str,
    default_x: int,
    default_y: int,
    credit_type: str | None = None,
    font_style: str | None = None,
) -> ET.Element:
    c = ET.Element("credit", {"page": str(page)})
    if credit_type:
        ET.SubElement(c, "credit-type").text = credit_type
    attrs = {
        "justify": justify,
        "valign": valign,
        "default-x": str(default_x),
        "default-y": str(default_y),
        "font-size": str(font_size),
    }
    if font_style:
        attrs["font-style"] = font_style
    ET.SubElement(c, "credit-words", attrs).text = text
    return c


def make_dynamics_dir(dyn_tag: str, staff: int = 0) -> ET.Element:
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


def polish_musicxml(
    in_xml: Path,
    out_xml: Path,
    *,
    title: str = "Untitled Score",
    subtitle: str = "",
    composer: str = "",
    bpm: float = 0.0,
    tempo_label: str = "",
    preserve_tempo_map: bool = False,
    polish_level: str = "playable",
    midi_path: Path | None = None,
    auto_key: bool = True,
    key_override: str = "",
    add_chords: bool = False,
) -> dict[str, Any]:
    tree = ET.parse(str(in_xml))
    root = tree.getroot()

    # Work title & composer
    work = root.find("work")
    if work is None:
        work = ET.Element("work")
        root.insert(0, work)
    wt = work.find("work-title")
    if wt is None:
        wt = ET.SubElement(work, "work-title")
    wt.text = title

    ident = root.find("identification")
    if ident is None:
        ident = ET.Element("identification")
        root.insert(1, ident)
    creator = ident.find("./creator[@type='composer']")
    composer_clean = (composer or "").strip()
    if composer_clean:
        if creator is None:
            creator = ET.SubElement(ident, "creator", {"type": "composer"})
        creator.text = composer_clean
    elif creator is not None:
        ident.remove(creator)

    # Credits
    for old_c in list(root.findall("credit")):
        root.remove(old_c)
    pl_el = root.find("part-list")
    insert_pos = list(root).index(pl_el) if pl_el is not None else 2
    credits = [
        make_credit(1, title, 22, "center", "top", 595, 1626, credit_type="title"),
    ]
    if subtitle:
        credits.append(
            make_credit(1, subtitle, 13, "center", "top", 595, 1565, credit_type="subtitle", font_style="italic"),
        )
    if composer_clean:
        credits.append(
            make_credit(1, composer_clean, 10, "right", "bottom", 1110, 1480, credit_type="composer"),
        )
    for offset, cr in enumerate(credits):
        root.insert(insert_pos + offset, cr)

    # First detected tempo
    detected_bpm = 120.0
    for s in root.findall(".//sound[@tempo]"):
        try:
            val = float(s.attrib["tempo"])
            if 20 <= val <= 320:
                detected_bpm = val
                break
        except ValueError:
            pass
    target_bpm = int(round(bpm if bpm > 0 else detected_bpm))

    # Map & optionally deduplicate part names
    part_names: dict[str, str] = {}
    renamed_parts = 0
    if pl_el is not None:
        for sp in pl_el.findall("score-part"):
            pid = sp.attrib.get("id", "")
            pn_el = sp.find("part-name")
            raw_name = (pn_el.text or "") if pn_el is not None else ""
            if polish_level == "playable" and pn_el is not None and raw_name:
                clean_name = deduplicate_part_name(raw_name)
                if clean_name != raw_name:
                    pn_el.text = clean_name
                    renamed_parts += 1
                part_names[pid] = clean_name
            else:
                part_names[pid] = raw_name

    # Clean forced breaks, tempo clutter, piano clef churn, and insert dynamics
    removed_tempos = 0
    removed_breaks = 0
    clef_churn_removed = 0
    dynamics_added = 0

    for part in root.findall("part"):
        pid = part.attrib.get("id", "")
        pname = part_names.get(pid, "")
        low_name = pname.lower()
        is_keyboard = "piano" in low_name or "organ" in low_name or "harp" in low_name
        measures = part.findall("measure")

        seen_metronome = False
        for mi, measure in enumerate(measures):
            # Remove forced layout breaks
            for pr in list(measure.findall("print")):
                if "new-system" in pr.attrib:
                    del pr.attrib["new-system"]
                    removed_breaks += 1
                if "new-page" in pr.attrib:
                    del pr.attrib["new-page"]
                    removed_breaks += 1
                if len(pr) == 0 and len(pr.attrib) == 0:
                    measure.remove(pr)

            # Tempo handling
            for d in list(measure.findall("direction")):
                has_sound_tempo = d.find("./sound[@tempo]") is not None
                has_metronome = d.find("./direction-type/metronome") is not None
                if not (has_sound_tempo or has_metronome):
                    continue
                if preserve_tempo_map:
                    # Keep playback <sound tempo>, hide redundant visual <metronome> after first
                    if has_metronome:
                        if seen_metronome:
                            for dt in list(d.findall("direction-type")):
                                if dt.find("metronome") is not None:
                                    d.remove(dt)
                            if d.find("./sound[@tempo]") is None and len(d) == 0:
                                measure.remove(d)
                            removed_tempos += 1
                        else:
                            seen_metronome = True
                else:
                    measure.remove(d)
                    removed_tempos += 1

            # Playable polish: eliminate mid-score keyboard clef churn & duplicate dynamics
            if polish_level == "playable":
                if is_keyboard and mi > 0:
                    for attrs in list(measure.findall("attributes")):
                        for cl in list(attrs.findall("clef")):
                            attrs.remove(cl)
                            clef_churn_removed += 1
                        if len(attrs) == 0:
                            measure.remove(attrs)
                for d in list(measure.findall("direction")):
                    if d.find("./direction-type/dynamics") is not None:
                        measure.remove(d)

        # Lock Piano / Electric Piano Measure 1 clefs (Staff 1 = G2, Staff 2 = F4)
        if polish_level == "playable" and is_keyboard and measures:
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

        # Insert real <dynamics> at measure 1
        if polish_level == "playable" and measures:
            dyn_tag = _pick_dynamic(pname)
            has_two_staves = measures[0].find("./attributes/staves") is not None
            insert_after_attributes(measures[0], make_dynamics_dir(dyn_tag, staff=1 if has_two_staves else 0))
            dynamics_added += 1

        # Final light-heavy barline
        if measures:
            last_m = measures[-1]
            bl = last_m.find("./barline[@location='right']")
            if bl is None:
                bl = ET.SubElement(last_m, "barline", {"location": "right"})
            bs = bl.find("bar-style")
            if bs is None:
                bs = ET.SubElement(bl, "bar-style")
            bs.text = "light-heavy"

    # Insert single clean tempo mark on Part 1 Measure 1 (when not preserving raw tempo map)
    first_part = root.find("part")
    if first_part is not None and not preserve_tempo_map:
        first_m = first_part.find("measure")
        if first_m is not None:
            d = ET.Element("direction", {"placement": "above"})
            if tempo_label:
                dt1 = ET.SubElement(d, "direction-type")
                w = ET.SubElement(dt1, "words", {"font-weight": "bold", "font-size": "12"})
                w.text = tempo_label + " "
            dt2 = ET.SubElement(d, "direction-type")
            met = ET.SubElement(dt2, "metronome", {"parentheses": "no"})
            ET.SubElement(met, "beat-unit").text = "quarter"
            ET.SubElement(met, "per-minute").text = str(target_bpm)
            ET.SubElement(d, "sound", {"tempo": str(target_bpm)})
            insert_after_attributes(first_m, d)

    # Automatic Key Signature + Transposing Respelling + Optional Chord Symbols
    harmony_info: dict[str, Any] = {}
    if midi_path is not None and midi_path.is_file() and (auto_key or key_override or add_chords):
        harmony_info = apply_key_and_chords(
            root,
            midi_path,
            auto_key=auto_key,
            key_override=key_override,
            add_chords=add_chords,
        )

    out_xml.parent.mkdir(parents=True, exist_ok=True)
    ET.indent(tree, space="  ")
    tree.write(str(out_xml), encoding="utf-8", xml_declaration=True)

    return {
        "title": title,
        "bpm": target_bpm,
        "preserve_tempo_map": preserve_tempo_map,
        "polish_level": polish_level,
        "removed_tempos": removed_tempos,
        "removed_breaks": removed_breaks,
        "clef_churn_removed": clef_churn_removed,
        "renamed_parts": renamed_parts,
        "dynamics_added": dynamics_added,
        "harmony": harmony_info,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Unified MusicXML polisher for DzScore.")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--title", default="Untitled Score")
    parser.add_argument("--subtitle", default="")
    parser.add_argument("--composer", default="")
    parser.add_argument("--bpm", type=float, default=0.0, help="Global clean BPM (0 = keep first detected)")
    parser.add_argument("--tempo-label", default="", help="Optional expression word (e.g. Moderato)")
    parser.add_argument("--preserve-tempo-map", action="store_true", help="Keep <sound tempo> events, hide duplicate visual metronomes")
    parser.add_argument("--polish-level", choices=["basic", "playable"], default="playable")
    parser.add_argument("--midi", default=None, help="Aligned MIDI path for key detection & chord symbols")
    parser.add_argument("--no-auto-key", action="store_true", help="Disable automatic key signature detection/respelling")
    parser.add_argument("--key", default="", help="Explicit key override, e.g. 'F minor' or 'Bb'")
    parser.add_argument("--add-chords", action="store_true", help="Insert detected <harmony> chord symbols")
    parser.add_argument("--json-out", default=None)
    args = parser.parse_args()

    res = polish_musicxml(
        Path(args.input),
        Path(args.output),
        title=args.title,
        subtitle=args.subtitle,
        composer=args.composer,
        bpm=args.bpm,
        tempo_label=args.tempo_label,
        preserve_tempo_map=args.preserve_tempo_map,
        polish_level=args.polish_level,
        midi_path=Path(args.midi) if args.midi else None,
        auto_key=not args.no_auto_key,
        key_override=args.key,
        add_chords=args.add_chords,
    )
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    h = res.get("harmony") or {}
    print(
        f"[polish] Title='{res['title']}' BPM={res['bpm']} level={res['polish_level']} "
        f"key={h.get('applied_key')} chords={h.get('chords_written', 0)} "
        f"clefs_removed={res['clef_churn_removed']} dyns={res['dynamics_added']} "
        f"tempos_removed={res['removed_tempos']} breaks_removed={res['removed_breaks']} -> {args.output}"
    )


if __name__ == "__main__":
    main()
