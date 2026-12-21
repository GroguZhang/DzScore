import argparse
import xml.etree.ElementTree as ET
from pathlib import Path

import mido


DEFAULT_VEL_RULES = [
    ("drum", 50),
    ("bass", 68),
    ("guitar", 62),
    ("piano", 78),
    ("string", 76),
    ("sax", 92),
    ("clarinet", 90),
    ("violin", 90),
    ("cello", 84),
    ("flute", 88),
    ("voice", 92),
    ("vocal", 92),
]

DEFAULT_XML_VOL = [
    ("drum", 48),
    ("bass", 68),
    ("guitar", 62),
    ("piano", 78),
    ("string", 76),
    ("sax", 94),
    ("clarinet", 92),
    ("violin", 92),
    ("cello", 86),
    ("flute", 90),
    ("voice", 94),
    ("vocal", 94),
]


def pick_val(name: str, rules: list[tuple[str, int]], default: int = 78) -> int:
    lname = name.lower()
    for key, val in rules:
        if key in lname:
            return val
    return default


def rebalance_midi(in_mid: Path, out_mid: Path) -> None:
    mid = mido.MidiFile(str(in_mid))
    for tr in mid.tracks:
        name = ""
        for msg in tr:
            if msg.type == "track_name":
                name = msg.name
                break
        if not name:
            continue
        target = pick_val(name, DEFAULT_VEL_RULES, default=78)
        for msg in tr:
            if msg.type == "note_on" and msg.velocity > 0:
                msg.velocity = target
        print(f"[rebalance_mid] '{name}' -> vel={target}")
    out_mid.parent.mkdir(parents=True, exist_ok=True)
    mid.save(str(out_mid))
    print(f"[rebalance_mid] Saved -> {out_mid}")


def rebalance_musicxml(in_xml: Path, out_xml: Path) -> None:
    tree = ET.parse(str(in_xml))
    root = tree.getroot()
    part_list = root.find("part-list")
    if part_list is not None:
        for sp in part_list.findall("score-part"):
            pn = sp.findtext("part-name") or ""
            target = pick_val(pn, DEFAULT_XML_VOL, default=78)
            mi = sp.find("midi-instrument")
            if mi is None:
                mi = ET.SubElement(sp, "midi-instrument", {"id": sp.attrib.get("id", "P1") + "-I1"})
            vol = mi.find("volume")
            if vol is None:
                vol = ET.SubElement(mi, "volume")
            vol.text = f"{float(target):.2f}"
            print(f"[rebalance_xml] '{pn}' -> volume={target}")
    out_xml.parent.mkdir(parents=True, exist_ok=True)
    ET.indent(tree, space="  ")
    tree.write(str(out_xml), encoding="utf-8", xml_declaration=True)
    print(f"[rebalance_xml] Saved -> {out_xml}")


def main() -> None:
    p = argparse.ArgumentParser(description="Balance playback volumes in MIDI and MusicXML without touching notation.")
    p.add_argument("--in-mid")
    p.add_argument("--out-mid")
    p.add_argument("--in-xml")
    p.add_argument("--out-xml")
    args = p.parse_args()
    if args.in_mid and args.out_mid:
        rebalance_midi(Path(args.in_mid), Path(args.out_mid))
    if args.in_xml and args.out_xml:
        rebalance_musicxml(Path(args.in_xml), Path(args.out_xml))


if __name__ == "__main__":
    main()
