#!/usr/bin/env python3
"""E39: what predicts the package energy of checking a Rattle proof file? Applies the rules of NOTEBOOK:2026-12-24-E39.

  python3 -B scripts/analyze_e39.py results/<run_1> results/<run_2> [--csv OUT.csv]

Joules per check of a file = (window energy with 2N copies - window energy with N copies) / N, mean over the blocks: both
windows last as long, so start-up, loading and the idle floor cancel. Stdlib only."""
import csv
import json
import math
import os
import random
import statistics
import sys

N_BOOT, SEED, GAP, CPU_BAR = 4000, 39, 0.10, 0.05
median = statistics.median


def lg(v):
    return math.log(v + 1)


PREDICTORS = {
    "size": lambda r: [1.0, lg(r["chars"])],
    "steps": lambda r: [1.0, lg(r["E"] + r["K"])],
    "E and K": lambda r: [1.0, lg(r["E"]), lg(r["K"])],
    "size, E and K": lambda r: [1.0, lg(r["chars"]), lg(r["E"]), lg(r["K"])],
}


def solve(xs, ys):
    """Ordinary least squares by the normal equations."""
    k = len(xs[0])
    a = [[sum(x[i] * x[j] for x in xs) for j in range(k)] + [sum(x[i] * y for x, y in zip(xs, ys))] for i in range(k)]
    for i in range(k):
        p = max(range(i, k), key=lambda r: abs(a[r][i]))
        a[i], a[p] = a[p], a[i]
        for r in range(k):
            if r != i:
                q = a[r][i] / a[i][i]
                a[r] = [u - q * v for u, v in zip(a[r], a[i])]
    return [a[i][k] / a[i][i] for i in range(k)]


def loo_errors(rows, feats, key):
    """|predicted / measured - 1| of each file, from a power law fitted to all the other files."""
    xs, ys = [feats(r) for r in rows], [math.log(r[key]) for r in rows]
    out = []
    for i, x in enumerate(xs):
        b = solve(xs[:i] + xs[i + 1:], ys[:i] + ys[i + 1:])
        out.append(abs(math.exp(sum(p * q for p, q in zip(b, x)) - ys[i]) - 1))
    return out


def loo_proportional(rows, base, key):
    """The same, for measured = constant x base (constant = geometric mean over the other files)."""
    logs = [math.log(r[key] / r[base]) for r in rows]
    s, n = sum(logs), len(logs)
    return [abs(math.exp((s - x) / (n - 1) - x) - 1) for x in logs]


def percentile_ci(draws):
    draws = sorted(draws)
    return draws[int(0.025 * (len(draws) - 1))], draws[int(0.975 * (len(draws) - 1))]


def gap_ci(err_a, err_b, n_boot, seed, clusters=None):
    """median(err_a) - median(err_b), with a 95 % bootstrap interval over files (or over clusters of files)."""
    rng = random.Random(seed)
    groups = [[i] for i in range(len(err_a))]
    if clusters:
        by = {}
        for i, c in enumerate(clusters):
            by.setdefault(c, []).append(i)
        groups = [by[c] for c in sorted(by)]
    draws = []
    for _ in range(n_boot):
        idx = [i for g in rng.choices(groups, k=len(groups)) for i in g]
        draws.append(median([err_a[i] for i in idx]) - median([err_b[i] for i in idx]))
    return (median(err_a) - median(err_b), *percentile_ci(draws))


def spearman(xs, ys):
    def ranks(v):
        order, out, i = sorted(range(len(v)), key=v.__getitem__), [0.0] * len(v), 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                out[order[k]] = (i + j) / 2
            i = j + 1
        return out
    return statistics.correlation(ranks(xs), ranks(ys))


def per_file(trials, files, domain):
    """One row per file that has a valid pair of windows in every block."""
    blocks = sorted({t["block"] for t in trials if t["arm"] != "I"})
    by = {(t["block"], t["file"], t["arm"]): t for t in trials if t["arm"] != "I"}
    rows = []
    for i, f in enumerate(files):
        pairs = [(by.get((b, i, "A")), by.get((b, i, "B"))) for b in blocks]
        if not pairs or not all(a and b and a["valid"] and b["valid"] for a, b in pairs):
            continue
        diff = lambda get: [(get(b) - get(a)) / f["n"] for a, b in pairs]  # noqa: E731
        joules = diff(lambda t: t["window_uj"][domain] / 1e6)
        row = dict(f, J=statistics.mean(joules), J_blocks=joules, cpu_s=statistics.mean(diff(lambda t: t["cpu_s"])))
        for c in ("cycles", "instructions", "cache_misses"):
            if all(t.get(c) is not None for p in pairs for t in p):
                row[c] = statistics.mean(diff(lambda t, c=c: t[c]))
        rows.append(row)
    return rows


def rule_steps(ci_low_by_run):
    """R1: YES only if the whole interval is above 10 points in every run."""
    return "YES" if ci_low_by_run and all(lo > GAP for lo in ci_low_by_run) else "NO"


def rule_cpu(median_error_by_run):
    """R2: YES only if CPU time x one constant predicts the joules of a held-out file within 5 % (median) in every run."""
    return "YES" if median_error_by_run and all(e <= CPU_BAR for e in median_error_by_run) else "NO"


def quantiles(v):
    v = sorted(v)
    return [v[int(p * (len(v) - 1))] for p in (0.1, 0.5, 0.9)]


def analyse(run, lines):
    rdir = os.path.join(run, "r001")
    s = json.load(open(os.path.join(rdir, "summary.json"), encoding="utf-8"))
    trials = [json.loads(x) for x in open(os.path.join(rdir, "trials.jsonl"), encoding="utf-8")]
    files, pkg = s["files"], s["package_domain"]
    core = next((d for d in s["domains"] if d.startswith("core@")), None)
    rows = per_file(trials, files, pkg)
    bad = [r["module"] for r in rows if r["J"] <= 0 or r["cpu_s"] <= 0]
    rows = [r for r in rows if r["J"] > 0 and r["cpu_s"] > 0]
    valid = "error" not in s and s["copies_checked"] and len(rows) >= 0.95 * len(files)
    idle = [t["window_uj"][pkg] / 1e6 / t["window_s"] for t in trials if t["arm"] == "I" and t["valid"]]
    work = [t for t in trials if t["arm"] != "I"]
    say = lines.append
    say(f"== {os.path.basename(run.rstrip('/'))} seed {s['seed']}: E39-validity {'OK' if valid else 'FAILED'}; files {len(rows)}/{len(files)}, "
        f"windows {sum(t['valid'] for t in work)}/{len(work)} valid, non-positive files {bad}")
    say(f"   idle {median(idle):.3f} W (CV {100 * statistics.pstdev(idle) / statistics.mean(idle):.2f} %, n={len(idle)}); active s max {max(t['active_s'] for t in work):.2f} of {s['params']['window_s']}; "
        f"SMT sibling busy max {100 * max(t['sibling_busy'] or 0 for t in work):.1f} %; end temp {s['end_temp_c']} C")
    err = {n: loo_errors(rows, f, "J") for n, f in PREDICTORS.items()}
    say("   held-out error of joules per check, median (p90), %: " + "; ".join(f"{n} {100 * median(e):.1f} ({100 * quantiles(e)[2]:.0f})" for n, e in err.items()))
    gap, lo, hi = gap_ci(err["size"], err["steps"], N_BOOT, SEED)
    say(f"   R1 input: size - steps = {100 * gap:.1f} points, CI95 [{100 * lo:.1f}, {100 * hi:.1f}] (bar: whole CI above 10)")
    folders = [r["lib"] + "/" + "/".join(r["file"].split("/")[1:-1][:1]) for r in rows]
    g2, lo2, hi2 = gap_ci(err["size"], err["steps"], N_BOOT, SEED, folders)
    say(f"   sensitivity, bootstrap over {len(set(folders))} folders: CI95 [{100 * lo2:.1f}, {100 * hi2:.1f}]")
    cpu = loo_proportional(rows, "cpu_s", "J")
    say(f"   R2 input: joules = constant x CPU time, held-out error median {100 * median(cpu):.2f} % p90 {100 * quantiles(cpu)[2]:.1f} % (bar: median <= 5)")
    say("   J per CPU second p10/p50/p90: " + " / ".join(f"{q:.2f}" for q in quantiles([r["J"] / r["cpu_s"] for r in rows])))
    say("   J per check p10/p50/p90: " + " / ".join(f"{q:.3f}" for q in quantiles([r["J"] for r in rows]))
        + f"; J per 1000 characters {' / '.join(f'{q:.3f}' for q in quantiles([1000 * r['J'] / r['chars'] for r in rows]))}"
        + f"; J per 1000 steps {' / '.join(f'{q:.4f}' for q in quantiles([1000 * r['J'] / (r['E'] + r['K']) for r in rows]))}")
    say(f"   Spearman with J: size {spearman([r['chars'] for r in rows], [r['J'] for r in rows]):.3f}, steps {spearman([r['E'] + r['K'] for r in rows], [r['J'] for r in rows]):.3f}")
    say(f"   block-to-block difference of J per check, median {100 * median(abs(r['J_blocks'][0] / r['J_blocks'][-1] - 1) for r in rows):.2f} %")
    if core:
        rc = [r for r in per_file(trials, files, core) if r["J"] > 0]
        ec = {n: loo_errors(rc, PREDICTORS[n], "J") for n in ("size", "steps")}
        say("   core domain instead of package: size - steps = %.1f points, CI95 [%.1f, %.1f]" % tuple(100 * v for v in gap_ci(ec["size"], ec["steps"], N_BOOT, SEED)))
    # Performance counters are optional and independently available per file.
    diagnostics = []
    if all("cycles" in r for r in rows):
        diagnostics.append("GHz p10/p50/p90 " + " / ".join(f"{q:.2f}" for q in quantiles([r["cycles"] / r["cpu_s"] / 1e9 for r in rows])))
    if all("instructions" in r and r.get("cycles", 0) > 0 for r in rows):
        diagnostics.append("instructions per cycle " + " / ".join(f"{q:.2f}" for q in quantiles([r["instructions"] / r["cycles"] for r in rows])))
    if all("cache_misses" in r and r.get("instructions", 0) > 0 for r in rows):
        diagnostics.append("cache misses per 1000 instructions " + " / ".join(f"{q:.2f}" for q in quantiles([1000 * r["cache_misses"] / r["instructions"] for r in rows])))
    if diagnostics:
        say("   " + "; ".join(diagnostics))
    coef = solve([PREDICTORS["size, E and K"](r) for r in rows], [math.log(r["J"]) for r in rows])
    say("   exponents of the combined power law: size %.2f, E %.2f, K %.2f" % tuple(coef[1:]))
    return {"valid": valid, "lo": lo, "hi": hi, "gap": gap, "cpu": median(cpu), "rows": rows}


def main(argv):
    out_csv = None
    if "--csv" in argv:
        i = argv.index("--csv")
        out_csv = argv[i + 1]
        argv = argv[:i] + argv[i + 2:]
    lines = []
    res = [analyse(r, lines) for r in argv]
    ok = len(res) == 2 and all(r["valid"] for r in res)
    lines.append("== verdicts (proposals)")
    if len(res) == 2:
        both = {r["module"]: r["J"] for r in res[1]["rows"]}
        d = [abs(r["J"] / both[r["module"]] - 1) for r in res[0]["rows"] if r["module"] in both]
        lines.append(f"   run-to-run difference of J per check: median {100 * median(d):.2f} %, p90 {100 * quantiles(d)[2]:.2f} % over {len(d)} files (noise floor)")
    lines.append(f"   E39-validity: {'both runs valid' if ok else 'NOT MET, no verdict below counts'}")
    lines.append(f"   E39-steps-beat-size: {rule_steps([r['lo'] for r in res])}" + ("" if all(r["hi"] >= GAP for r in res) else " (whole interval below 10 points in a run)"))
    lines.append(f"   E39-cpu-time-enough: {rule_cpu([r['cpu'] for r in res])}")
    print("\n".join(lines))
    if out_csv:
        with open(out_csv, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["module", "library", "characters", "E", "K", "declarations", "n"] + [f"{k}_run{i + 1}" for i in range(len(res)) for k in ("J_per_check", "cpu_s_per_check")])
            maps = [{r["module"]: r for r in x["rows"]} for x in res]
            for f in res[0]["rows"]:
                if all(f["module"] in m for m in maps):
                    w.writerow([f["module"], f["lib"], f["chars"], f["E"], f["K"], f["declarations"], f["n"]] + [f"{m[f['module']][k]:.6g}" for m in maps for k in ("J", "cpu_s")])
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
