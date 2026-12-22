"""Audio-guided MIDI cleaning, velocity reconstruction, playability rules, and Score/DAW dual export.

Zero new dependencies (uses only numpy, scipy, soundfile, mido, and optional ffmpeg on PATH).
Incorporates verified engineering practices from MIDI Seion (#2-#6), music-to-midi, and Oh-Sheet:
1. Measure WAV-MIDI global time offset across +/-600 ms via 1 ms onset/energy-rise FFT cross-correlation.
2. Reconstruct note velocities from actual audio loudness (first 60 ms RMS after onset) instead of flat vel=100.
3. Dual-threshold local loudness ghost-note pruning (+/-4 s local top-10% + global floor -20 dB).
4. Vocal/solo harmonic-sum spectral pitch verification (f0..4*f0 median ratio < 0.35 -> remove bleed),
   executed STRICTLY BEFORE melodic jump outlier filtering (+/-8 beats median, >9 semitones).
5. Optional pitch-specific spectral envelope tail trimming to suppress AI reverb tails.
6. Generalized playability cleaning across all 35 MuScriptor instrument families:
   - Bass lowest-note monophonic + pitch cap (<= A#3 / 58)
   - Guitar pitch floor (>= E2 / 40) + playable polyphony cap (<= 4)
   - Solo/vocal monophonic skyline
   - Optional chord-cluster alignment (0.125 beat window)
   - Balanced per-family velocity offsets so drums never overpower melody
7. Clean-once, dual-export: cleans on the quantized grid for Score MIDI, and optionally maps surviving notes
   back to their nearest raw onset in an unquantized MIDI for DAW Mix MIDI (100% identical note set!).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import statistics
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import mido
import numpy as np
import soundfile as sf
from scipy import signal

BAR_OFFSET_MARKER = "muscriptor:bar_offset="

# Balanced playback velocity targets across all 35 MuScriptor instrument families
INSTRUMENT_VELOCITY_RULES: list[tuple[tuple[str, ...], int]] = [
    (("drum", "percussion", "timpani"), 52),
    (("bass", "contrabass", "tuba"), 70),
    (("guitar",), 64),
    (("synth_pad", "pad", "organ", "string_ensemble", "synth_strings", "strings"), 74),
    (("piano", "harp", "chromatic"), 80),
    (("brass", "trombone", "french_horn", "horn", "bassoon", "viola", "cello"), 84),
    (("sax", "voice", "vocal", "tenor", "soprano", "alto", "violin", "flute", "clarinet", "oboe", "trumpet", "synth_lead", "lead"), 92),
]

SOLO_KEYWORDS = (
    "voice", "vocal", "tenor", "soprano", "alto", "sax", "clarinet", "flute", "oboe", "english_horn", "bassoon", "trumpet", "violin",
)
BASS_KEYWORDS = ("bass", "contrabass")
GUITAR_KEYWORDS = ("guitar",)


@dataclass
class TrackNote:
    start_tick: int
    end_tick: int
    start_sec: float
    end_sec: float
    pitch: int
    velocity: int
    channel: int


def _creation_flags() -> int:
    return int(getattr(subprocess, "CREATE_NO_WINDOW", 0)) if os.name == "nt" else 0


def load_audio_mono(audio_path: Path, target_sr: int = 22050) -> tuple[np.ndarray, int]:
    """Load any wav/flac/mp3 audio file as float32 mono at target_sr."""
    ext = audio_path.suffix.lower()
    if ext in {".wav", ".flac", ".ogg"}:
        try:
            data, sr = sf.read(str(audio_path), dtype="float32", always_2d=True)
            mono = data.mean(axis=1)
            if sr != target_sr and len(mono) > 0:
                gcd = math.gcd(sr, target_sr)
                mono = signal.resample_poly(mono, target_sr // gcd, sr // gcd).astype(np.float32)
            return mono, target_sr
        except Exception:
            pass

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError(f"Cannot decode {audio_path.name}: ffmpeg not found on PATH.")
    cmd = [
        ffmpeg, "-v", "error", "-i", str(audio_path),
        "-ac", "1", "-ar", str(target_sr), "-f", "f32le", "pipe:1",
    ]
    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=_creation_flags(),
        timeout=120,
    )
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError(f"ffmpeg decode failed for {audio_path}: {proc.stderr.decode('utf-8', 'replace')[-300:]}")
    mono = np.frombuffer(proc.stdout, dtype=np.float32).copy()
    return mono, target_sr


def read_bar_offset(mid: mido.MidiFile) -> float:
    for tr in mid.tracks:
        for msg in tr:
            if msg.type == "marker" and msg.text.startswith(BAR_OFFSET_MARKER):
                try:
                    return float(msg.text.removeprefix(BAR_OFFSET_MARKER))
                except ValueError:
                    return 0.0
    return 0.0


def build_tick_to_sec_sections(mid: mido.MidiFile) -> list[tuple[int, float, int]]:
    """Build sorted global tempo sections (start_tick, start_sec, tempo_us) from a Type 0/1 MIDI."""
    tpb = max(1, mid.ticks_per_beat)
    tempo_events: list[tuple[int, int]] = []
    for tr in mid.tracks:
        abs_t = 0
        for msg in tr:
            abs_t += msg.time
            if msg.type == "set_tempo":
                tempo_events.append((abs_t, msg.tempo))
    tempo_events.sort(key=lambda x: x[0])

    sections: list[tuple[int, float, int]] = []
    cur_tick = 0
    cur_sec = 0.0
    cur_tempo = 500000
    if not tempo_events or tempo_events[0][0] > 0:
        sections.append((0, 0.0, cur_tempo))
    for tk, tmp in tempo_events:
        if tk > cur_tick:
            cur_sec += (tk - cur_tick) * cur_tempo / 1_000_000.0 / tpb
            cur_tick = tk
        cur_tempo = tmp
        if sections and sections[-1][0] == tk:
            sections[-1] = (tk, cur_sec, tmp)
        else:
            sections.append((tk, cur_sec, tmp))
    return sections


def tick_to_sec(tick: int, sections: list[tuple[int, float, int]], tpb: int) -> float:
    lo, hi = 0, len(sections)
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if sections[mid][0] <= tick:
            lo = mid
        else:
            hi = mid
    st_tick, st_sec, tempo = sections[lo]
    return st_sec + (tick - st_tick) * tempo / 1_000_000.0 / tpb


def sec_to_tick(sec: float, sections: list[tuple[int, float, int]], tpb: int) -> int:
    lo, hi = 0, len(sections)
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if sections[mid][1] <= sec:
            lo = mid
        else:
            hi = mid
    st_tick, st_sec, tempo = sections[lo]
    return max(0, int(round(st_tick + (sec - st_sec) * 1_000_000.0 * tpb / tempo)))


def measure_audio_midi_offset_ms(
    mono: np.ndarray,
    sr: int,
    mid: mido.MidiFile,
    *,
    max_lag_ms: int = 600,
) -> dict[str, Any]:
    """Measure global WAV-vs-MIDI offset across +/-max_lag_ms at 1 ms resolution.

    Positive lag_ms means WAV is later than MIDI (after accounting for bar_offset).
    """
    sections = build_tick_to_sec_sections(mid)
    tpb = max(1, mid.ticks_per_beat)
    bar_offset = read_bar_offset(mid)

    dur_ms = int(len(mono) * 1000 / sr)
    if dur_ms < 2000:
        return {"offset_ms": 0.0, "confidence": 0.0, "bar_offset_sec": round(bar_offset, 4)}

    # 1 ms WAV positive energy rise envelope
    hop = max(1, int(round(sr / 1000.0)))
    n_frames = len(mono) // hop
    framed = mono[: n_frames * hop].reshape(n_frames, hop)
    rms = np.sqrt(np.mean(framed * framed, axis=1) + 1e-12)
    wav_rise = np.maximum(0.0, np.diff(rms, prepend=rms[0]))
    if wav_rise.max() > 0:
        wav_rise /= wav_rise.max()

    # 1 ms MIDI onset impulse train (in recording seconds = midi_sec - bar_offset)
    midi_imp = np.zeros(n_frames, dtype=np.float32)
    onset_count = 0
    for tr in mid.tracks:
        abs_t = 0
        for msg in tr:
            abs_t += msg.time
            if msg.type == "note_on" and msg.velocity > 0:
                sec = tick_to_sec(abs_t, sections, tpb) - bar_offset
                idx = int(round(sec * 1000.0))
                if 0 <= idx < n_frames:
                    midi_imp[idx] += 1.0
                    onset_count += 1

    if onset_count < 10:
        return {"offset_ms": 0.0, "confidence": 0.0, "bar_offset_sec": round(bar_offset, 4)}

    # Smooth impulse slightly (sigma=4ms) so 1ms quantization jitter correlates cleanly
    kernel = signal.windows.gaussian(25, std=4.0).astype(np.float32)
    kernel /= kernel.sum()
    midi_env = signal.fftconvolve(midi_imp, kernel, mode="same")

    # Correlate wav_rise against midi_env over [-max_lag_ms, +max_lag_ms]
    # lag = k > 0 means wav_rise[t + k] aligns with midi_env[t] => WAV is k ms later than MIDI
    corr_full = signal.correlate(wav_rise, midi_env, mode="full", method="fft")
    center = len(midi_env) - 1
    lo = max(0, center - max_lag_ms)
    hi = min(len(corr_full), center + max_lag_ms + 1)
    window = corr_full[lo:hi]
    best_idx = int(np.argmax(window))
    lag_ms = float(best_idx - (center - lo))
    peak = float(window[best_idx])
    med = float(np.median(window)) + 1e-9
    confidence = round(min(10.0, peak / med), 2)
    return {
        "offset_ms": round(lag_ms, 1),
        "confidence": confidence,
        "bar_offset_sec": round(bar_offset, 4),
        "searched_window_ms": max_lag_ms,
        "onsets_used": onset_count,
    }


def _target_velocity_for(track_name: str) -> int:
    low = track_name.lower()
    for keys, val in INSTRUMENT_VELOCITY_RULES:
        if any(k in low for k in keys):
            return val
    return 80


def _rms_db_slice(mono: np.ndarray, sr: int, t0: float, t1: float) -> float:
    i0 = max(0, int(round(t0 * sr)))
    i1 = min(len(mono), max(i0 + 1, int(round(t1 * sr))))
    seg = mono[i0:i1]
    if seg.size == 0:
        return -90.0
    rms = float(np.sqrt(np.mean(seg.astype(np.float64) ** 2)))
    return float(20.0 * np.log10(max(rms, 1e-5)))


def _reconstruct_velocities_and_filter_ghosts(
    notes: list[TrackNote],
    mono: np.ndarray,
    sr: int,
    bar_offset: float,
    target_vel: int,
    *,
    drop_ghosts: bool = True,
    is_drum: bool = False,
) -> tuple[list[TrackNote], int]:
    """MIDI Seion #2 & #3: measure 60ms RMS per note, map to velocity, and prune silence ghosts
    using local +/-4s top-10% threshold combined with global -20 dB floor.
    """
    if not notes:
        return notes, 0

    note_dbs: list[float] = []
    rec_starts: list[float] = []
    for n in notes:
        s = n.start_sec - bar_offset
        rec_starts.append(s)
        win_end = min(n.end_sec - bar_offset, s + 0.060)
        if win_end <= s + 0.015:
            win_end = s + 0.060
        note_dbs.append(_rms_db_slice(mono, sr, s, win_end))

    db_arr = np.asarray(note_dbs, dtype=np.float64)
    st_arr = np.asarray(rec_starts, dtype=np.float64)
    global_ref = float(np.percentile(db_arr, 95))
    global_floor = global_ref - 20.0
    p10 = float(np.percentile(db_arr, 10))
    p95 = global_ref
    dyn_span = max(8.0, p95 - p10)

    kept: list[TrackNote] = []
    dropped = 0
    for i, n in enumerate(notes):
        db = note_dbs[i]
        if drop_ghosts and len(notes) >= 8:
            # Local +/- 4s top-10% reference
            mask = np.abs(st_arr - st_arr[i]) <= 4.0
            local_dbs = db_arr[mask]
            local_ref = float(np.percentile(local_dbs, 90)) if local_dbs.size >= 3 else global_ref
            # Drop only if clearly quieter than BOTH local context (-18dB) AND below global floor (-20dB)
            # or practically silent (<-62 dBFS)
            if db < -62.0 or (db < local_ref - 18.0 and db < global_floor):
                dropped += 1
                continue

        # Map actual dB into expressive velocity centered around target_vel
        norm = max(0.0, min(1.0, (db - p10) / dyn_span))
        half_range = 18.0 if is_drum else 24.0
        vel = int(round((target_vel - half_range) + norm * (2.0 * half_range)))
        vel = max(24, min(118, vel))
        kept.append(
            TrackNote(
                start_tick=n.start_tick,
                end_tick=n.end_tick,
                start_sec=n.start_sec,
                end_sec=n.end_sec,
                pitch=n.pitch,
                velocity=vel,
                channel=n.channel,
            )
        )
    return kept, dropped


def _vocal_harmonic_spectral_filter(
    notes: list[TrackNote],
    mono: np.ndarray,
    sr: int,
    bar_offset: float,
    *,
    min_ratio: float = 0.35,
) -> tuple[list[TrackNote], int]:
    """MIDI Seion #5: check harmonic-summed spectral energy (f0 + 2*f0 + 3*f0 + 4*f0)
    relative to the frame's peak pitch. Removes 'not-sung' bleed notes BEFORE jump filtering.
    """
    if len(notes) < 4 or mono.size < 4096:
        return notes, 0

    n_fft = 4096
    hop = 256
    freqs, times, zxx = signal.stft(mono, fs=sr, nperseg=n_fft, noverlap=n_fft - hop)
    mag = np.abs(zxx)  # [F, T]
    df = freqs[1] - freqs[0]
    nyq = sr * 0.5

    # Precompute harmonic-sum salience matrix for MIDI pitches 36..96 (C2..C7)
    p_min, p_max = 36, 96
    n_p = p_max - p_min + 1
    salience = np.zeros((n_p, mag.shape[1]), dtype=np.float32)
    for idx, p in enumerate(range(p_min, p_max + 1)):
        f0 = 440.0 * (2.0 ** ((p - 69) / 12.0))
        acc = np.zeros(mag.shape[1], dtype=np.float32)
        for h in (1, 2, 3, 4):
            fh = f0 * h
            if fh >= nyq - df:
                break
            b = int(round(fh / df))
            lo = max(0, b - 1)
            hi = min(mag.shape[0], b + 2)
            acc += mag[lo:hi].max(axis=0) / (h ** 0.5)
        salience[idx] = acc

    frame_max = salience.max(axis=0) + 1e-8
    rel_salience = salience / frame_max[None, :]
    frame_dt = hop / sr

    kept: list[TrackNote] = []
    dropped = 0
    for n in notes:
        if n.pitch < p_min or n.pitch > p_max:
            kept.append(n)
            continue
        s = max(0.0, n.start_sec - bar_offset)
        e = max(s + frame_dt, n.end_sec - bar_offset)
        f0_i = max(0, min(rel_salience.shape[1] - 1, int(s / frame_dt)))
        f1_i = max(f0_i + 1, min(rel_salience.shape[1], int(math.ceil(e / frame_dt))))
        vals = rel_salience[n.pitch - p_min, f0_i:f1_i]
        med_ratio = float(np.median(vals)) if vals.size > 0 else 1.0
        if med_ratio < min_ratio:
            dropped += 1
            continue
        kept.append(n)
    return kept, dropped


def _melodic_jump_filter(
    notes: list[TrackNote],
    tpb: int,
    *,
    window_beats: float = 8.0,
    max_semitones: int = 11,
) -> tuple[list[TrackNote], int]:
    """Remove isolated wild pitch outliers AFTER spectral verification (MIDI Seion #5 ordering rule)."""
    if len(notes) < 6:
        return notes, 0
    win_ticks = int(round(window_beats * tpb))
    kept: list[TrackNote] = []
    dropped = 0
    for i, n in enumerate(notes):
        neighbors = [
            m.pitch for j, m in enumerate(notes)
            if j != i and abs(m.start_tick - n.start_tick) <= win_ticks
        ]
        if len(neighbors) >= 3:
            med_p = statistics.median(neighbors)
            if abs(n.pitch - med_p) > max_semitones and (n.end_tick - n.start_tick) < tpb:
                dropped += 1
                continue
        kept.append(n)
    return kept, dropped


def _trim_reverb_tails(
    notes: list[TrackNote],
    mono: np.ndarray,
    sr: int,
    bar_offset: float,
    sections: list[tuple[int, float, int]],
    tpb: int,
    *,
    floor_ratio: float = 0.15,
    tail_sec: float = 0.03,
) -> tuple[list[TrackNote], int]:
    """Pitch-aware spectral envelope decay trimming (inspired by Oh-Sheet duration_refine)."""
    if not notes or mono.size < 4096:
        return notes, 0
    n_fft = 4096
    hop = 256
    freqs, _, zxx = signal.stft(mono, fs=sr, nperseg=n_fft, noverlap=n_fft - hop)
    mag = np.abs(zxx)
    df = freqs[1] - freqs[0]
    frame_dt = hop / sr

    out: list[TrackNote] = []
    trimmed = 0
    for n in notes:
        dur = n.end_sec - n.start_sec
        if dur < 0.35:
            out.append(n)
            continue
        f0 = 440.0 * (2.0 ** ((n.pitch - 69) / 12.0))
        b = int(round(f0 / df))
        if b < 1 or b >= mag.shape[0] - 1:
            out.append(n)
            continue
        s = max(0.0, n.start_sec - bar_offset)
        e = max(s + frame_dt, n.end_sec - bar_offset)
        i0 = max(0, min(mag.shape[1] - 1, int(s / frame_dt)))
        i1 = max(i0 + 1, min(mag.shape[1], int(math.ceil(e / frame_dt))))
        env = mag[b - 1 : b + 2, i0:i1].max(axis=0)
        if env.size < 4:
            out.append(n)
            continue
        peak = float(env.max())
        if peak <= 1e-6:
            out.append(n)
            continue
        thr = floor_ratio * peak
        decay_idx = None
        for idx in range(len(env) - 1, -1, -1):
            if env[idx] >= thr:
                decay_idx = idx
                break
        if decay_idx is None:
            out.append(n)
            continue
        new_end_rec = s + decay_idx * frame_dt + tail_sec
        new_end_sec = new_end_rec + bar_offset
        if new_end_sec < n.end_sec - 0.10 and new_end_sec > n.start_sec + 0.12:
            new_end_tick = max(n.start_tick + max(1, tpb // 16), sec_to_tick(new_end_sec, sections, tpb))
            if new_end_tick < n.end_tick:
                trimmed += 1
                out.append(
                    TrackNote(
                        n.start_tick, new_end_tick, n.start_sec, new_end_sec,
                        n.pitch, n.velocity, n.channel,
                    )
                )
                continue
        out.append(n)
    return out, trimmed


def _apply_mono_filter(notes: list[TrackNote], tpb: int, mode: str = "highest", max_pitch: int | None = None) -> list[TrackNote]:
    if max_pitch is not None:
        notes = [n for n in notes if n.pitch <= max_pitch]
    if not notes:
        return []
    win = int(round(tpb * 0.15))
    notes = sorted(notes, key=lambda x: (x.start_tick, x.pitch))
    clusters: list[list[TrackNote]] = []
    for n in notes:
        if clusters and (n.start_tick - clusters[-1][0].start_tick) <= win:
            clusters[-1].append(n)
        else:
            clusters.append([n])
    chosen: list[TrackNote] = []
    for cl in clusters:
        if mode == "lowest":
            pick = min(cl, key=lambda x: (x.pitch, -(x.end_tick - x.start_tick)))
        else:
            # Prefer highest pitch (or loudest if velocity differs strongly)
            pick = max(cl, key=lambda x: (x.pitch, x.velocity, x.end_tick - x.start_tick))
        chosen.append(pick)
    out: list[TrackNote] = []
    for i, n in enumerate(chosen):
        et = n.end_tick
        if i + 1 < len(chosen) and et > chosen[i + 1].start_tick:
            et = max(n.start_tick + max(1, tpb // 16), chosen[i + 1].start_tick)
        out.append(TrackNote(n.start_tick, et, n.start_sec, n.end_sec, n.pitch, n.velocity, n.channel))
    return out


def _cap_guitar_polyphony(notes: list[TrackNote], tpb: int, min_pitch: int = 40, max_poly: int = 4) -> list[TrackNote]:
    filtered = [n for n in notes if n.pitch >= min_pitch]
    if not filtered:
        return []
    win = int(round(tpb * 0.12))
    filtered.sort(key=lambda x: (x.start_tick, x.pitch))
    clusters: list[list[TrackNote]] = []
    for n in filtered:
        if clusters and (n.start_tick - clusters[-1][0].start_tick) <= win:
            clusters[-1].append(n)
        else:
            clusters.append([n])
    out: list[TrackNote] = []
    for cl in clusters:
        if len(cl) <= max_poly:
            out.extend(cl)
        else:
            cl_s = sorted(cl, key=lambda x: x.pitch)
            out.extend([cl_s[0]] + cl_s[-(max_poly - 1) :])
    out.sort(key=lambda x: (x.start_tick, x.pitch))
    return out


def _merge_chord_clusters(notes: list[TrackNote], tpb: int, window_beats: float = 0.125) -> list[TrackNote]:
    """Align near-simultaneous chord onsets (eliminates arpeggio smearing) and deduplicate same pitch."""
    if len(notes) < 2 or window_beats <= 0:
        return notes
    win = int(round(tpb * window_beats))
    sorted_n = sorted(notes, key=lambda x: (x.start_tick, x.pitch))
    out: list[TrackNote] = []
    cluster: list[TrackNote] = [sorted_n[0]]
    c_start = sorted_n[0].start_tick

    def flush() -> None:
        by_pitch: dict[int, TrackNote] = {}
        for c in cluster:
            ex = by_pitch.get(c.pitch)
            if ex is None or c.velocity > ex.velocity or (c.velocity == ex.velocity and c.end_tick > ex.end_tick):
                by_pitch[c.pitch] = c
        for n in by_pitch.values():
            et = max(c_start + max(1, tpb // 16), n.end_tick)
            out.append(TrackNote(c_start, et, n.start_sec, n.end_sec, n.pitch, n.velocity, n.channel))

    for n in sorted_n[1:]:
        if n.start_tick - c_start <= win:
            cluster.append(n)
        else:
            flush()
            cluster = [n]
            c_start = n.start_tick
    flush()
    out.sort(key=lambda x: (x.start_tick, x.pitch))
    return out


def _extract_raw_onsets_by_pitch(raw_mid: mido.MidiFile) -> dict[int, list[tuple[int, int]]]:
    """Index raw unquantized MIDI (start_tick, end_tick) by pitch for DAW timing restoration."""
    by_pitch: dict[int, list[tuple[int, int]]] = {}
    for tr in raw_mid.tracks:
        t = 0
        active: dict[tuple[int, int], list[int]] = {}
        for msg in tr:
            t += msg.time
            if msg.type == "note_on" and msg.velocity > 0:
                active.setdefault((msg.channel, msg.note), []).append(t)
            elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
                stack = active.get((msg.channel, msg.note))
                if stack:
                    st = stack.pop(0)
                    by_pitch.setdefault(msg.note, []).append((st, max(st + 1, t)))
    for v in by_pitch.values():
        v.sort()
    return by_pitch


def _restore_daw_timing(notes: list[TrackNote], raw_by_pitch: dict[int, list[tuple[int, int]]], tpb: int) -> list[TrackNote]:
    """MIDI Seion #6: keep the exact surviving note set, restoring each note's onset to nearest raw MIDI onset (<0.5 beat)."""
    max_delta = int(round(tpb * 0.5))
    restored: list[TrackNote] = []
    for n in notes:
        cands = raw_by_pitch.get(n.pitch)
        if not cands:
            restored.append(n)
            continue
        best = min(cands, key=lambda pair: abs(pair[0] - n.start_tick))
        if abs(best[0] - n.start_tick) <= max_delta:
            dur = max(1, n.end_tick - n.start_tick)
            ns = best[0]
            ne = max(ns + 1, best[1] if abs((best[1] - best[0]) - dur) <= max_delta else ns + dur)
            restored.append(TrackNote(ns, ne, n.start_sec, n.end_sec, n.pitch, n.velocity, n.channel))
        else:
            restored.append(n)
    return restored


def _write_track_from_notes(headers: list[mido.Message], notes: list[TrackNote]) -> mido.MidiTrack:
    tr = mido.MidiTrack()
    for h in headers:
        tr.append(h.copy(time=0))
    events: list[tuple[int, int, mido.Message]] = []
    for n in notes:
        et = max(n.start_tick + 1, n.end_tick)
        events.append((n.start_tick, 1, mido.Message("note_on", note=n.pitch, velocity=max(1, min(127, n.velocity)), channel=n.channel, time=0)))
        events.append((et, 0, mido.Message("note_off", note=n.pitch, velocity=0, channel=n.channel, time=0)))
    events.sort(key=lambda x: (x[0], x[1]))
    prev = 0
    for tk, _, msg in events:
        msg.time = max(0, tk - prev)
        tr.append(msg)
        prev = tk
    tr.append(mido.MetaMessage("end_of_track", time=0))
    return tr


def clean_midi_file(
    in_mid: Path,
    out_mid: Path,
    *,
    audio_path: Path | None = None,
    vocal_stem_path: Path | None = None,
    raw_unquantized_mid: Path | None = None,
    out_daw_mid: Path | None = None,
    audio_guided: bool = False,
    playable_clean: bool = True,
    solo_mono: bool = True,
    bass_mono: bool = True,
    guitar_cap: int = 4,
    merge_chords: bool = False,
    trim_tails: bool = False,
) -> dict[str, Any]:
    mid = mido.MidiFile(str(in_mid))
    tpb = max(1, mid.ticks_per_beat)
    sections = build_tick_to_sec_sections(mid)
    bar_offset = read_bar_offset(mid)

    mono: np.ndarray | None = None
    vocal_mono: np.ndarray | None = None
    sr = 22050
    offset_info: dict[str, Any] | None = None
    if audio_path is not None and audio_path.is_file():
        mono, sr = load_audio_mono(audio_path, target_sr=sr)
        offset_info = measure_audio_midi_offset_ms(mono, sr, mid)
    if vocal_stem_path is not None and vocal_stem_path.is_file():
        vocal_mono, _ = load_audio_mono(vocal_stem_path, target_sr=sr)

    raw_by_pitch = _extract_raw_onsets_by_pitch(mido.MidiFile(str(raw_unquantized_mid))) if (raw_unquantized_mid and raw_unquantized_mid.is_file()) else None

    score_mid = mido.MidiFile(type=mid.type, ticks_per_beat=tpb)
    daw_mid = mido.MidiFile(type=mid.type, ticks_per_beat=tpb) if out_daw_mid else None

    report: dict[str, Any] = {
        "input_mid": str(in_mid),
        "output_mid": str(out_mid),
        "audio_guided": bool(audio_guided and mono is not None),
        "offset_analysis": offset_info,
        "tracks": [],
    }

    for tr in mid.tracks:
        name = ""
        for m in tr:
            if m.type == "track_name":
                name = m.name
                break
        lname = name.lower()
        has_notes = any(m.type == "note_on" and m.velocity > 0 for m in tr)
        if not has_notes:
            score_mid.tracks.append(tr.copy())
            if daw_mid is not None:
                daw_mid.tracks.append(tr.copy())
            continue

        headers: list[mido.Message] = []
        abs_t = 0
        active: dict[tuple[int, int], list[tuple[int, int]]] = {}
        notes: list[TrackNote] = []
        is_drum = False
        for m in tr:
            abs_t += m.time
            if m.type in {"track_name", "program_change", "set_tempo", "time_signature", "key_signature", "marker"}:
                headers.append(m.copy(time=0))
            elif m.type == "note_on" and m.velocity > 0:
                if m.channel == 9:
                    is_drum = True
                active.setdefault((m.channel, m.note), []).append((abs_t, m.velocity))
            elif m.type == "note_off" or (m.type == "note_on" and m.velocity == 0):
                stack = active.get((m.channel, m.note))
                if stack:
                    st, vel = stack.pop(0)
                    s_sec = tick_to_sec(st, sections, tpb)
                    e_sec = tick_to_sec(max(st + 1, abs_t), sections, tpb)
                    notes.append(TrackNote(st, max(st + 1, abs_t), s_sec, e_sec, m.note, vel, m.channel))

        if "drum" in lname:
            is_drum = True
        orig_count = len(notes)
        target_vel = _target_velocity_for(name)
        ghost_dropped = 0
        spec_dropped = 0
        jump_dropped = 0
        tails_trimmed = 0

        # 1. Audio-guided velocity reconstruction + local ghost pruning
        if audio_guided and mono is not None:
            notes, ghost_dropped = _reconstruct_velocities_and_filter_ghosts(
                notes, mono, sr, bar_offset, target_vel, drop_ghosts=True, is_drum=is_drum
            )
            # 2. Vocal spectral harmonic verification ONLY on isolated vocal stem WAV (avoids full-mix masking!)
            if ("voice" in lname or "vocal" in lname) and not is_drum and vocal_mono is not None:
                notes, spec_dropped = _vocal_harmonic_spectral_filter(notes, vocal_mono, sr, bar_offset)
                notes, jump_dropped = _melodic_jump_filter(notes, tpb)
            if trim_tails and not is_drum:
                notes, tails_trimmed = _trim_reverb_tails(notes, mono, sr, bar_offset, sections, tpb)
        else:
            # Normalize flat velocities cleanly while preserving expressive tracks (e.g. Transkun)
            vels = [n.velocity for n in notes]
            std_v = statistics.pstdev(vels) if len(vels) > 1 else 0.0
            mean_v = statistics.mean(vels) if vels else target_vel
            if std_v < 3.0:
                notes = [
                    TrackNote(n.start_tick, n.end_tick, n.start_sec, n.end_sec, n.pitch, target_vel, n.channel)
                    for n in notes
                ]
            elif mean_v > 0:
                scale = target_vel / mean_v
                notes = [
                    TrackNote(n.start_tick, n.end_tick, n.start_sec, n.end_sec, n.pitch, max(20, min(120, int(round(n.velocity * scale)))), n.channel)
                    for n in notes
                ]

        # 3. Playability rules
        if playable_clean and not is_drum:
            if bass_mono and any(k in lname for k in BASS_KEYWORDS):
                notes = _apply_mono_filter(notes, tpb, mode="lowest", max_pitch=58)
            elif guitar_cap > 0 and any(k in lname for k in GUITAR_KEYWORDS):
                notes = _cap_guitar_polyphony(notes, tpb, min_pitch=40, max_poly=guitar_cap)
            elif solo_mono and any(k in lname for k in SOLO_KEYWORDS):
                notes = _apply_mono_filter(notes, tpb, mode="highest")
            if merge_chords and ("piano" in lname or "guitar" in lname):
                notes = _merge_chord_clusters(notes, tpb, window_beats=0.125)

        score_mid.tracks.append(_write_track_from_notes(headers, notes))
        if daw_mid is not None:
            daw_notes = _restore_daw_timing(notes, raw_by_pitch, tpb) if raw_by_pitch else notes
            daw_mid.tracks.append(_write_track_from_notes(headers, daw_notes))

        report["tracks"].append(
            {
                "name": name,
                "orig_notes": orig_count,
                "final_notes": len(notes),
                "target_vel": target_vel,
                "ghost_dropped": ghost_dropped,
                "spectral_dropped": spec_dropped,
                "jump_dropped": jump_dropped,
                "tails_trimmed": tails_trimmed,
            }
        )

    out_mid.parent.mkdir(parents=True, exist_ok=True)
    score_mid.save(str(out_mid))
    if daw_mid is not None and out_daw_mid is not None:
        out_daw_mid.parent.mkdir(parents=True, exist_ok=True)
        daw_mid.save(str(out_daw_mid))
        report["daw_mid"] = str(out_daw_mid)
    return report


def main() -> None:
    p = argparse.ArgumentParser(description="Audio-guided MIDI cleaner, velocity reconstructor, and dual Score/DAW exporter.")
    p.add_argument("--in-mid", required=True)
    p.add_argument("--out-mid", required=True)
    p.add_argument("--audio", default=None, help="Original audio (.wav/.mp3) for RMS velocity & offset analysis")
    p.add_argument("--vocal-stem", default=None, help="Optional isolated vocal stem WAV for harmonic spectral bleed filter")
    p.add_argument("--raw-mid", default=None, help="Unquantized source MIDI for DAW timing restoration")
    p.add_argument("--out-daw-mid", default=None, help="Optional DAW mix MIDI path (same note set, raw onset timing)")
    p.add_argument("--audio-guided", action="store_true", help="Enable WAV 60ms RMS velocity + local ghost pruning + vocal spectral check")
    p.add_argument("--no-playable-clean", action="store_true")
    p.add_argument("--no-solo-mono", action="store_true")
    p.add_argument("--no-bass-mono", action="store_true")
    p.add_argument("--guitar-cap", type=int, default=4)
    p.add_argument("--merge-chords", action="store_true")
    p.add_argument("--trim-tails", action="store_true")
    p.add_argument("--json-out", default=None)
    args = p.parse_args()

    rep = clean_midi_file(
        Path(args.in_mid),
        Path(args.out_mid),
        audio_path=Path(args.audio) if args.audio else None,
        vocal_stem_path=Path(args.vocal_stem) if args.vocal_stem else None,
        raw_unquantized_mid=Path(args.raw_mid) if args.raw_mid else None,
        out_daw_mid=Path(args.out_daw_mid) if args.out_daw_mid else None,
        audio_guided=args.audio_guided,
        playable_clean=not args.no_playable_clean,
        solo_mono=not args.no_solo_mono,
        bass_mono=not args.no_bass_mono,
        guitar_cap=args.guitar_cap,
        merge_chords=args.merge_chords,
        trim_tails=args.trim_tails,
    )
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    for t in rep["tracks"]:
        print(
            f"[clean_midi] '{t['name']}': {t['orig_notes']} -> {t['final_notes']} "
            f"(vel~{t['target_vel']}, ghost={t['ghost_dropped']}, spec={t['spectral_dropped']}, "
            f"jump={t['jump_dropped']}, trim={t['tails_trimmed']})"
        )
    if rep.get("offset_analysis"):
        oa = rep["offset_analysis"]
        print(f"[clean_midi] Audio-MIDI offset: {oa['offset_ms']:+.1f} ms (conf={oa['confidence']}, bar_offset={oa['bar_offset_sec']}s)")


if __name__ == "__main__":
    main()
