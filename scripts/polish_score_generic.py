import argparse
import re
import xml.etree.ElementTree as ET
from pathlib import Path


def strip_ns(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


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
        ct = ET.SubElement(c, "credit-type")
        ct.text = credit_type
    attrs = {
        "justify": justify,
        "valign": valign,
        "default-x": str(default_x),
        "default-y": str(default_y),
        "font-size": str(font_size),
    }
    if font_style:
        attrs["font-style"] = font_style
    cw = ET.SubElement(c, "credit-words", attrs)
    cw.text = text
    return c


def insert_after_attributes(measure: ET.Element, elem: ET.Element) -> None:
    idx = 0
    for i, ch in enumerate(list(measure)):
        if ch.tag == "attributes":
            idx = i + 1
            break
    measure.insert(idx, elem)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generic MusicXML polisher for multi-track audio2mscz.")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--title", default="Untitled Score")
    parser.add_argument("--subtitle", default="")
    parser.add_argument("--composer", default="DoctorZhang")
    parser.add_argument("--bpm", type=float, default=0.0, help="Global clean BPM (0 = keep first detected)")
    parser.add_argument("--tempo-label", default="", help="Optional expression word (e.g. Moderato)")
    args = parser.parse_args()

    tree = ET.parse(args.input)
    root = tree.getroot()

    # Work title & identification
    work = root.find("work")
    if work is None:
        work = ET.Element("work")
        root.insert(0, work)
    wt = work.find("work-title")
    if wt is None:
        wt = ET.SubElement(work, "work-title")
    wt.text = args.title

    ident = root.find("identification")
    if ident is None:
        ident = ET.Element("identification")
        root.insert(1, ident)
    creator = ident.find("./creator[@type='composer']")
    if creator is None:
        creator = ET.SubElement(ident, "creator", {"type": "composer"})
    creator.text = args.composer

    # Replace credits cleanly
    for old_c in list(root.findall("credit")):
        root.remove(old_c)
    insert_pos = list(root).index(root.find("part-list")) if root.find("part-list") is not None else 2
    credits = [
        make_credit(1, args.title, 22, "center", "top", 595, 1626, credit_type="title"),
        make_credit(1, args.composer, 10, "right", "bottom", 1110, 1480, credit_type="composer"),
    ]
    if args.subtitle:
        credits.insert(
            1,
            make_credit(1, args.subtitle, 13, "center", "top", 595, 1565, credit_type="subtitle", font_style="italic"),
        )
    for offset, cr in enumerate(credits):
        root.insert(insert_pos + offset, cr)

    # First detected tempo if not specified
    detected_bpm = 120.0
    for s in root.findall(".//sound[@tempo]"):
        try:
            val = float(s.attrib["tempo"])
            if 20 <= val <= 320:
                detected_bpm = val
                break
        except ValueError:
            pass
    target_bpm = int(round(args.bpm if args.bpm > 0 else detected_bpm))

    # Strip all noisy per-measure <sound tempo> directions and forced page/system breaks
    removed_tempos = 0
    removed_breaks = 0
    for part in root.findall("part"):
        for measure in part.findall("measure"):
            for pr in list(measure.findall("print")):
                if "new-system" in pr.attrib:
                    del pr.attrib["new-system"]
                    removed_breaks += 1
                if "new-page" in pr.attrib:
                    del pr.attrib["new-page"]
                    removed_breaks += 1
                if len(pr) == 0 and len(pr.attrib) == 0:
                    measure.remove(pr)

            for d in list(measure.findall("direction")):
                has_sound_tempo = d.find("./sound[@tempo]") is not None
                has_metronome = d.find("./direction-type/metronome") is not None
                if has_sound_tempo or has_metronome:
                    measure.remove(d)
                    removed_tempos += 1

    # Add single clean global tempo mark on Part 1, Measure 1
    first_part = root.find("part")
    if first_part is not None:
        first_m = first_part.find("measure")
        if first_m is not None:
            d = ET.Element("direction", {"placement": "above"})
            if args.tempo_label:
                dt1 = ET.SubElement(d, "direction-type")
                w = ET.SubElement(dt1, "words", {"font-weight": "bold", "font-size": "12"})
                w.text = args.tempo_label + " "
            dt2 = ET.SubElement(d, "direction-type")
            met = ET.SubElement(dt2, "metronome", {"parentheses": "no"})
            ET.SubElement(met, "beat-unit").text = "quarter"
            ET.SubElement(met, "per-minute").text = str(target_bpm)
            ET.SubElement(d, "sound", {"tempo": str(target_bpm)})
            insert_after_attributes(first_m, d)

    # Ensure final light-heavy barline on every part
    for part in root.findall("part"):
        measures = part.findall("measure")
        if measures:
            last_m = measures[-1]
            bl = last_m.find("./barline[@location='right']")
            if bl is None:
                bl = ET.SubElement(last_m, "barline", {"location": "right"})
            bs = bl.find("bar-style")
            if bs is None:
                bs = ET.SubElement(bl, "bar-style")
            bs.text = "light-heavy"

    # Write clean XML
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ET.indent(tree, space="  ")
    tree.write(str(out_path), encoding="utf-8", xml_declaration=True)
    print(
        f"[polish_generic] Title='{args.title}' BPM={target_bpm} "
        f"removed_tempos={removed_tempos} removed_breaks={removed_breaks} -> {out_path}"
    )


if __name__ == "__main__":
    main()
