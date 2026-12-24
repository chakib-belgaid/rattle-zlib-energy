#!/usr/bin/env python3
"""E39 chart: joules per check against proof size, checker steps and CPU time, one dot per file.

  python3 -B scripts/plot_e39.py results/<run_1> results/<run_2> OUT.svg

Every number on the chart comes from the two runs through scripts/analyze_e39.py. Stdlib only."""
import importlib.util
import math
import os
import statistics
import sys

spec = importlib.util.spec_from_file_location("a39", os.path.join(os.path.dirname(os.path.abspath(__file__)), "analyze_e39.py"))
A = importlib.util.module_from_spec(spec)
spec.loader.exec_module(A)

INK, INK2, GRID, AXIS, DOT, BG = "#191919", "#666666", "#e7e7e7", "#c2c2c2", "#257de0", "#ffffff"
W, H, TOP, BOTTOM, LEFT, PANEL, GUTTER = 1200, 600, 190, 500, 78, 340, 36
Y0, Y1, YTICKS = 0.13, 6.0, (0.2, 0.5, 1, 2, 5)


def span(values, digits=0):
    """'24–25%' for the two runs, or one number where both round to the same."""
    texts = sorted({f"{100 * v:.{digits}f}" for v in values}, key=float)
    return "–".join(texts) + "%"


def text(x, y, s, size=14, fill=INK2, anchor="start", weight=400, extra=""):
    return f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{fill}" text-anchor="{anchor}" font-weight="{weight}"{extra}>{s}</text>'


def main(run1, run2, out):
    runs = [A.analyse(r, []) for r in (run1, run2)]
    assert all(r["valid"] for r in runs), "a run is not valid"
    rows = [r["rows"] for r in runs]
    second = {r["module"]: r for r in rows[1]}
    pts = [dict(r, J=(r["J"] + second[r["module"]]["J"]) / 2, cpu_s=(r["cpu_s"] + second[r["module"]]["cpu_s"]) / 2) for r in rows[0] if r["module"] in second]
    miss = {k: [statistics.median(A.loo_errors(x, A.PREDICTORS[k], "J")) for x in rows] for k in A.PREDICTORS}
    miss["cpu"] = [statistics.median(A.loo_proportional(x, "cpu_s", "J")) for x in rows]
    fit = {k: A.solve([A.PREDICTORS[k](r) for r in pts], [math.log(r["J"]) for r in pts]) for k in ("size", "steps")}
    const = math.exp(statistics.mean(math.log(r["J"] / r["cpu_s"]) for r in pts))
    line = lambda k: (lambda x: math.exp(fit[k][0] + fit[k][1] * A.lg(x)))  # noqa: E731
    panels = [
        ("Proof size", "Characters of proof code", span(miss["size"]), lambda r: r["chars"], line("size"), 800, 45000, ((1e3, "1K"), (3e3, "3K"), (1e4, "10K"), (3e4, "30K"))),
        ("Checker steps", "Elaboration + kernel steps", span(miss["steps"]), lambda r: r["E"] + r["K"], line("steps"), 1000, 1.2e6, ((1e3, "1K"), (1e4, "10K"), (1e5, "100K"), (1e6, "1M"))),
        ("CPU time", "Milliseconds of CPU time per check", span(miss["cpu"], 1), lambda r: 1000 * r["cpu_s"], lambda x: const * x / 1000, 3.8, 175, ((5, "5"), (10, "10"), (20, "20"), (50, "50"), (100, "100"))),
    ]
    y = lambda j: BOTTOM - (BOTTOM - TOP) * math.log(j / Y0) / math.log(Y1 / Y0)  # noqa: E731
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="system-ui, -apple-system, \'Segoe UI\', sans-serif" role="img" aria-label="Joules per proof check against proof size, checker steps and CPU time">',
           f'<rect width="{W}" height="{H}" fill="{BG}"/>',
           text(24, 40, f"CPU time predicts the energy of checking a proof. Size and step count are only rough guides.", 22, INK, weight=600),
           text(24, 66, f"One dot per Rattle proof file ({len(pts)} files, mean of two runs, one core of an i7-11700F, energy above idle). Dashed line: best fit."),
           text(24, 86, "Typical miss: median error when predicting a file that was left out of the fit, in each of the two runs."),
           text(24, TOP - 14, "Joules per check", 13)]
    for i, (name, xlabel, err, get, f, x0, x1, ticks) in enumerate(panels):
        left = LEFT + i * (PANEL + GUTTER)
        x = lambda v: left + PANEL * math.log(v / x0) / math.log(x1 / x0)  # noqa: B023, E731
        for t in YTICKS:
            svg.append(f'<line x1="{left}" x2="{left + PANEL}" y1="{y(t):.1f}" y2="{y(t):.1f}" stroke="{GRID}" stroke-width="1"/>')
            if i == 0:
                svg.append(text(left - 10, y(t) + 4.5, f"{t:g}", 13, anchor="end", extra=' style="font-variant-numeric:tabular-nums"'))
        svg.append(f'<line x1="{left}" x2="{left + PANEL}" y1="{BOTTOM}" y2="{BOTTOM}" stroke="{AXIS}" stroke-width="1"/>')
        for v, lab in ticks:
            svg.append(f'<line x1="{x(v):.1f}" x2="{x(v):.1f}" y1="{BOTTOM}" y2="{BOTTOM + 5}" stroke="{AXIS}" stroke-width="1"/>')
            svg.append(text(x(v), BOTTOM + 21, lab, 13, anchor="middle"))
        svg.append(text(left + PANEL / 2, BOTTOM + 44, xlabel, 13, anchor="middle"))
        svg.append(text(left, TOP - 60, name, 17, INK, weight=600))
        svg.append(text(left, TOP - 38, f"Typical miss {err}", 15, INK))
        for r in sorted(pts, key=lambda r: r["module"]):
            svg.append(f'<circle cx="{x(get(r)):.1f}" cy="{y(r["J"]):.1f}" r="4.5" fill="{DOT}" stroke="{BG}" stroke-width="1.5"><title>{r["module"]}: {r["J"]:.2f} J</title></circle>')
        lo, hi = min(map(get, pts)), max(map(get, pts))
        while f(hi) > Y1:
            hi *= 0.99
        while f(lo) < Y0:
            lo *= 1.01
        svg.append(f'<line x1="{x(lo):.1f}" y1="{y(f(lo)):.1f}" x2="{x(hi):.1f}" y2="{y(f(hi)):.1f}" stroke="{INK2}" stroke-width="1.5" stroke-dasharray="6 4"/>')
    svg.append(text(24, H - 16, f"All axes are logarithmic. Size and both step counts combined miss by {span(miss['size, E and K'], 1)}. Size alone {span(miss['size'], 1)}, steps alone {span(miss['steps'], 1)}. Data: rattle-zlib-energy E39, AnTT at commit 3237c14.", 13))
    svg.append("</svg>")
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(svg) + "\n")
    print(f"{len(pts)} files; miss % per run: " + "; ".join(f"{k} " + " / ".join(f"{100 * v:.2f}" for v in m) for k, m in miss.items()))


if __name__ == "__main__":
    main(*sys.argv[1:4])
