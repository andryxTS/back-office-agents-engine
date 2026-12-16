#!/usr/bin/env python3
"""
Audio Studio Tool (Universale) — Analisi armonica, allineamento Chroma,
montaggio musicale pre-attacco equal-power e anteprime WAV di verifica.

Dipendenze: numpy, scipy, soundfile (nessuna dipendenza pesante esterna).
"""

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import butter, correlate, filtfilt, find_peaks, stft

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

NOTE_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]


def parse_time(val) -> float:
    """Converte 'mm:ss.sss', 'hh:mm:ss.sss' o float/int in secondi."""
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    if ":" not in s:
        return float(s)
    parts = [float(p) for p in s.split(":")]
    if len(parts) == 2:
        return parts[0] * 60.0 + parts[1]
    if len(parts) == 3:
        return parts[0] * 3600.0 + parts[1] * 60.0 + parts[2]
    raise ValueError(f"Formato tempo non valido: {val}")


def fmt_time(sec: float) -> str:
    """Formatta secondi in m:ss.mmm."""
    sign = "-" if sec < 0 else ""
    sec = abs(float(sec))
    m = int(sec // 60)
    s = sec % 60
    return f"{sign}{m}:{s:06.3f}"


def parse_range(range_str: str) -> tuple[float, float]:
    """Converte 'start-end' (es. '1:45-2:00' o '105-120') in (start_s, end_s)."""
    s = range_str.strip()
    if "-" not in s:
        raise ValueError(f"Intervallo non valido (atteso start-end): {range_str}")
    a, b = s.split("-", 1)
    t0, t1 = parse_time(a), parse_time(b)
    if t1 <= t0:
        raise ValueError(f"Intervallo non valido (end <= start): {range_str}")
    return t0, t1


def _to_mono(x: np.ndarray) -> np.ndarray:
    return x.mean(axis=1) if x.ndim > 1 else x


def inspect_audio(path: str) -> dict:
    """Ispeziona formato, durata, RMS, picco e clipping di un file WAV."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"File non trovato: {path}")
    info = sf.info(str(p))
    data, sr = sf.read(str(p), dtype="float32", always_2d=True)
    mono = _to_mono(data)
    rms = float(np.sqrt(np.mean(mono ** 2)) + 1e-12)
    peak = float(np.max(np.abs(data)) + 1e-12)
    rms_db = float(20.0 * np.log10(rms))
    peak_db = float(20.0 * np.log10(peak))
    dur = float(len(data) / sr)
    return {
        "file": str(p.resolve()),
        "name": p.name,
        "samplerate": int(sr),
        "channels": int(info.channels),
        "subtype": str(info.subtype),
        "format": str(info.format),
        "frames": int(info.frames),
        "duration_s": round(dur, 4),
        "duration_fmt": fmt_time(dur),
        "rms_dbfs": round(rms_db, 2),
        "peak_linear": round(peak, 5),
        "peak_dbfs": round(peak_db, 2),
        "clipping": bool(peak >= 0.99),
        "size_bytes": int(p.stat().st_size),
    }


def compute_chroma(
    mono: np.ndarray,
    sr: int,
    t0: float,
    t1: float,
    hop_s: float = 0.05,
    nperseg: int = 8192,
) -> tuple[np.ndarray, np.ndarray]:
    """Calcola Chroma normalizzato a 12 classi di altezza (60-2200 Hz)."""
    i0 = max(0, int(round(t0 * sr)))
    i1 = min(len(mono), int(round(t1 * sr)))
    seg = mono[i0:i1]
    if len(seg) < nperseg:
        nperseg = max(512, 2 ** int(np.floor(np.log2(max(512, len(seg))))))
    hop = max(1, int(round(hop_s * sr)))
    noverlap = max(0, nperseg - hop)
    f, t, Zxx = stft(seg, fs=sr, nperseg=nperseg, noverlap=noverlap, boundary=None)
    mag2 = np.abs(Zxx) ** 2
    mask = (f >= 60.0) & (f <= 2200.0)
    f_m = f[mask]
    mag_m = mag2[mask, :]
    midi = 69.0 + 12.0 * np.log2(f_m / 440.0)
    pc = np.round(midi).astype(int) % 12
    chroma = np.zeros((12, mag_m.shape[1]), dtype=np.float32)
    for c in range(12):
        idx = pc == c
        if np.any(idx):
            chroma[c] = np.sum(mag_m[idx, :], axis=0)
    chroma = np.sqrt(chroma + 1e-12)
    norms = np.linalg.norm(chroma, axis=0, keepdims=True) + 1e-12
    chroma /= norms
    return (i0 / sr) + t, chroma


def _onsets_and_chroma_fine(
    mono: np.ndarray, sr: int, t0: float, t1: float, hop_s: float = 0.01
):
    i0 = max(0, int(round(t0 * sr)))
    i1 = min(len(mono), int(round(t1 * sr)))
    seg = mono[i0:i1]
    hop = max(1, int(round(hop_s * sr)))
    nperseg = 2048 if len(seg) >= 2048 else 512
    _, t, Z = stft(seg, fs=sr, nperseg=nperseg, noverlap=nperseg - hop, boundary=None)
    mag = np.log1p(10.0 * np.abs(Z))
    flux = np.maximum(0.0, np.diff(mag, axis=1)).sum(axis=0)
    flux = np.concatenate([[0.0], flux])

    n_frames = len(t)
    usable = min(len(seg), n_frames * hop)
    n_rms = usable // hop
    rms = np.sqrt(np.mean(seg[: n_rms * hop].reshape(n_rms, hop) ** 2, axis=1) + 1e-12)
    rms_db = 20.0 * np.log10(rms)
    if len(rms_db) < n_frames:
        rms_db = np.pad(rms_db, (0, n_frames - len(rms_db)), mode="edge")

    tca, ca = compute_chroma(mono, sr, t0, t1, hop_s=hop_s, nperseg=4096)
    return (i0 / sr) + t, flux, rms_db, tca, ca


def align_zone(
    base_path: str,
    donor_path: str,
    base_range: tuple[float, float],
    donor_range: tuple[float, float],
    dt_hint: float | None = None,
    rms_warn_db: float = 2.5,
) -> dict:
    """
    Allinea armonicamente base (A) e donor (B) nelle finestre indicate:
    1) Matrice di similarità Chroma 12-bin (step 50ms) -> top diagonali dt = tB - tA.
    2) Matching degli attacchi (spectral flux, step 10ms) attorno al dt ottimale.
    """
    a, sr_a = sf.read(base_path, dtype="float32", always_2d=True)
    b, sr_b = sf.read(donor_path, dtype="float32", always_2d=True)
    if sr_a != sr_b:
        raise ValueError(f"Sample rate diverso: base={sr_a} Hz, donor={sr_b} Hz")
    sr = sr_a
    am, bm = _to_mono(a), _to_mono(b)

    a0, a1 = base_range
    b0, b1 = donor_range
    ta, ca = compute_chroma(am, sr, a0, a1, hop_s=0.05)
    tb, cb = compute_chroma(bm, sr, b0, b1, hop_s=0.05)
    sim = ca.T @ cb
    na, nb = sim.shape

    win = min(80, max(20, min(na, nb) // 2))  # ~4s window when available
    diags = []
    for k in range(-na + 10, nb - 10):
        i_start = max(0, -k)
        i_end = min(na, nb - k)
        if i_end - i_start < win:
            continue
        vals = np.array([sim[i, i + k] for i in range(i_start, i_end)], dtype=np.float32)
        dt = float((tb[i_start + k] - ta[i_start]))
        if dt_hint is not None and abs(dt - dt_hint) > 4.0:
            continue
        cs = np.convolve(vals, np.ones(win, dtype=np.float32) / win, mode="valid")
        idx = int(np.argmax(cs))
        diags.append(
            {
                "similarity": round(float(cs[idx]), 4),
                "dt_s": round(dt, 3),
                "window_start_base_s": round(float(ta[i_start + idx]), 3),
                "window_start_donor_s": round(float(tb[i_start + idx + k]), 3),
            }
        )
    diags.sort(key=lambda d: d["similarity"], reverse=True)
    if not diags:
        raise RuntimeError("Nessun allineamento armonico trovato nelle finestre indicate.")

    best_dt = diags[0]["dt_s"]

    # Onset matching fine (10ms)
    ta_f, fa, ra, tca, ca_f = _onsets_and_chroma_fine(am, sr, a0, a1, hop_s=0.01)
    tb_f, fb, rb, tcb, cb_f = _onsets_and_chroma_fine(bm, sr, b0, b1, hop_s=0.01)

    peaks_a, _ = find_peaks(fa, distance=25, prominence=float(np.percentile(fa, 75)))
    peaks_b, _ = find_peaks(fb, distance=25, prominence=float(np.percentile(fb, 75)))

    candidates = []
    for pa in peaks_a:
        t_a = float(ta_f[pa])
        idx_ca = np.where((tca >= t_a + 0.05) & (tca <= t_a + 0.45))[0]
        if len(idx_ca) < 4:
            continue
        ch_a = ca_f[:, idx_ca].mean(axis=1)
        ch_a /= np.linalg.norm(ch_a) + 1e-12
        top3 = [NOTE_NAMES[i] for i in np.argsort(ch_a)[-3:][::-1]]

        best_match = None
        for pb in peaks_b:
            t_b = float(tb_f[pb])
            dt = t_b - t_a
            if abs(dt - best_dt) > 0.85:
                continue
            idx_cb = np.where((tcb >= t_b + 0.05) & (tcb <= t_b + 0.45))[0]
            if len(idx_cb) < 4:
                continue
            ch_b = cb_f[:, idx_cb].mean(axis=1)
            ch_b /= np.linalg.norm(ch_b) + 1e-12
            post_sim = float(np.dot(ch_a, ch_b))

            idx_ca_pre = np.where((tca >= t_a - 0.35) & (tca <= t_a - 0.05))[0]
            idx_cb_pre = np.where((tcb >= t_b - 0.35) & (tcb <= t_b - 0.05))[0]
            pre_sim = 0.0
            if len(idx_ca_pre) >= 4 and len(idx_cb_pre) >= 4:
                p_a = ca_f[:, idx_ca_pre].mean(axis=1)
                p_a /= np.linalg.norm(p_a) + 1e-12
                p_b = cb_f[:, idx_cb_pre].mean(axis=1)
                p_b /= np.linalg.norm(p_b) + 1e-12
                pre_sim = float(np.dot(p_a, p_b))

            ra_pre = float(np.mean(ra[max(0, pa - 10) : max(1, pa)]))
            rb_pre = float(np.mean(rb[max(0, pb - 10) : max(1, pb)]))
            ra_post = float(np.mean(ra[pa : min(len(ra), pa + 30)]))
            rb_post = float(np.mean(rb[pb : min(len(rb), pb + 30)]))
            delta_rms = rb_post - ra_post

            # Punteggio musicale: premia alta similarità pre/post e dinamica coerente
            dyn_penalty = max(0.0, (abs(delta_rms) - rms_warn_db) * 0.04)
            score = 0.65 * post_sim + 0.35 * pre_sim - dyn_penalty
            if best_match is None or score > best_match["score"]:
                best_match = {
                    "score": round(score, 4),
                    "base_s": round(t_a, 3),
                    "base_fmt": fmt_time(t_a),
                    "donor_s": round(t_b, 3),
                    "donor_fmt": fmt_time(t_b),
                    "dt_s": round(dt, 3),
                    "post_sim": round(post_sim, 3),
                    "pre_sim": round(pre_sim, 3),
                    "pre_rms_base_db": round(ra_pre, 1),
                    "pre_rms_donor_db": round(rb_pre, 1),
                    "post_rms_base_db": round(ra_post, 1),
                    "post_rms_donor_db": round(rb_post, 1),
                    "delta_rms_db": round(delta_rms, 1),
                    "dynamic_warning": bool(abs(delta_rms) > rms_warn_db),
                    "notes": top3,
                }
        if best_match:
            candidates.append(best_match)

    ranked = sorted(candidates, key=lambda c: c["score"], reverse=True)
    return {
        "best_dt_s": best_dt,
        "top_diagonals": diags[:5],
        "recommended": ranked[0] if ranked else None,
        "candidates": candidates,
    }


def refine_lag_and_attack(
    am: np.ndarray,
    bm: np.ndarray,
    sr: int,
    t_a_approx: float,
    t_b_approx: float,
    search_win: float = 0.45,
) -> tuple[int, int, float]:
    """
    Rifinitura sub-millisecondo del lag dt = tB - tA attorno a (t_a_approx, t_b_approx)
    tramite cross-correlazione d'inviluppo bandpass (150-3000 Hz) + fase fine,
    e localizzazione dell'attacco esatto della nota/accordo.
    """
    hw = int(round(search_win * sr))
    ia = int(round(t_a_approx * sr))
    ib = int(round(t_b_approx * sr))
    if ia - hw < 0 or ia + hw > len(am) or ib - hw < 0 or ib + hw > len(bm):
        return ia, ib, (ib - ia) / sr

    seg_a = am[ia - hw : ia + hw]
    seg_b = bm[ib - hw : ib + hw]

    b_filt, a_filt = butter(3, [150.0 / (sr / 2.0), min(3000.0, sr * 0.45) / (sr / 2.0)], btype="band")
    fa = filtfilt(b_filt, a_filt, seg_a)
    fb = filtfilt(b_filt, a_filt, seg_b)

    win_5ms = max(1, int(round(0.005 * sr)))
    kernel = np.ones(win_5ms, dtype=np.float32) / win_5ms
    env_a = np.convolve(np.abs(fa), kernel, mode="same")
    env_b = np.convolve(np.abs(fb), kernel, mode="same")

    ea_d = env_a[::10] - np.mean(env_a[::10])
    eb_d = env_b[::10] - np.mean(env_b[::10])
    cc_env = correlate(eb_d, ea_d, mode="full")
    lags_env = np.arange(-len(ea_d) + 1, len(ea_d)) * 10
    max_lag_samp = int(round(0.120 * sr))
    valid = np.abs(lags_env) <= max_lag_samp
    lag_coarse = int(lags_env[valid][int(np.argmax(cc_env[valid]))])

    ib_aligned = ib + lag_coarse
    if ib_aligned - hw < 0 or ib_aligned + hw > len(bm):
        lag_fine = 0
    else:
        w_fine = min(hw - 1, int(round(0.15 * sr)))
        fa_f = fa[hw - w_fine : hw + w_fine]
        seg_b2 = bm[ib_aligned - hw : ib_aligned + hw]
        fb_f = filtfilt(b_filt, a_filt, seg_b2)[hw - w_fine : hw + w_fine]
        cc_fine = correlate(fb_f, fa_f, mode="full")
        lags_fine = np.arange(-len(fa_f) + 1, len(fa_f))
        max_fine = int(round(0.015 * sr))
        valid_f = np.abs(lags_fine) <= max_fine
        lag_fine = int(lags_fine[valid_f][int(np.argmax(cc_fine[valid_f]))])

    ib_exact = ib + lag_coarse + lag_fine

    d_env = np.diff(env_a)
    search_r = min(hw - 2, int(round(0.080 * sr)))
    peak_rise_rel = int(np.argmax(d_env[hw - search_r : hw + search_r])) - search_r
    ia_attack = ia + peak_rise_rel
    ib_attack = ib_exact + peak_rise_rel
    return ia_attack, ib_attack, (ib_attack - ia_attack) / sr


def equal_power_splice(seg1: np.ndarray, seg2: np.ndarray, xfade_samples: int) -> np.ndarray:
    """Crossfade equal-power (cos/sin) fra fine di seg1 e inizio di seg2."""
    if xfade_samples <= 0:
        return np.concatenate([seg1, seg2], axis=0)
    t = np.linspace(0.0, np.pi / 2.0, xfade_samples, dtype=np.float32)
    fade_out = np.cos(t)[:, None]
    fade_in = np.sin(t)[:, None]
    overlap = seg1[-xfade_samples:] * fade_out + seg2[:xfade_samples] * fade_in
    return np.concatenate([seg1[:-xfade_samples], overlap, seg2[xfade_samples:]], axis=0)


def splice_audio(
    base_path: str,
    donor_path: str,
    in_base: float,
    in_donor: float,
    out_base: float,
    out_donor: float,
    out_path: str,
    xfade_ms: float = 40.0,
    pre_ms: float = 8.0,
    refine: bool = True,
    verify_dir: str | None = None,
    verify_half_sec: float = 8.0,
) -> dict:
    """
    Sostituisce in base (A) lo spezzone [in_base..out_base] con [in_donor..out_donor]
    da donor (B), applicando crossfade equal-power pre-attacco e preservando il formato WAV.
    """
    p_base = Path(base_path).resolve()
    p_donor = Path(donor_path).resolve()
    p_out = Path(out_path).resolve()
    if p_out == p_base or p_out == p_donor:
        raise ValueError("Protezione non distruttiva: il file di output non può sovrascrivere gli originali.")

    info_a = sf.info(str(p_base))
    info_b = sf.info(str(p_donor))
    if info_a.samplerate != info_b.samplerate:
        raise ValueError(f"Sample rate incompatibile: base={info_a.samplerate}, donor={info_b.samplerate}")
    if info_a.channels != info_b.channels:
        raise ValueError(f"Canali incompatibili: base={info_a.channels}, donor={info_b.channels}")

    a, sr = sf.read(str(p_base), dtype="float32", always_2d=True)
    b, _ = sf.read(str(p_donor), dtype="float32", always_2d=True)
    am, bm = _to_mono(a), _to_mono(b)

    if refine:
        ia_in, ib_in, dt_in = refine_lag_and_attack(am, bm, sr, in_base, in_donor)
        ia_out, ib_out, dt_out = refine_lag_and_attack(am, bm, sr, out_base, out_donor)
    else:
        ia_in, ib_in = int(round(in_base * sr)), int(round(in_donor * sr))
        ia_out, ib_out = int(round(out_base * sr)), int(round(out_donor * sr))
        dt_in, dt_out = (ib_in - ia_in) / sr, (ib_out - ia_out) / sr

    xfade = max(2, int(round(xfade_ms * 0.001 * sr)))
    pre = max(0, int(round(pre_ms * 0.001 * sr)))

    in_a_end = ia_in - pre
    in_b_start = ib_in - pre - xfade
    out_b_end = ib_out - pre
    out_a_start = ia_out - pre - xfade

    if in_a_end <= xfade or in_b_start < 0 or out_b_end <= in_b_start + xfade or out_a_start < 0:
        raise ValueError("Punti di taglio fuori intervallo valido rispetto alla lunghezza dei file.")

    part1 = a[:in_a_end]
    part2 = b[in_b_start:out_b_end]
    part3 = a[out_a_start:]

    ab = equal_power_splice(part1, part2, xfade)
    in_splice_pos = len(part1) - xfade // 2
    out_splice_pos = len(ab) - xfade // 2
    final = equal_power_splice(ab, part3, xfade)

    peak = float(np.max(np.abs(final)) + 1e-12)
    peak_db = float(20.0 * np.log10(peak))
    rms_db = float(20.0 * np.log10(np.sqrt(np.mean(_to_mono(final) ** 2)) + 1e-12))

    p_out.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(p_out), final, sr, subtype=info_a.subtype)

    verify_clips = {}
    if verify_dir:
        vdir = Path(verify_dir)
        vdir.mkdir(parents=True, exist_ok=True)
        half = int(round(verify_half_sec * sr))
        c_in = final[max(0, in_splice_pos - half) : min(len(final), in_splice_pos + half)]
        c_out = final[max(0, out_splice_pos - half) : min(len(final), out_splice_pos + half)]
        p_vin = vdir / "verify_in.wav"
        p_vout = vdir / "verify_out.wav"
        sf.write(str(p_vin), c_in, sr, subtype=info_a.subtype)
        sf.write(str(p_vout), c_out, sr, subtype=info_a.subtype)
        verify_clips = {"verify_in": str(p_vin.resolve()), "verify_out": str(p_vout.resolve())}

    dur = len(final) / sr
    return {
        "output": str(p_out),
        "samplerate": int(sr),
        "channels": int(info_a.channels),
        "subtype": str(info_a.subtype),
        "duration_s": round(dur, 4),
        "duration_fmt": fmt_time(dur),
        "peak_linear": round(peak, 5),
        "peak_dbfs": round(peak_db, 2),
        "rms_dbfs": round(rms_db, 2),
        "clipping": bool(peak >= 0.99),
        "in_junction": {
            "base_attack_s": round(ia_in / sr, 4),
            "base_attack_fmt": fmt_time(ia_in / sr),
            "donor_attack_s": round(ib_in / sr, 4),
            "donor_attack_fmt": fmt_time(ib_in / sr),
            "dt_s": round(dt_in, 4),
            "final_pos_s": round(in_splice_pos / sr, 4),
            "final_pos_fmt": fmt_time(in_splice_pos / sr),
        },
        "out_junction": {
            "base_attack_s": round(ia_out / sr, 4),
            "base_attack_fmt": fmt_time(ia_out / sr),
            "donor_attack_s": round(ib_out / sr, 4),
            "donor_attack_fmt": fmt_time(ib_out / sr),
            "dt_s": round(dt_out, 4),
            "final_pos_s": round(out_splice_pos / sr, 4),
            "final_pos_fmt": fmt_time(out_splice_pos / sr),
        },
        "verify_clips": verify_clips,
    }


def extract_preview(path: str, t_from: float, t_to: float, out_path: str) -> dict:
    """Estrae uno spezzone WAV [t_from..t_to] per ascolto diretto con read_file."""
    p = Path(path)
    info = sf.info(str(p))
    data, sr = sf.read(str(p), dtype="float32", always_2d=True)
    i0 = max(0, int(round(t_from * sr)))
    i1 = min(len(data), int(round(t_to * sr)))
    if i1 <= i0:
        raise ValueError("Intervallo anteprima vuoto o non valido.")
    p_out = Path(out_path).resolve()
    p_out.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(p_out), data[i0:i1], sr, subtype=info.subtype)
    return {
        "output": str(p_out),
        "from_s": round(i0 / sr, 3),
        "to_s": round(i1 / sr, 3),
        "duration_s": round((i1 - i0) / sr, 3),
    }


def main():
    parser = argparse.ArgumentParser(description="Audio Studio Tool — Montaggio musicale WAV")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ins = sub.add_parser("inspect", help="Ispeziona formato, durata, RMS e picco di un WAV")
    p_ins.add_argument("--file", required=True)
    p_ins.add_argument("--json", action="store_true")

    p_aln = sub.add_parser("align", help="Allineamento armonico Chroma + attacchi tra base e donor")
    p_aln.add_argument("--base", required=True)
    p_aln.add_argument("--donor", required=True)
    p_aln.add_argument("--base-range", required=True, help="Es. 1:44-1:54 oppure 104-114")
    p_aln.add_argument("--donor-range", required=True, help="Es. 1:47-1:57 oppure 107-117")
    p_aln.add_argument("--dt-hint", type=float, default=None)
    p_aln.add_argument("--json", action="store_true")

    p_spl = sub.add_parser("splice", help="Sostituzione musicale pre-attacco con crossfade equal-power")
    p_spl.add_argument("--base", required=True)
    p_spl.add_argument("--donor", required=True)
    p_spl.add_argument("--in-base", required=True)
    p_spl.add_argument("--in-donor", required=True)
    p_spl.add_argument("--out-base", required=True)
    p_spl.add_argument("--out-donor", required=True)
    p_spl.add_argument("--out", required=True)
    p_spl.add_argument("--xfade-ms", type=float, default=40.0)
    p_spl.add_argument("--pre-ms", type=float, default=8.0)
    p_spl.add_argument("--no-refine", action="store_true")
    p_spl.add_argument("--verify-dir", default=None)
    p_spl.add_argument("--json", action="store_true")

    p_prv = sub.add_parser("preview", help="Estrae un breve WAV di anteprima per read_file")
    p_prv.add_argument("--file", required=True)
    p_prv.add_argument("--from", dest="t_from", required=True)
    p_prv.add_argument("--to", dest="t_to", required=True)
    p_prv.add_argument("--out", required=True)
    p_prv.add_argument("--json", action="store_true")

    args = parser.parse_args()

    if args.cmd == "inspect":
        res = inspect_audio(args.file)
    elif args.cmd == "align":
        res = align_zone(
            args.base,
            args.donor,
            parse_range(args.base_range),
            parse_range(args.donor_range),
            dt_hint=args.dt_hint,
        )
    elif args.cmd == "splice":
        res = splice_audio(
            args.base,
            args.donor,
            parse_time(args.in_base),
            parse_time(args.in_donor),
            parse_time(args.out_base),
            parse_time(args.out_donor),
            args.out,
            xfade_ms=args.xfade_ms,
            pre_ms=args.pre_ms,
            refine=not args.no_refine,
            verify_dir=args.verify_dir,
        )
    elif args.cmd == "preview":
        res = extract_preview(args.file, parse_time(args.t_from), parse_time(args.t_to), args.out)
    else:
        raise SystemExit(2)

    if getattr(args, "json", False):
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
    sys.exit(0)
