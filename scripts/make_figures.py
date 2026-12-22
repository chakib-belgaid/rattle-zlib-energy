#!/usr/bin/env python3
"""Generate all 3 publication figures directly from raw results/ JSONL files.

Requires matplotlib (e.g. `uv run --with matplotlib python3 scripts/make_figures.py`).
"""
import json
import math
import statistics as st
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.lines import Line2D
from matplotlib.ticker import FixedLocator

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"
FIGURES = ROOT / "figures"
PKG = "package-0@intel-rapl:0"

INK = "#182633"
GREY = "#51606b"
GRID = "#d6dee2"
TEAL = "#006f65"
CYAN = "#0e4d64"
RUST = "#b3541e"
OCHRE = "#c48428"
SLATE = "#4f6d8a"


def setup_style():
    families = {f.name for f in font_manager.fontManager.ttflist}
    face = "Helvetica Neue" if "Helvetica Neue" in families else "DejaVu Sans"
    serif = "Georgia" if "Georgia" in families else "DejaVu Serif"
    plt.rcParams.update({
        "font.family": face,
        "figure.facecolor": "white",
        "axes.facecolor": "white",
        "text.color": INK,
        "font.size": 11.5,
        "svg.fonttype": "path",
        "svg.hashsalt": "rattle-zlib-energy",
    })
    return face, serif


def load_trials(run_id):
    p = RESULTS / run_id / "r001/trials.jsonl"
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()]


def pooled_medians(run_ids, arms, tasks):
    """Return dict[(task, arm)] -> {above_J, active_s, call_s, W_active, out_bytes}."""
    rows = {(t, a): {"ab": [], "act": [], "call": [], "out": []} for t in tasks for a in arms}
    for rid in run_ids:
        tr = [x for x in load_trials(rid) if not x["warmup"] and x["valid"]]
        idle = {x["block"]: x["window_uj"][PKG] / 1e6 for x in tr if x["arm"] == "I"}
        for x in tr:
            if x["arm"] in arms and x["task"] in tasks and x["block"] in idle:
                b = rows[(x["task"], x["arm"])]
                b["ab"].append(x["window_uj"][PKG] / 1e6 - idle[x["block"]])
                b["act"].append(x["active_s"])
                b["call"].append(x["call_ns"] / 1e9)
                b["out"].append(x["out_bytes"])
    out = {}
    for k, v in rows.items():
        ab = st.median(v["ab"])
        act = st.median(v["act"])
        out[k] = {
            "above_J": ab,
            "active_s": act,
            "call_s": st.median(v["call"]),
            "W_active": ab / act,
            "out_bytes": st.median(v["out"]),
        }
    return out


# ---------------- Figure 1: E36b Forest Plot (G/F) ----------------

def make_fig1(face, serif):
    runs = [
        RESULTS / "20261222-012201-36b-rattle-zlib-robustness",
        RESULTS / "20261222-015302-36b-rattle-zlib-robustness",
    ]
    tasks = [("1", "Compress · level 1"), ("6", "Compress · level 6"), ("9", "Compress · level 9"), ("d", "Decompress")]
    data = []
    for rno, path in enumerate(runs, 1):
        s = json.loads((path / "r001/summary.json").read_text())
        m = s["metrics"][s["package_domain"]]
        for code, label in tasks:
            gf = m[code]["G"]["ratio_to_ref_above_idle"]
            data.append({"task": label, "run": rno, "ratio": gf["point"], "low": gf["ci95"][0], "high": gf["ci95"][1]})

    f = plt.figure(figsize=(11.5, 6.8), dpi=130)
    colors = [TEAL, RUST]

    def tx(x, y, txt, size=11.5, c=INK, weight="normal", font=face, align="left"):
        f.text(x, y, txt, ha=align, va="center", fontsize=size, color=c, fontweight=weight, fontfamily=font)

    def rule(y, x0=0.044, x1=0.956):
        f.add_artist(Line2D([x0, x1], [y, y], transform=f.transFigure, color=GRID, lw=0.85, zorder=-2))

    tx(0.044, 0.935, "Rattle vs. profile-guided zlib-rs outside Silesia", 22, INK, "bold", serif)
    tx(0.044, 0.873, "CPU package energy above idle, ratio G / F relative to Rattle faster at 1×", 13, GREY)
    tx(0.956, 0.932, "E36b", 13, TEAL, "bold", align="right")
    rule(0.822)

    left, bottom, width, height = 0.295, 0.235, 0.415, 0.460
    ax = f.add_axes([left, bottom, width, height])
    ax.set_facecolor("none")
    ticks = [1.0, 1.2, 1.4, 1.6, 1.8, 2.0]
    ax.set(xlim=(0.92, 2.06), ylim=(-0.5, 3.5))
    ax.set_yticks([])
    ax.xaxis.set_major_locator(FixedLocator(ticks))
    ax.set_xticklabels([f"{t:g}×" for t in ticks], fontsize=11, color=GREY)
    ax.tick_params(length=0, pad=8)
    ax.spines[:].set_visible(False)
    for t in ticks:
        ax.axvline(t, color=INK if abs(t - 1.0) < 1e-6 else GRID, lw=1.35 if abs(t - 1.0) < 1e-6 else 0.75, zorder=1)

    tx(0.044, 0.762, "Task", 11.5, GREY, "bold")
    tx(0.740, 0.762, "Ratio", 11.5, GREY, "bold")
    tx(0.956, 0.762, "95% CI", 11.5, GREY, "bold", align="right")
    for idx_r, (mk, lbl) in enumerate(zip(("o", "s"), ("Run 1 (seed 3601)", "Run 2 (seed 3602)"))):
        x = left + 0.015 + idx_r * 0.205
        f.add_artist(Line2D([x], [0.762], marker=mk, ms=7.5, ls="", color=colors[idx_r], transform=f.transFigure))
        tx(x + 0.014, 0.762, lbl, 11.2, colors[idx_r], "bold")

    for i, rec in enumerate(data):
        j = rec["run"] - 1
        g = 3 - (i % 4)
        y = g + (0.16 if j == 0 else -0.16)
        y_fig = bottom + height * (y + 0.5) / 4
        if j == 0:
            tx(0.044, bottom + height * (g + 0.5) / 4, rec["task"], 12.5, INK, "bold")
            if g > 0:
                rule(bottom + height * g / 4)
        c = rec["ratio"]
        ax.errorbar(c, y, xerr=[[c - rec["low"]], [rec["high"] - c]],
                    color=colors[j], marker="os"[j], ms=5.8, markeredgewidth=1.2,
                    capthick=1.6, capsize=4, lw=2.2, zorder=3)
        tx(0.740, y_fig, f"{c:.2f}×", 12, colors[j], "bold")
        tx(0.956, y_fig, f"{rec['low']:.2f} – {rec['high']:.2f}", 11.5, INK, align="right")

    rule(0.158)
    tx(0.044, 0.110, "Above 1×, zlib-rs with PGO used more package energy. Rattle faster cut excess energy by 44.5%–48.1% across all four tasks.", 11.2, INK)
    tx(0.044, 0.058, "Intel Core i7-11700F (CPU 2, powersave/turbo on)  ·  6 non-Silesia files (30.6 MB/pass)  ·  12 paired blocks/run  ·  4,000 bootstrap resamples", 10.3, GREY)

    for ext in ("png", "svg"):
        f.savefig(FIGURES / f"fig1-e36b-rattle-vs-pgo.{ext}", dpi=180)
    plt.close(f)


# ---------------- Figure 2: 5-Arm Energy/Pass + AVX-512 Speed vs Power ----------------

def make_fig2(face, serif):
    e36b = pooled_medians(
        ["20261222-012201-36b-rattle-zlib-robustness", "20261222-015302-36b-rattle-zlib-robustness"],
        list("AFGZP"), list("169d"),
    )
    passes = {"1": 3, "6": 2, "9": 1, "d": 8}

    f = plt.figure(figsize=(12.6, 6.6), dpi=130)

    def tx(x, y, txt, size=11.5, c=INK, weight="normal", font=face, align="left"):
        f.text(x, y, txt, ha=align, va="center", fontsize=size, color=c, fontweight=weight, fontfamily=font)

    tx(0.04, 0.945, "Energy per pass across all five drivers — and the AVX-512 power trade-off", 20, INK, "bold", serif)
    tx(0.04, 0.892, "E36b non-Silesia corpus (30.6 MB uncompressed per pass), pooled medians across 24 blocks (2 runs)", 12.2, GREY)
    f.add_artist(Line2D([0.04, 0.96], [0.855, 0.855], transform=f.transFigure, color=GRID, lw=0.85))

    # Left panel: Energy above idle per 30.6 MB pass (grouped horizontal bars)
    ax1 = f.add_axes([0.130, 0.175, 0.440, 0.530])
    tasks = [("1", "Compress L1\n(3 passes)"), ("6", "Compress L6\n(2 passes)"), ("9", "Compress L9\n(1 pass)"), ("d", "Decompress\n(8 passes)")]
    arms = [
        ("A", "Rattle assembly (AVX-512)", CYAN),
        ("F", "Rattle faster", TEAL),
        ("G", "zlib-rs (PGO)", RUST),
        ("Z", "zlib-rs (no PGO)", OCHRE),
        ("P", "Python zlib 1.3", SLATE),
    ]
    bar_h = 0.145
    offsets = [-2 * bar_h, -bar_h, 0, bar_h, 2 * bar_h]
    y_bases = [3.0, 2.0, 1.0, 0.0]

    for y0, (tcode, _) in zip(y_bases, tasks):
        for off, (acode, _, col) in zip(offsets, arms):
            val = e36b[(tcode, acode)]["above_J"] / passes[tcode]
            y = y0 - off
            ax1.barh(y, val, height=bar_h * 0.84, color=col, edgecolor="none", zorder=3)
            ax1.text(val + 0.65, y, f"{val:.2f} J", va="center", ha="left", fontsize=8.8, color=INK)

    ax1.set_yticks(y_bases)
    ax1.set_yticklabels([lbl for _, lbl in tasks], fontsize=10.3, fontweight="bold", color=INK)
    ax1.set_xlim(0, 56)
    ax1.set_xlabel("Package energy above idle per 30.6 MB pass (J)", fontsize=10.5, color=GREY, labelpad=7)
    ax1.set_title("A. Energy above idle per pass (lower is better)", loc="left", fontsize=12, fontweight="bold", color=INK, pad=12)
    ax1.xaxis.grid(True, color=GRID, lw=0.75, zorder=0)
    ax1.set_axisbelow(True)
    for sp in ("top", "right"):
        ax1.spines[sp].set_visible(False)
    ax1.spines["left"].set_color(GRID)
    ax1.spines["bottom"].set_color(GRID)
    ax1.tick_params(axis="y", length=0, pad=7)
    ax1.tick_params(axis="x", colors=GREY)

    # Clean horizontal legend well above both panels
    lx = 0.04
    for _, name, col in arms:
        f.add_artist(Line2D([lx, lx + 0.014], [0.818, 0.818], lw=7, solid_capstyle="butt", color=col, transform=f.transFigure))
        tx(lx + 0.020, 0.818, name, 10.2, INK)
        lx += 0.195 if "assembly" in name else (0.145 if "faster" in name else (0.155 if "PGO)" in name and "no" not in name else 0.170))

    # Right panel: AVX-512 speed vs power trade-off (A vs F)
    ax2 = f.add_axes([0.665, 0.175, 0.295, 0.530])
    cats = ["Compress L1", "Compress L6", "Compress L9", "Decompress"]
    tcodes = ["1", "6", "9", "d"]
    time_pct, pow_pct, eng_pct = [], [], []
    for tc in tcodes:
        fa = e36b[(tc, "F")]
        aa = e36b[(tc, "A")]
        time_pct.append(100.0 * (aa["active_s"] / fa["active_s"] - 1.0))
        pow_pct.append(100.0 * (aa["W_active"] / fa["W_active"] - 1.0))
        eng_pct.append(100.0 * (aa["above_J"] / fa["above_J"] - 1.0))

    y2 = [3.0, 2.0, 1.0, 0.0]
    bh2 = 0.21
    ax2.axvline(0, color=INK, lw=1.1, zorder=2)
    for i, y0 in enumerate(y2):
        ax2.barh(y0 + bh2, time_pct[i], height=bh2 * 0.82, color="#6b93a8", label="Active time Δ" if i == 0 else "", zorder=3)
        ax2.barh(y0, pow_pct[i], height=bh2 * 0.82, color=RUST, label="Active power Δ (W)" if i == 0 else "", zorder=3)
        ax2.barh(y0 - bh2, eng_pct[i], height=bh2 * 0.82, color=CYAN, label="Net energy Δ (J)" if i == 0 else "", zorder=3)
        for dy, v, col in ((bh2, time_pct[i], "#3d6478"), (0, pow_pct[i], RUST), (-bh2, eng_pct[i], CYAN)):
            ha = "left" if v >= 0 else "right"
            dx = 0.7 if v >= 0 else -0.7
            ax2.text(v + dx, y0 + dy, f"{v:+.1f}%", va="center", ha=ha, fontsize=8.8, fontweight="bold" if dy == -bh2 else "normal", color=col)

    ax2.set_yticks(y2)
    ax2.set_yticklabels(cats, fontsize=10, fontweight="bold", color=INK)
    ax2.set_xlim(-25, 22)
    ax2.set_xlabel("% change of Rattle assembly vs. Rattle faster", fontsize=10.5, color=GREY, labelpad=7)
    ax2.set_title("B. AVX-512 trade-off (A vs. F)", loc="left", fontsize=12, fontweight="bold", color=INK, pad=12)
    ax2.xaxis.grid(True, color=GRID, lw=0.75, zorder=0)
    ax2.set_axisbelow(True)
    for sp in ("top", "right"):
        ax2.spines[sp].set_visible(False)
    ax2.spines["left"].set_color(GRID)
    ax2.spines["bottom"].set_color(GRID)
    ax2.tick_params(axis="y", length=0, pad=6)
    ax2.tick_params(axis="x", colors=GREY)
    ax2.legend(loc="upper left", frameon=True, facecolor="white", edgecolor=GRID, fontsize=8.6)

    f.add_artist(Line2D([0.04, 0.96], [0.068, 0.068], transform=f.transFigure, color=GRID, lw=0.85))
    tx(0.04, 0.034, "At L6, AVX-512 cuts time -16.0% (0.346 to 0.290 s) but raises active power +12.3% (33.0 to 37.0 W), netting -5.7% energy. At L1 and L9, AVX-512 does not reduce energy.", 10.0, GREY)

    for ext in ("png", "svg"):
        f.savefig(FIGURES / f"fig2-codecs-energy-and-power.{ext}", dpi=180)
    plt.close(f)


# ---------------- Figure 3: Proof Checking Cost — Runtime (E34) vs Build Time (E35) ----------------

def make_fig3(face, serif):
    e34 = pooled_medians(
        ["20261220-025400-34-rattle-zlib-energy", "20261220-031705-34-rattle-zlib-energy"],
        list("FUAV"), list("c"),
    )
    e35_builds = [json.loads(l) for l in (RESULTS / "20261220-035119-35-rattle-build-energy-v2/r001/builds.jsonl").read_text().splitlines() if l.strip()]
    p_clean = st.median(b["above_idle_J"] for b in e35_builds if b["mode"] == "P" and b["kind"] == "clean")
    p_clean_s = st.median(b["wall_s"] for b in e35_builds if b["mode"] == "P" and b["kind"] == "clean")
    u_clean = st.median(b["above_idle_J"] for b in e35_builds if b["mode"] == "U" and b["kind"] == "clean")
    u_clean_s = st.median(b["wall_s"] for b in e35_builds if b["mode"] == "U" and b["kind"] == "clean")
    p_inc = st.median(b["above_idle_J"] for b in e35_builds if b["mode"] == "P" and b["kind"] == "incremental")
    p_inc_s = st.median(b["wall_s"] for b in e35_builds if b["mode"] == "P" and b["kind"] == "incremental")

    f = plt.figure(figsize=(12.2, 5.8), dpi=130)

    def tx(x, y, txt, size=11.5, c=INK, weight="normal", font=face, align="left"):
        f.text(x, y, txt, ha=align, va="center", fontsize=size, color=c, fontweight=weight, fontfamily=font)

    tx(0.04, 0.935, "Formal proofs cost energy at build time, not at run time", 21, INK, "bold", serif)
    tx(0.04, 0.875, "E34 runtime compress L6 (Silesia 61.7 MB, 1 core) vs. E35 v2 Bazel build energy (16 threads, tmpfs)", 12.2, GREY)
    f.add_artist(Line2D([0.04, 0.96], [0.832, 0.832], transform=f.transFigure, color=GRID, lw=0.85))

    # Left panel: E34 Proved vs Unproved at Runtime
    ax1 = f.add_axes([0.075, 0.225, 0.365, 0.505])
    xs = [0.0, 1.0]
    w = 0.32
    proved_vals = [e34[("c", "F")]["above_J"], e34[("c", "A")]["above_J"]]
    unproved_vals = [e34[("c", "U")]["above_J"], e34[("c", "V")]["above_J"]]
    ax1.bar([x - w / 2 for x in xs], proved_vals, width=w * 0.9, color=TEAL, label="Proved (default)", zorder=3)
    ax1.bar([x + w / 2 for x in xs], unproved_vals, width=w * 0.9, color=OCHRE, label="Unproved (proved = False)", zorder=3)
    for x, pv, uv in zip(xs, proved_vals, unproved_vals):
        ax1.text(x - w / 2, pv + 0.5, f"{pv:.2f} J", ha="center", va="bottom", fontsize=9.8, fontweight="bold", color=TEAL)
        ax1.text(x + w / 2, uv + 0.5, f"{uv:.2f} J", ha="center", va="bottom", fontsize=9.8, fontweight="bold", color="#946016")

    ax1.text(0.0, 15.2, "U/F = 1.007\n(EQUIVALENT)", ha="center", va="bottom", fontsize=9.8, color=TEAL, fontweight="bold")
    ax1.text(1.0, 21.2, "V/A = 1.66×\n(drops AVX-512)", ha="center", va="bottom", fontsize=9.8, color=RUST, fontweight="bold")

    ax1.set_xticks(xs)
    ax1.set_xticklabels(["Rattle faster\n(portable)", "Rattle assembly\n(AVX-512)"], fontsize=10.8, fontweight="bold", color=INK)
    ax1.set_ylim(0, 27.0)
    ax1.set_ylabel("Package energy above idle (J)", fontsize=10.5, color=GREY)
    ax1.set_title("A. Run time: proofs off ≠ faster code (E34)", loc="left", fontsize=11.8, fontweight="bold", color=INK, pad=10)
    ax1.yaxis.grid(True, color=GRID, lw=0.75, zorder=0)
    ax1.set_axisbelow(True)
    for sp in ("top", "right"):
        ax1.spines[sp].set_visible(False)
    ax1.spines["left"].set_color(GRID)
    ax1.spines["bottom"].set_color(GRID)
    ax1.tick_params(axis="x", length=0, pad=8)
    ax1.tick_params(axis="y", colors=GREY)
    ax1.legend(loc="upper left", frameon=True, facecolor="white", edgecolor=GRID, fontsize=9.2)

    # Right panel: E35 Build-time energy (log scale horizontal bars)
    ax2 = f.add_axes([0.59, 0.225, 0.365, 0.505])
    labels = [
        f"Clean proved\n({p_clean_s:.1f} s)",
        f"Incremental proved\n(9 zlib crates, {p_inc_s:.1f} s)",
        f"Clean unproved\n({u_clean_s:.1f} s)",
    ]
    vals = [p_clean, p_inc, u_clean]
    cols = [RUST, CYAN, OCHRE]
    ys = [2.0, 1.0, 0.0]
    ax2.barh(ys, vals, height=0.52, color=cols, zorder=3)
    ax2.set_xscale("log")
    ax2.set_xlim(50, 450000)
    ax2.set_yticks(ys)
    ax2.set_yticklabels(labels, fontsize=10.2, fontweight="bold", color=INK)
    for y, v, col in zip(ys, vals, cols):
        lbl = f"{v:,.0f} J\n(94–139× clean U)" if y == 2.0 else f"{v:,.0f} J"
        ax2.text(v * 1.22, y, lbl, va="center", ha="left", fontsize=10.0, fontweight="bold", color=col)

    ax2.set_xlabel("Package energy above idle, log scale (J)", fontsize=10.5, color=GREY, labelpad=7)
    ax2.set_title("B. Build time: ~99% of clean build is proofs (E35 v2)", loc="left", fontsize=11.8, fontweight="bold", color=INK, pad=10)
    ax2.xaxis.grid(True, which="major", color=GRID, lw=0.75, zorder=0)
    ax2.set_axisbelow(True)
    for sp in ("top", "right"):
        ax2.spines[sp].set_visible(False)
    ax2.spines["left"].set_color(GRID)
    ax2.spines["bottom"].set_color(GRID)
    ax2.tick_params(axis="y", length=0, pad=8)
    ax2.tick_params(axis="x", colors=GREY)

    f.add_artist(Line2D([0.04, 0.96], [0.105, 0.105], transform=f.transFigure, color=GRID, lw=0.85))
    tx(0.04, 0.068, "E35 incremental unproved is omitted: comment-only edits hit Bazel's action cache and skipped final codegen/link (see README erratum).", 9.8, GREY)
    tx(0.04, 0.032, "E35 v2 n = 2 builds per cell (clean P/U range 93.5–138.9×, no CI claimed); E34 pooled medians over 24 paired blocks (2 runs).", 9.8, GREY)

    for ext in ("png", "svg"):
        f.savefig(FIGURES / f"fig3-proofs-runtime-vs-build.{ext}", dpi=180)
    plt.close(f)


def main():
    FIGURES.mkdir(parents=True, exist_ok=True)
    face, serif = setup_style()
    make_fig1(face, serif)
    make_fig2(face, serif)
    make_fig3(face, serif)
    print("Generated 3 figures (PNG + SVG) in", FIGURES)


if __name__ == "__main__":
    main()
