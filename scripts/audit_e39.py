#!/usr/bin/env python3
"""E39 audit, written after the data: recomputes the rule inputs from the raw windows without the registered analysis script,
lists every excluded window, and predicts one run's joules from the other run's CPU time (so both do not come from the
same windows). It scores nothing; the verdicts are those of scripts/analyze_e39.py.

  python3 -B scripts/audit_e39.py results/<run_1> results/<run_2>

Stdlib only."""
import json
import math
import random
import statistics as st
import sys

PKG = "package-0@intel-rapl:0"


def load(run):
    with open(run + "/r001/trials.jsonl", encoding="utf-8") as fh:
        trials = [json.loads(x) for x in fh]
    with open(run + "/r001/summary.json", encoding="utf-8") as fh:
        files = json.load(fh)["files"]
    joules, cpu = {}, {}
    for i, f in enumerate(files):
        js, cs = [], []
        for block in (0, 1):
            w = {t["arm"]: t for t in trials if t["file"] == i and t["block"] == block and t["valid"]}
            if "A" in w and "B" in w:
                js.append((w["B"]["window_uj"][PKG] - w["A"]["window_uj"][PKG]) / 1e6 / f["n"])
                cs.append((w["B"]["cpu_s"] - w["A"]["cpu_s"]) / f["n"])
        if len(js) == 2:
            joules[i], cpu[i] = sum(js) / 2, sum(cs) / 2
    return trials, files, joules, cpu


def ols(xs, ys):
    k = len(xs[0])
    a = [[sum(r[p] * r[q] for r in xs) for q in range(k)] + [sum(r[p] * v for r, v in zip(xs, ys))] for p in range(k)]
    for c in range(k):
        p = max(range(c, k), key=lambda r: abs(a[r][c]))
        a[c], a[p] = a[p], a[c]
        for r in range(k):
            if r != c:
                m = a[r][c] / a[c][c]
                a[r] = [u - m * v for u, v in zip(a[r], a[c])]
    return [a[i][k] / a[i][i] for i in range(k)]


def held_out(xs, ys):
    out = []
    for i in range(len(ys)):
        b = ols([r for j, r in enumerate(xs) if j != i], [v for j, v in enumerate(ys) if j != i])
        out.append(100 * abs(math.exp(sum(p * q for p, q in zip(b, xs[i])) - ys[i]) - 1))
    return out


def main(argv):
    runs = [load(r) for r in argv]
    for n, (trials, files, joules, cpu) in enumerate(runs, 1):
        ids = sorted(joules)
        ys = [math.log(joules[i]) for i in ids]
        feats = lambda *cols: [[1.0] + [math.log(c(files[i])) for c in cols] for i in ids]  # noqa: B023, E731
        size, e, k = (lambda f: f["chars"]), (lambda f: f["E"]), (lambda f: f["K"])
        err_size, err_steps = held_out(feats(size), ys), held_out(feats(lambda f: f["E"] + f["K"]), ys)
        rng, draws = random.Random(6 + n), []
        for _ in range(4000):
            pick = [rng.randrange(len(ids)) for _ in ids]
            draws.append(st.median(err_size[i] for i in pick) - st.median(err_steps[i] for i in pick))
        draws.sort()
        ratio = [joules[i] / cpu[i] for i in ids]
        print(f"run {n}: {len(ids)} files; held-out error, median %: size {st.median(err_size):.1f}, steps {st.median(err_steps):.1f}, "
              f"E and K {st.median(held_out(feats(e, k), ys)):.1f}, size, E and K {st.median(held_out(feats(size, e, k), ys)):.1f}")
        print(f"   size - steps = {st.median(err_size) - st.median(err_steps):.1f} points, CI95 [{draws[100]:.1f}, {draws[3899]:.1f}]")
        print(f"   J per CPU second: median {st.median(ratio):.2f}, min {min(ratio):.2f}, max {max(ratio):.2f}")
        for t in trials:
            if not t["valid"]:
                f = files[t["file"]]
                print(f"   excluded: {f['module']} block {t['block']} arm {t['arm']} exit {t['exit_code']}, {t['admitted']} declarations admitted "
                      f"({f['declarations']} per copy, n {f['n']}); {t.get('output_tail', '')[-220:].strip()!r}")
    for a, b in ((0, 1), (1, 0)):
        (_, _, ja, ca), (_, _, jb, _) = runs[a], runs[b]
        ids = sorted(set(ja) & set(jb))
        c = st.median(ja[i] / ca[i] for i in ids)
        err = sorted(100 * abs(c * ca[i] / jb[i] - 1) for i in ids)
        print(f"post hoc: CPU time x constant of run {a + 1} against the joules of run {b + 1}: median {st.median(err):.2f} %, "
              f"p90 {err[int(0.9 * len(err))]:.2f} %, max {err[-1]:.2f} % ({len(ids)} files)")


if __name__ == "__main__":
    main(sys.argv[1:])
