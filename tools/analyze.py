#!/usr/bin/env python3
"""Noise and step-response analysis of a recording made with logger.py.

Usage:
    python analyze.py run1.csv                        # whole file
    python analyze.py run1.csv --quiet 2 12           # noise is measured between t = 2 s and t = 12 s
    python analyze.py run1.csv --out results.png

Prints markdown tables (paste them into the README) and saves a figure.

Rise-time algorithm (heating step followed by anything, e.g. a cooling phase):
    1. baseline  = median of the oversampled signal during the first --baseline seconds (default 2 s)
    2. peak      = maximum of a 0.5 s moving average of the oversampled signal AFTER the baseline period
                   (the smoothing keeps single noisy samples from being mistaken for the peak)
    3. step      = peak - baseline. If it is smaller than --min-step (default 1.0 C), or the baseline is not
                   steady, the recording has no clear heating step and NO rise time is reported.
    4. thresholds: 10 % and 90 % of the way from baseline to peak. The same two levels are used for all
                   four signals, so their rise times are directly comparable.
    5. crossings : searched only in the heating window (end of the baseline period -> peak), so the
                   cooling phase after the peak can never be mistaken for the step. A crossing counts when
                   the signal is at or above the level for --hold consecutive samples (default 5), and the
                   crossing time is linearly interpolated between samples. Without this, noise on the raw
                   signal would cross the 10 % level long before the real rise starts.
    6. rise time = t(90 %) - t(10 %)
"""
import argparse

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

SERIES = [("raw_cC", "raw (10-bit)"), ("os_cC", "16x oversampled"), ("ma_cC", "moving avg (8)"), ("iir_cC", "IIR (alpha 1/8)")]
COLORS = {"raw_cC": "C0", "os_cC": "C1", "ma_cC": "C2", "iir_cC": "C3"}
REFERENCE = "os_cC"      # signal used to find the baseline and the peak


def load(path):
    data = np.genfromtxt(path, delimiter=",", names=True, comments="#")
    t = data["t_ms"] / 1000.0
    return t, {k: data[k] / 100.0 for k, _ in SERIES}, data


def noise_table(t, sig, t0, t1):
    m = (t >= t0) & (t <= t1)
    if m.sum() < 20:
        raise SystemExit("Not enough samples in the quiet window.")
    rows = []
    base = np.std(sig["raw_cC"][m] - np.mean(sig["raw_cC"][m]), ddof=1)
    for key, label in SERIES:
        x = sig[key][m]
        # remove a straight line so slow drift does not count as noise
        coef = np.polyfit(t[m], x, 1)
        sd = np.std(x - np.polyval(coef, t[m]), ddof=1)
        rows.append((label, sd, base / sd if sd > 0 else float("inf")))
    return rows


# ---------------------------------------------------------------- rise-time analysis

def boxcar(x, n):
    """Centered moving average with n samples; the edges repeat the first/last value."""
    if n <= 1:
        return x.copy()
    padded = np.pad(x, (n // 2, n - 1 - n // 2), mode="edge")
    return np.convolve(padded, np.ones(n) / n, mode="valid")


def find_heating_step(t, ref, baseline_s, min_step):
    """Locate baseline, peak and the heating window. Returns a dict; 'ok' is False when there is no clear step."""
    fs = 1.0 / np.median(np.diff(t))
    base_mask = t <= t[0] + baseline_s
    i_start = int(np.flatnonzero(~base_mask)[0]) if (~base_mask).any() else len(t)
    out = {"ok": False, "reason": "", "i_start": i_start, "fs": fs}

    if i_start >= len(t) - 10:
        out["reason"] = f"recording is too short for a {baseline_s:.1f} s baseline plus a step"
        return out

    baseline = float(np.median(ref[base_mask]))
    base_sd = float(np.std(ref[base_mask], ddof=1)) if base_mask.sum() > 2 else 0.0

    smooth = boxcar(ref, max(1, int(round(0.5 * fs))))
    i_peak = i_start + int(np.argmax(smooth[i_start:]))
    peak = float(smooth[i_peak])
    step = peak - baseline
    out.update(baseline=baseline, peak=peak, step=step, i_peak=i_peak, t_peak=float(t[i_peak]), base_sd=base_sd)

    if step < min_step:
        out["reason"] = f"temperature rose only {step:.2f} C above the baseline (minimum is {min_step:.1f} C)"
    elif base_sd > 0.1 * step:
        out["reason"] = (f"baseline is not steady (std {base_sd:.2f} C is more than 10 % of the {step:.2f} C step): "
                         f"keep the sensor still during the first {baseline_s:.0f} s")
    elif i_peak - i_start < int(0.5 * fs):
        out["reason"] = "the peak comes right after the baseline period, so there is no heating phase to measure"
    else:
        out["ok"] = True
        out["at_end"] = (len(t) - 1 - i_peak) < int(0.5 * fs)   # still heating when the recording stopped
    return out


def first_sustained_crossing(t, x, level, i_from, i_to, hold):
    """Time at which x first goes to or above `level` and stays there for `hold` samples, searching
    indices i_from..i_to only. Linearly interpolated between the last sample below and the first above.
    Returns None if there is no such crossing."""
    seg = x[i_from:i_to + 1] >= level
    if len(seg) < hold:
        return None
    runs = np.convolve(seg.astype(int), np.ones(hold, dtype=int), mode="valid")
    hits = np.flatnonzero(runs == hold)
    if hits.size == 0:
        return None
    k = i_from + int(hits[0])
    if k > i_from and x[k - 1] < level and x[k] != x[k - 1]:
        frac = (level - x[k - 1]) / (x[k] - x[k - 1])
        return float(t[k - 1] + frac * (t[k] - t[k - 1]))
    return float(t[k])


def rise_times(t, sig, step_info, hold):
    """10-90 % rise time of every series in the heating window. Returns {key: (t10, t90, rise or None)}."""
    lo = step_info["baseline"] + 0.1 * step_info["step"]
    hi = step_info["baseline"] + 0.9 * step_info["step"]
    out = {}
    for key, _ in SERIES:
        a = first_sustained_crossing(t, sig[key], lo, step_info["i_start"], step_info["i_peak"], hold)
        b = first_sustained_crossing(t, sig[key], hi, step_info["i_start"], step_info["i_peak"], hold)
        rise = (b - a) if (a is not None and b is not None and b > a) else None
        out[key] = (a, b, rise)
    return out, lo, hi


# ---------------------------------------------------------------- main

def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("csv")
    p.add_argument("--quiet", nargs=2, type=float, metavar=("T0", "T1"), help="stable window in seconds for noise stats")
    p.add_argument("--out", default="results.png")
    p.add_argument("--baseline", type=float, default=2.0, help="seconds at the start used as the baseline (default 2)")
    p.add_argument("--min-step", type=float, default=1.0, help="smallest heating step in C that counts as a step (default 1.0)")
    p.add_argument("--hold", type=int, default=5, help="samples a threshold crossing must hold (default 5 = 50 ms)")
    args = p.parse_args()

    t, sig, data = load(args.csv)
    t0, t1 = args.quiet if args.quiet else (t[0], t[0] + min(10.0, t[-1] - t[0]))

    print(f"Samples: {len(t)}   duration: {t[-1] - t[0]:.1f} s   "
          f"overruns: {int(data['overruns'][-1])}   longest ADC ISR: {data['isr_ticks'][-1] * 0.5:.1f} us")
    print(f"\nNoise in the window {t0:.1f}-{t1:.1f} s (detrended standard deviation):\n")
    print("| Signal | Std dev (C) | Noise reduction vs raw |")
    print("|--------|-------------|------------------------|")
    for label, sd, ratio in noise_table(t, sig, t0, t1):
        print(f"| {label} | {sd:.3f} | {ratio:.1f}x |")

    # ---- rise time of the heating step
    info = find_heating_step(t, sig[REFERENCE], args.baseline, args.min_step)
    rises = lo = hi = None
    print("\n10-90 % rise time of the heating step:\n")
    if info["ok"]:
        rises, lo, hi = rise_times(t, sig, info, args.hold)
        print(f"Baseline {info['baseline']:.2f} C (first {args.baseline:.0f} s), peak {info['peak']:.2f} C at "
              f"t = {info['t_peak']:.1f} s, step {info['step']:.2f} C. "
              f"Thresholds: 10 % = {lo:.2f} C, 90 % = {hi:.2f} C.\n")
        print("| Signal | t at 10 % (s) | t at 90 % (s) | Rise time (s) |")
        print("|--------|---------------|---------------|---------------|")
        for key, label in SERIES:
            a, b, r = rises[key]
            fa = "n/a" if a is None else f"{a:.2f}"
            fb = "n/a" if b is None else f"{b:.2f}"
            fr = "n/a (crossing not found)" if r is None else f"{r:.2f}"
            print(f"| {label} | {fa} | {fb} | {fr} |")
        if info["at_end"]:
            print("\nNote: the peak is at the very end of the recording, so the temperature may still have been "
                  "rising. Record a bit longer after the step.")
        print("\nNote: the same thresholds are used for all signals. The raw signal is noisy, so its crossings "
              "are less reliable than those of the filtered signals.")
    else:
        print(f"No clear heating step found: {info['reason']}. Rise times are not reported.\n")
        print("| Signal | Rise time (s) |")
        print("|--------|---------------|")
        for _, label in SERIES:
            print(f"| {label} | n/a |")

    # ---- figure
    n_panels = 3 if info["ok"] else 2
    fig, ax = plt.subplots(n_panels, 1, figsize=(10, 3.6 * n_panels))

    for key, label in SERIES:
        ax[0].plot(t, sig[key], label=label, color=COLORS[key], lw=1.6 if key in ("iir_cC", "ma_cC") else 0.8,
                   alpha=0.5 if key == "raw_cC" else 1.0)
    ax[0].set_xlabel("time (s)")
    ax[0].set_ylabel("temperature (C)")
    ax[0].set_title("LM35 on Arduino Uno: raw vs filtered")
    ax[0].grid(alpha=0.3)
    if info["ok"]:
        ax[0].axvspan(t[0], t[0] + args.baseline, color="grey", alpha=0.15, label="baseline period")
        ax[0].axvspan(t[info["i_start"]], t[info["i_peak"]], color="orange", alpha=0.08, label="heating window")
        ax[0].axvline(info["t_peak"], color="k", ls=":", lw=1)
    ax[0].legend(loc="best", fontsize=8)

    m = (t >= t0) & (t <= t1)
    for key, label in SERIES:
        ax[1].plot(t[m], sig[key][m] - np.mean(sig[key][m]), label=label, color=COLORS[key], lw=0.9)
    ax[1].set_xlabel("time (s)")
    ax[1].set_ylabel("deviation from mean (C)")
    ax[1].set_title(f"Noise zoom ({t0:.0f}-{t1:.0f} s)")
    ax[1].grid(alpha=0.3)

    if info["ok"]:
        found = [v for a_, b_, _ in rises.values() for v in (a_, b_) if v is not None]
        w0 = max(t[0], min(found) - 1.5) if found else t[info["i_start"]]
        w1 = min(t[-1], max(found) + 1.5) if found else info["t_peak"]
        wm = (t >= w0) & (t <= w1)
        for key, label in SERIES:
            ax[2].plot(t[wm], sig[key][wm], label=label, color=COLORS[key], lw=1.6 if key in ("iir_cC", "ma_cC") else 0.8,
                       alpha=0.5 if key == "raw_cC" else 1.0)
            a, b, _ = rises[key]
            if a is not None:
                ax[2].plot([a], [lo], "o", color=COLORS[key], ms=6, mec="k")
            if b is not None:
                ax[2].plot([b], [hi], "s", color=COLORS[key], ms=6, mec="k")
        for level, name in ((info["baseline"], "baseline"), (lo, "10 %"), (hi, "90 %"), (info["peak"], "peak")):
            ax[2].axhline(level, color="k", ls="--", lw=0.7, alpha=0.6)
            ax[2].text(w1, level, f" {name}", va="center", fontsize=8)
        ax[2].set_xlim(w0, w1 + 0.08 * (w1 - w0))
        ax[2].set_xlabel("time (s)")
        ax[2].set_ylabel("temperature (C)")
        ax[2].set_title("Rise-time zoom (circle = 10 % crossing, square = 90 % crossing)")
        ax[2].grid(alpha=0.3)
        ax[2].legend(loc="upper left", fontsize=8)

    fig.tight_layout()
    fig.savefig(args.out, dpi=150)
    print(f"\nFigure saved to {args.out}")


if __name__ == "__main__":
    main()
