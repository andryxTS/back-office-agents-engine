#!/usr/bin/env python3
"""
tools/midi_studio_tool.py
Libreria e CLI universale in puro Python per analisi musicale, verifica integrita SMF
e rendering audio WAV di anteprima di file MIDI (Format 0/1, qualsiasi PPQ, qualsiasi BPM
o tempo map multipla 0x51, sustain CC64 o sustain 'baked' nelle durate).

Zero dipendenze esterne MIDI (stdlib puro; numpy opzionale solo per render-preview WAV).
"""

from __future__ import annotations

import argparse
import json
import math
import struct
import sys
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

NOTE_NAMES_IT = ["Do", "Do#", "Re", "Mib", "Mi", "Fa", "Fa#", "Sol", "Lab", "La", "Sib", "Si"]


def note_name(pitch: int) -> str:
    octv = (pitch // 12) - 1
    return f"{NOTE_NAMES_IT[pitch % 12]}{octv}"


def fmt_time(sec: float) -> str:
    if sec < 0:
        sec = 0.0
    m = int(sec // 60)
    s = sec - m * 60
    return f"{m}:{s:06.3f}"


def read_vlq(data: bytes, pos: int) -> Tuple[int, int]:
    val = 0
    for _ in range(4):
        b = data[pos]
        pos += 1
        val = (val << 7) | (b & 0x7F)
        if not (b & 0x80):
            return val, pos
    raise ValueError(f"VLQ malformato oltre 4 byte alla posizione {pos}")


def encode_vlq(val: int) -> bytes:
    if val < 0:
        raise ValueError(f"Delta-time negativo non ammesso in SMF: {val}")
    out = [val & 0x7F]
    val >>= 7
    while val:
        out.append((val & 0x7F) | 0x80)
        val >>= 7
    out.reverse()
    return bytes(out)


def parse_midi(path: str | Path) -> Dict[str, Any]:
    raw = Path(path).read_bytes()
    if len(raw) < 14 or raw[:4] != b"MThd":
        raise ValueError(f"Header SMF MThd non valido: {path}")
    hdr_len, fmt, ntrks, division = struct.unpack(">IHHH", raw[4:14])
    if division & 0x8000:
        raise ValueError("Divisione SMPTE non supportata; atteso PPQ (ticks per quarter note).")
    pos = 8 + hdr_len
    tracks: List[List[Tuple[Any, ...]]] = []

    for t in range(ntrks):
        if raw[pos : pos + 4] != b"MTrk":
            raise ValueError(f"Chunk MTrk atteso alla traccia {t} (offset {pos})")
        trk_len = struct.unpack(">I", raw[pos + 4 : pos + 8])[0]
        pos += 8
        end = pos + trk_len
        if end > len(raw):
            raise ValueError(f"Traccia {t} troncata: attesi {trk_len} byte")
        abs_tick = 0
        running_status: Optional[int] = None
        events: List[Tuple[Any, ...]] = []
        while pos < end:
            delta, pos = read_vlq(raw, pos)
            abs_tick += delta
            b = raw[pos]
            if b == 0xFF:
                meta_type = raw[pos + 1]
                pos += 2
                mlen, pos = read_vlq(raw, pos)
                mdata = raw[pos : pos + mlen]
                pos += mlen
                events.append((abs_tick, "meta", meta_type, mdata))
            elif b in (0xF0, 0xF7):
                pos += 1
                slen, pos = read_vlq(raw, pos)
                sdata = raw[pos : pos + slen]
                pos += slen
                events.append((abs_tick, "sysex", b, sdata))
            else:
                if b & 0x80:
                    status = b
                    running_status = status
                    pos += 1
                else:
                    if running_status is None:
                        raise ValueError(f"Running status assente a offset {pos}")
                    status = running_status
                ev_type = status & 0xF0
                ch = status & 0x0F
                if ev_type in (0xC0, 0xD0):
                    d1 = raw[pos]
                    pos += 1
                    events.append((abs_tick, "ch", ev_type, ch, d1, 0))
                else:
                    d1 = raw[pos]
                    d2 = raw[pos + 1]
                    pos += 2
                    events.append((abs_tick, "ch", ev_type, ch, d1, d2))
        tracks.append(events)

    return {"format": fmt, "ntrks": ntrks, "ppq": division, "tracks": tracks, "size_bytes": len(raw)}


def build_tempo_map(midi: Dict[str, Any]) -> List[Tuple[int, int]]:
    """Costruisce la tempo map ordinata [(tick, us_per_beat)] da tutti i meta-eventi 0x51."""
    tempos: List[Tuple[int, int]] = []
    for trk in midi["tracks"]:
        for ev in trk:
            if ev[1] == "meta" and ev[2] == 0x51 and len(ev[3]) == 3:
                us = (ev[3][0] << 16) | (ev[3][1] << 8) | ev[3][2]
                if us > 0:
                    tempos.append((ev[0], us))
    tempos.sort(key=lambda x: x[0])
    if not tempos or tempos[0][0] > 0:
        tempos.insert(0, (0, 500000))  # 120 BPM default SMF solo se assente a tick 0
    dedup: List[Tuple[int, int]] = []
    for tick, us in tempos:
        if dedup and dedup[-1][0] == tick:
            dedup[-1] = (tick, us)
        else:
            dedup.append((tick, us))
    return dedup


def tick_to_sec(tick: float, tempo_map: Sequence[Tuple[int, int]], ppq: int) -> float:
    sec = 0.0
    prev_tick = 0.0
    prev_us = tempo_map[0][1]
    for t_tick, t_us in tempo_map[1:]:
        if tick <= t_tick:
            return sec + (tick - prev_tick) * (prev_us / 1e6) / ppq
        sec += (t_tick - prev_tick) * (prev_us / 1e6) / ppq
        prev_tick = float(t_tick)
        prev_us = t_us
    return sec + (tick - prev_tick) * (prev_us / 1e6) / ppq


def sec_to_tick(target_sec: float, tempo_map: Sequence[Tuple[int, int]], ppq: int) -> int:
    if target_sec <= 0.0:
        return 0
    sec = 0.0
    prev_tick = 0
    prev_us = tempo_map[0][1]
    for t_tick, t_us in tempo_map[1:]:
        seg_sec = (t_tick - prev_tick) * (prev_us / 1e6) / ppq
        if sec + seg_sec >= target_sec:
            rem = target_sec - sec
            return int(round(prev_tick + rem * ppq / (prev_us / 1e6)))
        sec += seg_sec
        prev_tick = t_tick
        prev_us = t_us
    rem = target_sec - sec
    return int(round(prev_tick + rem * ppq / (prev_us / 1e6)))


def extract_notes_and_cc(midi: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], List[Tuple[int, int]]]:
    ppq = midi["ppq"]
    tmap = build_tempo_map(midi)
    notes: List[Dict[str, Any]] = []
    ccs: List[Dict[str, Any]] = []
    metas: List[Dict[str, Any]] = []

    for ti, trk in enumerate(midi["tracks"]):
        active: Dict[Tuple[int, int], List[Tuple[int, int]]] = {}
        for ev in trk:
            tick = ev[0]
            if ev[1] == "meta":
                metas.append({
                    "track": ti,
                    "tick": tick,
                    "sec": tick_to_sec(tick, tmap, ppq),
                    "meta_type": ev[2],
                    "data": ev[3],
                })
            elif ev[1] == "ch":
                et, ch, d1, d2 = ev[2], ev[3], ev[4], ev[5]
                if et == 0x90 and d2 > 0:
                    active.setdefault((ch, d1), []).append((tick, d2))
                elif et == 0x80 or (et == 0x90 and d2 == 0):
                    lst = active.get((ch, d1))
                    if lst:
                        st, vel = lst.pop(0)
                        notes.append({
                            "track": ti,
                            "ch": ch,
                            "pitch": d1,
                            "vel": vel,
                            "start_tick": st,
                            "end_tick": tick,
                            "start_sec": tick_to_sec(st, tmap, ppq),
                            "end_sec": tick_to_sec(tick, tmap, ppq),
                        })
                elif et == 0xB0:
                    ccs.append({
                        "track": ti,
                        "ch": ch,
                        "tick": tick,
                        "sec": tick_to_sec(tick, tmap, ppq),
                        "ev_type": "cc",
                        "cc": d1,
                        "val": d2,
                    })
                else:
                    ccs.append({
                        "track": ti,
                        "ch": ch,
                        "tick": tick,
                        "sec": tick_to_sec(tick, tmap, ppq),
                        "ev_type": f"0x{et:02x}",
                        "d1": d1,
                        "d2": d2,
                    })
    notes.sort(key=lambda n: (n["start_tick"], n["pitch"]))
    return notes, ccs, metas, tmap


def detect_sustain_style(notes: Sequence[Dict[str, Any]], ccs: Sequence[Dict[str, Any]]) -> str:
    cc64 = [c for c in ccs if c.get("ev_type") == "cc" and c.get("cc") == 64]
    if cc64:
        return "cc64"
    if not notes:
        return "none"
    long_notes = sum(1 for n in notes if (n["end_sec"] - n["start_sec"]) >= 3.0)
    if long_notes / max(1, len(notes)) >= 0.08:
        return "baked"
    return "none"


def write_midi_format1(
    out_path: str | Path,
    ppq: int,
    notes: Sequence[Dict[str, Any]],
    tempo_map: Optional[Sequence[Tuple[int, int]]] = None,
    time_sigs: Optional[Sequence[Tuple[int, int, int, int, int]]] = None,
    extra_events: Optional[Sequence[Tuple[int, bytes]]] = None,
    track0_name: str = "MIDI Studio",
    track1_name: str = "Performance",
    program: int = 0,
) -> Path:
    """
    Scrive un file SMF Format 1 completo preservando l'intera tempo_map (qualsiasi BPM e cambi tempo),
    time signatures e CC/eventi extra (es. CC64).
    """
    tmap = list(tempo_map) if tempo_map else [(0, 500000)]
    tmap.sort(key=lambda x: x[0])

    # Track 0: tempo & time signatures
    t0_evs: List[Tuple[int, int, bytes]] = []
    n0 = track0_name.encode("utf-8")
    t0_evs.append((0, 0, bytes([0xFF, 0x03]) + encode_vlq(len(n0)) + n0))
    if time_sigs:
        for tick, num, denom_pow, clocks, n32 in time_sigs:
            t0_evs.append((int(tick), 1, bytes([0xFF, 0x58, 0x04, num, denom_pow, clocks, n32])))
    for tick, us in tmap:
        us_i = int(us)
        t0_evs.append((
            int(tick),
            2,
            bytes([0xFF, 0x51, 0x03, (us_i >> 16) & 0xFF, (us_i >> 8) & 0xFF, us_i & 0xFF]),
        ))
    t0_evs.sort(key=lambda x: (x[0], x[1]))
    t0 = bytearray()
    prev = 0
    for tick, _, payload in t0_evs:
        t0 += encode_vlq(tick - prev) + payload
        prev = tick
    t0 += encode_vlq(0) + bytes([0xFF, 0x2F, 0x00])

    # Track 1: notes + extra channel events
    t1_evs: List[Tuple[int, int, bytes]] = []
    n1 = track1_name.encode("utf-8")
    t1_evs.append((0, 0, bytes([0xFF, 0x03]) + encode_vlq(len(n1)) + n1))
    t1_evs.append((0, 0, bytes([0xC0, program & 0x7F])))

    if extra_events:
        for tick, payload in extra_events:
            t1_evs.append((int(round(tick)), 1, payload))

    for n in notes:
        ch = int(n.get("ch", 0)) & 0x0F
        p = int(n["pitch"]) & 0x7F
        v = max(1, min(127, int(n["vel"])))
        st = int(round(n["start_tick"]))
        en = int(round(n["end_tick"]))
        if en <= st:
            en = st + 10
        t1_evs.append((st, 3, bytes([0x90 | ch, p, v])))
        t1_evs.append((en, 2, bytes([0x80 | ch, p, 0])))

    t1_evs.sort(key=lambda x: (x[0], x[1]))
    t1 = bytearray()
    prev = 0
    for tick, _, payload in t1_evs:
        t1 += encode_vlq(tick - prev) + payload
        prev = tick
    t1 += encode_vlq(0) + bytes([0xFF, 0x2F, 0x00])

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("wb") as f:
        f.write(b"MThd" + struct.pack(">IHHH", 6, 1, 2, ppq))
        f.write(b"MTrk" + struct.pack(">I", len(t0)) + t0)
        f.write(b"MTrk" + struct.pack(">I", len(t1)) + t1)
    return out


def _effective_end_sec_with_cc64(note: Dict[str, Any], cc64_sorted: Sequence[Tuple[float, int]]) -> float:
    end_s = note["end_sec"]
    if not cc64_sorted:
        return end_s
    # Determina se il pedale CC64 e giu (>=64) al momento del Note-Off
    pedal_down = False
    for sec, val in cc64_sorted:
        if sec <= end_s:
            pedal_down = val >= 64
        else:
            if pedal_down and val < 64:
                return sec
    return end_s


def render_piano_wav(
    midi_or_notes: Any,
    start_sec: float,
    end_sec: float,
    wav_path: str | Path,
    sr: int = 22050,
    tempo_map: Optional[Sequence[Tuple[int, int]]] = None,
    ppq: int = 480,
    cc64_events: Optional[Sequence[Dict[str, Any]]] = None,
) -> Path:
    """
    Renderizza un'anteprima audio WAV pianistica (con supporto sia sustain baked sia CC64 reale)
    usando i tempi esatti dalla tempo map. Richiede numpy.
    """
    import numpy as np

    if isinstance(midi_or_notes, (str, Path)):
        m = parse_midi(midi_or_notes)
        notes, ccs, _, tmap = extract_notes_and_cc(m)
        ppq = m["ppq"]
        cc64_list = [(c["sec"], c["val"]) for c in ccs if c.get("ev_type") == "cc" and c.get("cc") == 64]
    elif isinstance(midi_or_notes, dict) and "tracks" in midi_or_notes:
        notes, ccs, _, tmap = extract_notes_and_cc(midi_or_notes)
        ppq = midi_or_notes["ppq"]
        cc64_list = [(c["sec"], c["val"]) for c in ccs if c.get("ev_type") == "cc" and c.get("cc") == 64]
    else:
        notes = list(midi_or_notes)
        tmap = list(tempo_map) if tempo_map else [(0, 500000)]
        cc64_list = []
        if cc64_events:
            for c in cc64_events:
                sec = c["sec"] if "sec" in c else tick_to_sec(c["tick"], tmap, ppq)
                cc64_list.append((sec, c["val"]))
    cc64_list.sort(key=lambda x: x[0])

    dur = max(0.1, end_sec - start_sec)
    n_samples = int(dur * sr)
    buf = np.zeros(n_samples, dtype=np.float64)

    for n in notes:
        s = n["start_sec"] if "start_sec" in n else tick_to_sec(n["start_tick"], tmap, ppq)
        e_raw = n["end_sec"] if "end_sec" in n else tick_to_sec(n["end_tick"], tmap, ppq)
        e = _effective_end_sec_with_cc64({"end_sec": e_raw}, cc64_list)
        if e < start_sec or s > end_sec:
            continue
        freq = 440.0 * (2.0 ** ((n["pitch"] - 69) / 12.0))
        vel_amp = ((n["vel"] / 127.0) ** 1.6) * 0.28
        decay_rate = 0.45 + 1.8 * max(0.0, (n["pitch"] - 36) / 60.0)
        rel_time = 0.08

        note_start = max(s, start_sec)
        note_end = min(e + rel_time, end_sec)
        if note_end <= note_start:
            continue

        i0 = int((note_start - start_sec) * sr)
        i1 = min(n_samples, int((note_end - start_sec) * sr))
        if i1 <= i0:
            continue
        t = (np.arange(i0, i1) / sr) + start_sec - s

        attack = np.minimum(1.0, t / 0.006)
        env = attack * np.exp(-decay_rate * t)
        note_dur = e - s
        rel_mask = t > note_dur
        if np.any(rel_mask):
            env[rel_mask] *= np.exp(-(t[rel_mask] - note_dur) / 0.025)

        bright = 0.35 + 0.65 * (n["vel"] / 127.0)
        sig = np.sin(2 * np.pi * freq * t)
        if freq * 2 < sr * 0.45:
            sig += (0.42 * bright) * np.sin(2 * np.pi * 2 * freq * t) * np.exp(-0.5 * t)
        if freq * 3 < sr * 0.45:
            sig += (0.20 * bright) * np.sin(2 * np.pi * 3 * freq * t) * np.exp(-1.1 * t)
        if freq * 4 < sr * 0.45:
            sig += (0.09 * bright) * np.sin(2 * np.pi * 4 * freq * t) * np.exp(-1.8 * t)

        buf[i0:i1] += vel_amp * env * sig

    peak = float(np.max(np.abs(buf))) if n_samples > 0 else 0.0
    if peak > 0.9:
        buf = buf * (0.88 / peak)
    pcm = (buf * 32767.0).astype(np.int16)

    out = Path(wav_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return out


def audit_midi(path: str | Path) -> Dict[str, Any]:
    p = Path(path)
    m = parse_midi(p)
    notes, ccs, metas, tmap = extract_notes_and_cc(m)
    ppq = m["ppq"]

    # Controllo note appese (bilancio Note-On vs Note-Off)
    hanging: Dict[str, int] = {}
    for ti, trk in enumerate(m["tracks"]):
        bal: Dict[Tuple[int, int], int] = {}
        for ev in trk:
            if ev[1] == "ch":
                et, ch, d1, d2 = ev[2], ev[3], ev[4], ev[5]
                if et == 0x90 and d2 > 0:
                    bal[(ch, d1)] = bal.get((ch, d1), 0) + 1
                elif et == 0x80 or (et == 0x90 and d2 == 0):
                    bal[(ch, d1)] = bal.get((ch, d1), 0) - 1
        for (ch, pitch), cnt in bal.items():
            if cnt != 0:
                hanging[f"T{ti}:ch{ch}:{note_name(pitch)}"] = cnt

    max_tick = max([ev[0] for trk in m["tracks"] for ev in trk] or [0])
    dur_sec = tick_to_sec(max_tick, tmap, ppq)
    vels = [n["vel"] for n in notes]
    vel127 = [n for n in notes if n["vel"] >= 127]
    sustain_style = detect_sustain_style(notes, ccs)
    cc64_count = sum(1 for c in ccs if c.get("ev_type") == "cc" and c.get("cc") == 64)

    return {
        "file": str(p),
        "valid_smf": len(hanging) == 0,
        "format": m["format"],
        "tracks": m["ntrks"],
        "ppq": ppq,
        "size_bytes": m["size_bytes"],
        "duration_sec": round(dur_sec, 3),
        "duration_fmt": fmt_time(dur_sec),
        "tempo_changes": [
            {"tick": tk, "sec": round(tick_to_sec(tk, tmap, ppq), 3), "bpm": round(60e6 / us, 2), "us_per_beat": us}
            for tk, us in tmap
        ],
        "note_count": len(notes),
        "velocity_min": min(vels) if vels else 0,
        "velocity_avg": round(sum(vels) / len(vels), 1) if vels else 0.0,
        "velocity_max": max(vels) if vels else 0,
        "vel_127_count": len(vel127),
        "sustain_style": sustain_style,
        "cc64_count": cc64_count,
        "hanging_notes": hanging,
    }


def cmd_inspect(args: argparse.Namespace) -> int:
    info = audit_midi(args.file)
    m = parse_midi(args.file)
    notes, ccs, _, tmap = extract_notes_and_cc(m)

    t_from = args.from_sec if args.from_sec is not None else 0.0
    t_to = args.to_sec if args.to_sec is not None else info["duration_sec"] + 1.0

    chords = []
    if args.chords:
        prev_t = None
        for n in notes:
            if t_from <= n["start_sec"] <= t_to and n["pitch"] <= 53 and n["vel"] >= 55:
                dt = round(n["start_sec"] - prev_t, 3) if prev_t is not None else 0.0
                top = [
                    f"{note_name(x['pitch'])}(v{x['vel']})"
                    for x in notes
                    if abs(x["start_sec"] - n["start_sec"]) <= 0.15 and x["pitch"] >= 60
                ]
                chords.append({
                    "sec": round(n["start_sec"], 3),
                    "time": fmt_time(n["start_sec"]),
                    "dt_sec": dt,
                    "bass": note_name(n["pitch"]),
                    "vel": n["vel"],
                    "top_notes": top[:5],
                })
                prev_t = n["start_sec"]

    timeline = []
    if args.all or args.from_sec is not None or args.to_sec is not None:
        for n in notes:
            if t_from <= n["start_sec"] <= t_to:
                timeline.append({
                    "tick": n["start_tick"],
                    "sec": round(n["start_sec"], 3),
                    "time": fmt_time(n["start_sec"]),
                    "note": note_name(n["pitch"]),
                    "pitch": n["pitch"],
                    "vel": n["vel"],
                    "dur_sec": round(n["end_sec"] - n["start_sec"], 3),
                    "track": n["track"],
                    "ch": n["ch"],
                })

    result = {"summary": info, "chords": chords, "timeline": timeline}
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    print(f"=== MIDI INSPECT: {info['file']} ===")
    print(
        f"Format={info['format']} Tracks={info['tracks']} PPQ={info['ppq']} "
        f"Duration={info['duration_fmt']} ({info['duration_sec']}s) Notes={info['note_count']}"
    )
    bpms = ", ".join(f"{t['bpm']} BPM @{fmt_time(t['sec'])}" for t in info["tempo_changes"])
    print(f"Tempo map: {bpms}")
    print(
        f"Velocity: min={info['velocity_min']} avg={info['velocity_avg']} max={info['velocity_max']} "
        f"(vel=127: {info['vel_127_count']}) | Sustain: {info['sustain_style']} (CC64={info['cc64_count']})"
    )
    if chords:
        print("\n--- HARMONIC / BASS MAP ---")
        for c in chords:
            print(f"  {c['time']} (+{c['dt_sec']:5.2f}s) BASS {c['bass']:5s} v={c['vel']:3d} | {' '.join(c['top_notes'])}")
    if timeline:
        print(f"\n--- TIMELINE ({fmt_time(t_from)} .. {fmt_time(t_to)}) ---")
        for it in timeline:
            print(
                f"  tick={it['tick']:6d} ({it['time']}) {it['note']:5s} ({it['pitch']:3d}) "
                f"vel={it['vel']:3d} dur={it['dur_sec']:.3f}s T{it['track']} ch{it['ch']}"
            )
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    res = audit_midi(args.file)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        status = "OK" if res["valid_smf"] else "ERRORI RILEVATI"
        print(f"AUDIT SMF [{status}]: {res['file']}")
        print(
            f"  Format={res['format']} Tracks={res['tracks']} PPQ={res['ppq']} "
            f"Duration={res['duration_fmt']} Notes={res['note_count']} "
            f"Sustain={res['sustain_style']} Vel127={res['vel_127_count']} Hanging={len(res['hanging_notes'])}"
        )
    return 0 if res["valid_smf"] else 1


def cmd_render_preview(args: argparse.Namespace) -> int:
    out = render_piano_wav(args.file, args.from_sec, args.to_sec, args.out, sr=args.sr)
    payload = {
        "ok": True,
        "source_midi": str(Path(args.file)),
        "wav_path": str(out),
        "from_sec": args.from_sec,
        "to_sec": args.to_sec,
        "sample_rate": args.sr,
        "size_bytes": out.stat().st_size,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"Preview WAV generata: {out} ({fmt_time(args.from_sec)} .. {fmt_time(args.to_sec)}, {payload['size_bytes']} B)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="MIDI Studio Tool universale (inspect / audit / render-preview)")
    sub = p.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("inspect", help="Analisi struttura, tempo map, armonia e note")
    pi.add_argument("--file", required=True, help="Percorso file .mid")
    pi.add_argument("--from", dest="from_sec", type=float, default=None, help="Inizio finestra in secondi")
    pi.add_argument("--to", dest="to_sec", type=float, default=None, help="Fine finestra in secondi")
    pi.add_argument("--all", action="store_true", help="Stampa tutte le note")
    pi.add_argument("--chords", action="store_true", help="Stampa mappa armonica/bassi")
    pi.add_argument("--json", action="store_true", help="Output JSON")
    pi.set_defaults(func=cmd_inspect)

    pa = sub.add_parser("audit", help="Verifica integrita SMF (0 note appese, tempo map, sustain)")
    pa.add_argument("--file", required=True, help="Percorso file .mid")
    pa.add_argument("--json", action="store_true", help="Output JSON")
    pa.set_defaults(func=cmd_audit)

    pr = sub.add_parser("render-preview", help="Genera anteprima audio WAV per verifica uditiva")
    pr.add_argument("--file", required=True, help="Percorso file .mid")
    pr.add_argument("--from", dest="from_sec", type=float, required=True, help="Inizio in secondi")
    pr.add_argument("--to", dest="to_sec", type=float, required=True, help="Fine in secondi")
    pr.add_argument("--out", required=True, help="Percorso file .wav di output")
    pr.add_argument("--sr", type=int, default=22050, help="Sample rate WAV (default 22050)")
    pr.add_argument("--json", action="store_true", help="Output JSON")
    pr.set_defaults(func=cmd_render_preview)

    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
