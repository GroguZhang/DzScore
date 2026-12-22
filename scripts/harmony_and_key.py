"""Zero-dependency (NumPy + mido + stdlib XML) Key Signature & Chord Symbol engine.

Inspired by FartyPants/muscriptor-studio (MIT):
- Krumhansl-Kessler key detection with harmonic support disambiguation across shortlisted keys.
- Viterbi DP chord recognition on beat windows (triads, 7ths, dim, sus4, slash bass, Roman numerals).
- MusicXML key signature rewriting with transposing-instrument support (<transpose><chromatic>),
  consistent sharp/flat pitch respelling, and stale <accidental> removal.
- MusicXML <harmony> chord symbol insertion aligned to measure beat offsets.
"""

from __future__ import annotations

import argparse
import json
import re
import xml.etree.ElementTree as ET
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

import mido
import numpy as np

SHARPS = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
FLATS = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]

# Krumhansl-Kessler tonal profiles
MAJOR_PROFILE = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR_PROFILE = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])

MAJOR_SCALE = frozenset({0, 2, 4, 5, 7, 9, 11})
MINOR_SCALE = frozenset({0, 2, 3, 5, 7, 8, 10, 11})

MAJOR_KEY_NAMES = ["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
MINOR_KEY_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "G#", "A", "Bb", "B"]
FLAT_MAJOR = frozenset({0, 1, 3, 5, 8, 10})
FLAT_MINOR = frozenset({0, 2, 3, 5, 7, 10})
MAJOR_FIFTHS = {0: 0, 1: -5, 2: 2, 3: -3, 4: 4, 5: -1, 6: 6, 7: 1, 8: -4, 9: 3, 10: -2, 11: 5}

# (suffix, intervals, handicap vs triad)
QUALITIES: tuple[tuple[str, tuple[int, ...], float], ...] = (
    ("", (0, 4, 7), 0.0),
    ("m", (0, 3, 7), 0.0),
    ("7", (0, 4, 7, 10), 0.04),
    ("maj7", (0, 4, 7, 11), 0.06),
    ("m7", (0, 3, 7, 10), 0.04),
    ("dim", (0, 3, 6), 0.08),
    ("sus4", (0, 5, 7), 0.08),
)

KINDS_XML = {
    "": ("major", ""),
    "m": ("minor", "m"),
    "7": ("dominant", "7"),
    "maj7": ("major-seventh", "maj7"),
    "m7": ("minor-seventh", "m7"),
    "dim": ("diminished", "dim"),
    "sus4": ("suspended-fourth", "sus4"),
}

STEPS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
SHARP_SPELLING = [("C", 0), ("C", 1), ("D", 0), ("D", 1), ("E", 0), ("F", 0), ("F", 1), ("G", 0), ("G", 1), ("A", 0), ("A", 1), ("B", 0)]
FLAT_SPELLING = [("C", 0), ("D", -1), ("D", 0), ("E", -1), ("E", 0), ("F", 0), ("G", -1), ("G", 0), ("A", -1), ("A", 0), ("B", -1), ("B", 0)]

NO_CHORD_SCORE = 0.5
CHANGE_PENALTY = 0.4
IN_KEY_BONUS = 0.02
SHORTLIST_MARGIN = 0.3
BASS_WEIGHT = 2.0
LOW_NOTE_PITCH = 48
LOW_NOTE_WEIGHT = 1.5
BASS_MIN_SHARE = 0.1
BASS_PROGRAMS = range(32, 40)


@dataclass(frozen=True)
class Key:
    tonic: int
    mode: str  # "major" or "minor"
    confidence: float = 1.0

    @property
    def uses_flats(self) -> bool:
        return self.tonic in (FLAT_MAJOR if self.mode == "major" else FLAT_MINOR)

    @property
    def label(self) -> str:
        names = MAJOR_KEY_NAMES if self.mode == "major" else MINOR_KEY_NAMES
        return f"{names[self.tonic]} {self.mode}"

    @property
    def scale(self) -> set[int]:
        base = MAJOR_SCALE if self.mode == "major" else MINOR_SCALE
        return {(self.tonic + step) % 12 for step in base}

    @property
    def fifths(self) -> int:
        major = self.tonic if self.mode == "major" else (self.tonic + 3) % 12
        f = MAJOR_FIFTHS[major]
        return f - 12 if f == 6 and self.uses_flats else f


@dataclass
class BeatNote:
    instrument: str
    pitch: int
    start: float  # quarter-note beats
    end: float    # quarter-note beats
    is_bass: bool = False
    is_drum: bool = False


def parse_key_string(text: str) -> Key | None:
    """Parse e.g. 'Fm', 'F minor', 'Ab major', 'C#m', 'Bb' into a Key."""
    if not text or not text.strip():
        return None
    s = text.strip().replace("♭", "b").replace("♯", "#")
    m = re.match(r"^([A-Ga-g])([#b]?)\s*(maj(?:or)?|min(?:or)?|m)?$", s, flags=re.I)
    if not m:
        return None
    step = m.group(1).upper()
    acc = m.group(2)
    mode_raw = (m.group(3) or "").lower()
    tonic = (STEPS[step] + (1 if acc == "#" else -1 if acc == "b" else 0)) % 12
    mode = "minor" if mode_raw in {"m", "min", "minor"} else "major"
    return Key(tonic=tonic, mode=mode, confidence=1.0)


def read_midi_beat_notes(midi_path: Path) -> tuple[list[BeatNote], int]:
    """Read a MIDI file into quarter-note beat coordinates and detected beats-per-bar."""
    mid = mido.MidiFile(str(midi_path))
    tpb = max(1, mid.ticks_per_beat)
    beats_per_bar = 4
    notes: list[BeatNote] = []

    for tr in mid.tracks:
        tick = 0
        tname = ""
        programs: dict[int, int] = {}
        held: dict[tuple[int, int], list[int]] = {}
        for msg in tr:
            tick += msg.time
            if msg.type == "track_name":
                tname = msg.name
            elif msg.type == "time_signature":
                beats_per_bar = max(1, msg.numerator * 4 // max(1, msg.denominator))
            elif msg.type == "program_change":
                programs[msg.channel] = msg.program
            elif msg.type == "note_on" and msg.velocity > 0:
                held.setdefault((msg.channel, msg.note), []).append(tick)
            elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
                stack = held.get((msg.channel, msg.note))
                if not stack:
                    continue
                st = stack.pop(0)
                if tick <= st:
                    continue
                is_drum = msg.channel == 9 or "drum" in tname.lower()
                prog = programs.get(msg.channel, 0)
                is_bass = (not is_drum) and (prog in BASS_PROGRAMS or "bass" in tname.lower())
                notes.append(
                    BeatNote(
                        instrument=tname or ("drums" if is_drum else "other"),
                        pitch=msg.note,
                        start=st / tpb,
                        end=tick / tpb,
                        is_bass=is_bass,
                        is_drum=is_drum,
                    )
                )
    return notes, beats_per_bar


def _melodic(notes: Sequence[BeatNote]) -> list[BeatNote]:
    return [n for n in notes if not n.is_drum]


def _weight(note: BeatNote) -> float:
    w = BASS_WEIGHT if note.is_bass else 1.0
    return w * LOW_NOTE_WEIGHT if note.pitch < LOW_NOTE_PITCH else w


def key_profile_scores(notes: Sequence[BeatNote]) -> list[tuple[float, int, str]]:
    chroma = np.zeros(12)
    for n in _melodic(notes):
        chroma[n.pitch % 12] += max(0.0, n.end - n.start)
    if np.count_nonzero(chroma) < 3:
        return []
    scores = []
    for tonic in range(12):
        scores.append((float(np.corrcoef(chroma, np.roll(MAJOR_PROFILE, tonic))[0, 1]), tonic, "major"))
        scores.append((float(np.corrcoef(chroma, np.roll(MINOR_PROFILE, tonic))[0, 1]), tonic, "minor"))
    return sorted(scores, reverse=True)


def _templates(key: Key | None) -> tuple[np.ndarray, list[tuple[int, str, tuple[int, ...]]], np.ndarray]:
    vectors, adjustments, chords = [], [], []
    scale = key.scale if key else None
    for root in range(12):
        for suffix, intervals, handicap in QUALITIES:
            vec = np.zeros(12)
            tones = tuple((root + i) % 12 for i in intervals)
            vec[list(tones)] = 1.0
            vectors.append(vec / np.linalg.norm(vec))
            bonus = IN_KEY_BONUS if scale and set(tones) <= scale else 0.0
            adjustments.append(bonus - handicap)
            chords.append((root, suffix, tones))
    return np.array(vectors), chords, np.array(adjustments)


def _best_path(scores: np.ndarray) -> np.ndarray:
    windows, states = scores.shape
    total = scores[0].copy()
    back = np.zeros((windows, states), dtype=int)
    for t in range(1, windows):
        best = int(np.argmax(total))
        switch = total[best] - CHANGE_PENALTY
        stay = total >= switch
        back[t] = np.where(stay, np.arange(states), best)
        total = np.where(stay, total, switch) + scores[t]
    path = np.zeros(windows, dtype=int)
    path[-1] = int(np.argmax(total))
    for t in range(windows - 1, 0, -1):
        path[t - 1] = back[t, path[t]]
    return path


def _bass_pc(notes: Sequence[BeatNote], start: float, end: float) -> int | None:
    dur_by_pitch: dict[int, float] = {}
    for n in notes:
        ov = min(n.end, end) - max(n.start, start)
        if ov > 0:
            dur_by_pitch[n.pitch] = dur_by_pitch.get(n.pitch, 0.0) + ov
    span = max(1e-6, end - start)
    for pitch in sorted(dur_by_pitch):
        if dur_by_pitch[pitch] >= span * BASS_MIN_SHARE:
            return pitch % 12
    return None


def detect_chords_beats(
    notes: Sequence[BeatNote],
    beats_per_bar: int = 4,
    key: Key | None = None,
    step_beats: float = 1.0,
) -> list[dict[str, Any]]:
    """Detect chord spans in quarter-note beats using Viterbi decoding."""
    pitched = _melodic(notes)
    if not pitched:
        return []
    end = max(n.end for n in pitched)
    if end <= 0:
        return []
    edges = np.arange(0.0, end + step_beats, step_beats)
    if edges[-1] < end:
        edges = np.append(edges, end)
    edges = np.unique(edges)
    if len(edges) < 2:
        return []

    chroma = np.zeros((len(edges) - 1, 12))
    for n in pitched:
        first = max(0, int(np.searchsorted(edges, n.start, side="right")) - 1)
        last = min(len(edges) - 2, int(np.searchsorted(edges, n.end, side="left")) - 1)
        w = _weight(n)
        for idx in range(first, last + 1):
            ov = min(n.end, edges[idx + 1]) - max(n.start, edges[idx])
            if ov > 0:
                chroma[idx, n.pitch % 12] += ov * w

    compressed = np.sqrt(chroma)
    energy = np.linalg.norm(compressed, axis=1, keepdims=True)
    unit = np.divide(compressed, energy, out=np.zeros_like(compressed), where=energy > 0)

    vectors, chords, adjustments = _templates(key)
    scores = np.hstack([unit @ vectors.T + adjustments, np.full((len(unit), 1), NO_CHORD_SCORE)])
    silent = energy[:, 0] <= 0
    scores[silent, :-1] = 0.0
    scores[silent, -1] = 1.0

    names = FLATS if key is None or key.uses_flats else SHARPS
    path = _best_path(scores)
    spans: list[dict[str, Any]] = []
    i = 0
    while i < len(path):
        j = i
        while j + 1 < len(path) and path[j + 1] == path[i]:
            j += 1
        st = int(path[i])
        if st < len(chords):
            root, suffix, tones = chords[st]
            s_beat, e_beat = float(edges[i]), float(edges[j + 1])
            bass = _bass_pc(pitched, s_beat, e_beat)
            slash = bass is not None and bass != root and bass in tones
            label = names[root] + suffix + (f"/{names[bass]}" if slash else "")
            spans.append(
                {
                    "start": round(s_beat, 3),
                    "end": round(e_beat, 3),
                    "root": names[root],
                    "pc": root,
                    "quality": suffix,
                    "bass": names[bass] if slash else None,
                    "label": label,
                }
            )
        i = j + 1
    return spans


def _harmonic_support(chords: Sequence[dict[str, Any]], key: Key) -> float:
    total = sum(c["end"] - c["start"] for c in chords)
    if total <= 0:
        return 0.0
    scale = key.scale
    tonic_share = dom_share = in_key_share = 0.0
    for c in chords:
        share = (c["end"] - c["start"]) / total
        root, suffix = c["pc"], c["quality"]
        intervals = next(iv for s, iv, _ in QUALITIES if s == suffix)
        if {(root + iv) % 12 for iv in intervals} <= scale:
            in_key_share += share
        if root == key.tonic and suffix in (("", "maj7") if key.mode == "major" else ("m", "m7")):
            tonic_share += share
        elif root == (key.tonic + 7) % 12 and suffix in ("", "7", "sus4"):
            dom_share += share
    return 1.0 * tonic_share + 0.5 * dom_share + 0.5 * in_key_share


def detect_key(notes: Sequence[BeatNote], beats_per_bar: int = 4) -> Key | None:
    scores = key_profile_scores(notes)
    if not scores:
        return None
    best = scores[0][0]
    shortlist = [Key(t, m, round(sc, 3)) for sc, t, m in scores if sc >= best - SHORTLIST_MARGIN]
    if len(shortlist) == 1:
        return shortlist[0]
    chords = detect_chords_beats(notes, beats_per_bar=beats_per_bar, key=None)
    if not chords:
        return shortlist[0]
    return max(shortlist, key=lambda k: k.confidence + _harmonic_support(chords, k))


def _is_drum_part(part: ET.Element) -> bool:
    return part.find(".//unpitched") is not None


def _spelled(pitch_class: int, key: Key) -> tuple[str, int]:
    return (FLAT_SPELLING if key.uses_flats else SHARP_SPELLING)[pitch_class % 12]


def rewrite_part_key(part: ET.Element, key: Key) -> None:
    """Write <key> into part (respecting <transpose><chromatic>) and respell all pitches cleanly."""
    if _is_drum_part(part):
        return
    transpose_el = part.find("measure/attributes/transpose/chromatic")
    chromatic = int(float(transpose_el.text)) if (transpose_el is not None and transpose_el.text) else 0
    local = Key(tonic=(key.tonic - chromatic) % 12, mode=key.mode, confidence=key.confidence)

    # Ensure measure 1 has a <key> element inside <attributes>
    first_m = part.find("measure")
    if first_m is not None:
        attrs = first_m.find("attributes")
        if attrs is None:
            attrs = ET.Element("attributes")
            first_m.insert(0, attrs)
        if attrs.find("key") is None:
            key_el = ET.Element("key")
            ET.SubElement(key_el, "fifths").text = str(local.fifths)
            ET.SubElement(key_el, "mode").text = local.mode
            # Place after divisions if present
            children = list(attrs)
            pos = next((i + 1 for i, c in enumerate(children) if c.tag == "divisions"), 0)
            attrs.insert(pos, key_el)

    for sig in part.iter("key"):
        fifths = sig.find("fifths")
        if fifths is None:
            fifths = ET.SubElement(sig, "fifths")
        fifths.text = str(local.fifths)
        mode = sig.find("mode")
        if mode is None:
            mode = ET.SubElement(sig, "mode")
        mode.text = local.mode

    for note in part.iter("note"):
        pitch = note.find("pitch")
        if pitch is None:
            continue
        step_el = pitch.find("step")
        oct_el = pitch.find("octave")
        if step_el is None or oct_el is None or not step_el.text or not oct_el.text:
            continue
        alter_el = pitch.find("alter")
        alter = int(round(float(alter_el.text))) if (alter_el is not None and alter_el.text) else 0
        midi_num = (int(oct_el.text) + 1) * 12 + STEPS[step_el.text] + alter
        new_step, new_alter = _spelled(midi_num, local)
        step_el.text = new_step
        if alter_el is not None:
            pitch.remove(alter_el)
        if new_alter:
            tag = ET.Element("alter")
            tag.text = str(new_alter)
            pitch.insert(1, tag)
        oct_el.text = str((midi_num - STEPS[new_step] - new_alter) // 12 - 1)
        acc = note.find("accidental")
        if acc is not None:
            note.remove(acc)


def _measure_map(measures: list[ET.Element]) -> tuple[list[float], list[int], float]:
    divisions = 1
    length = 4.0
    starts: list[float] = []
    per_beat: list[int] = []
    beat = 0.0
    for m in measures:
        d = m.find("attributes/divisions")
        if d is not None and d.text:
            divisions = max(1, int(float(d.text)))
        t = m.find("attributes/time")
        if t is not None:
            b = t.findtext("beats")
            bt = t.findtext("beat-type")
            if b and bt:
                length = int(b) * 4.0 / max(1, int(bt))
        starts.append(beat)
        per_beat.append(divisions)
        beat += length
    return starts, per_beat, beat


def _make_harmony_el(chord: dict[str, Any], offset_div: int) -> ET.Element:
    h = ET.Element("harmony")
    root_name = chord["root"]
    root_alter = {"#": 1, "b": -1}.get(root_name[1:2], 0)
    r_el = ET.SubElement(h, "root")
    ET.SubElement(r_el, "root-step").text = root_name[0]
    if root_alter:
        ET.SubElement(r_el, "root-alter").text = str(root_alter)
    kind_val, kind_txt = KINDS_XML[chord["quality"]]
    k_el = ET.SubElement(h, "kind")
    k_el.text = kind_val
    k_el.set("text", kind_txt)
    if chord.get("bass"):
        bn = chord["bass"]
        ba = {"#": 1, "b": -1}.get(bn[1:2], 0)
        b_el = ET.SubElement(h, "bass")
        ET.SubElement(b_el, "bass-step").text = bn[0]
        if ba:
            ET.SubElement(b_el, "bass-alter").text = str(ba)
    if offset_div > 0:
        ET.SubElement(h, "offset").text = str(offset_div)
    return h


def insert_chords_into_xml(root: ET.Element, chords: Sequence[dict[str, Any]]) -> int:
    """Insert <harmony> tags into the first pitched part of a MusicXML tree."""
    parts = [p for p in root.findall("part") if not _is_drum_part(p)]
    if not parts:
        return 0
    measures = parts[0].findall("measure")
    # Remove any existing <harmony> tags first to stay idempotent
    for m in measures:
        for old in list(m.findall("harmony")):
            m.remove(old)

    starts, per_beat, end = _measure_map(measures)
    written = 0
    for chord in chords:
        bar = bisect_right(starts, chord["start"]) - 1
        if bar < 0 or chord["start"] >= end:
            continue
        offset = max(0, int(round((chord["start"] - starts[bar]) * per_beat[bar])))
        m = measures[bar]
        setup = {"print", "attributes", "direction"}
        anchor = next((i for i, ch in enumerate(m) if ch.tag not in setup), len(m))
        while anchor < len(m) and m[anchor].tag == "harmony":
            anchor += 1
        m.insert(anchor, _make_harmony_el(chord, offset))
        written += 1
    return written


def apply_key_and_chords(
    root: ET.Element,
    midi_path: Path,
    *,
    auto_key: bool = True,
    key_override: str = "",
    add_chords: bool = False,
) -> dict[str, Any]:
    """Detect/apply key signature and optional chord symbols onto an in-memory MusicXML root."""
    notes, bpb = read_midi_beat_notes(midi_path)
    chosen = parse_key_string(key_override) if key_override else None
    detected = detect_key(notes, beats_per_bar=bpb) if (auto_key or chosen is None) else None
    active_key = chosen or (detected if auto_key else None)

    if active_key is not None:
        for part in root.findall("part"):
            rewrite_part_key(part, active_key)

    chords_written = 0
    chord_list: list[dict[str, Any]] = []
    if add_chords:
        chord_list = detect_chords_beats(notes, beats_per_bar=bpb, key=active_key)
        chords_written = insert_chords_into_xml(root, chord_list)

    return {
        "detected_key": detected.label if detected else None,
        "applied_key": active_key.label if active_key else None,
        "fifths": active_key.fifths if active_key else None,
        "chords_written": chords_written,
        "sample_chords": [c["label"] for c in chord_list[:12]],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze key & chords from MIDI and optionally annotate MusicXML.")
    parser.add_argument("--midi", required=True, help="Input MIDI file")
    parser.add_argument("--in-xml", default=None, help="Optional MusicXML to update")
    parser.add_argument("--out-xml", default=None, help="Output MusicXML path")
    parser.add_argument("--key", default="", help="Optional key override, e.g. 'F minor' or 'Bb'")
    parser.add_argument("--no-auto-key", action="store_true")
    parser.add_argument("--add-chords", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    mid_p = Path(args.midi)
    if args.in_xml:
        tree = ET.parse(args.in_xml)
        root = tree.getroot()
        res = apply_key_and_chords(
            root,
            mid_p,
            auto_key=not args.no_auto_key,
            key_override=args.key,
            add_chords=args.add_chords,
        )
        out_p = Path(args.out_xml or args.in_xml)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        ET.indent(tree, space="  ")
        tree.write(str(out_p), encoding="utf-8", xml_declaration=True)
    else:
        notes, bpb = read_midi_beat_notes(mid_p)
        k = parse_key_string(args.key) or detect_key(notes, beats_per_bar=bpb)
        chords = detect_chords_beats(notes, beats_per_bar=bpb, key=k) if args.add_chords else []
        res = {
            "detected_key": k.label if k else None,
            "fifths": k.fifths if k else None,
            "chords_count": len(chords),
            "sample_chords": [c["label"] for c in chords[:16]],
        }

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"[harmony_key] key={res.get('applied_key') or res.get('detected_key')} chords={res.get('chords_written', res.get('chords_count', 0))}")


if __name__ == "__main__":
    main()
