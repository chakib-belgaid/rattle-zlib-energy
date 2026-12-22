#!/usr/bin/env python3
"""Analyse E36b runs (36b-rattle-zlib-robustness): recompute every metric from trials.jsonl per repeat and pooled,
verify cross-run parameter/knob/hash consistency, and apply pre-registered rules (NOTEBOOK:2026-12-21-E36b).
Stdlib only. Verdicts are proposals.

Usage: python3 -B scripts/analyze-36b-robustness.py results/<run_id> [results/<run_id> ...]
"""
import importlib.util
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
LAB = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("run36b", LAB / "experiments/36b-rattle-zlib-robustness/run.py")
run36b = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(run36b)

IDLE_CV_MAX = 0.03
EQ_BAND = (0.97, 1.03)
LESS, MORE = 1.05, 0.95
TASK_NAME = {"1": "compress L1", "6": "compress L6", "9": "compress L9", "d": "decompress"}


def load(run_dir):
    out = []
    for rep in sorted(Path(run_dir).glob("r[0-9][0-9][0-9]")):
        s = json.loads((rep / "summary.json").read_text())
        trials = [json.loads(l) for l in (rep / "trials.jsonl").read_text().splitlines() if l.strip()]
        out.append((rep, s, trials))
    return out


def fmt(x, nd=3):
    return "n/a" if x is None else f"{x:.{nd}f}"


def cmp_label(ci):
    lo, hi = ci
    if lo > LESS:
        return "RATTLE LESS"
    if hi < MORE:
        return "RATTLE MORE"
    if lo <= 1.0 <= hi:
        return "NO DIFFERENCE"
    return "provisional"


def band_label(ci, low_name, high_name):
    lo, hi = ci
    if hi < EQ_BAND[0]:
        return low_name
    if lo > EQ_BAND[1]:
        return high_name
    if EQ_BAND[0] <= lo and hi <= EQ_BAND[1]:
        return "EQUIVALENT"
    return "provisional"


def agree(labels):
    if labels and all(l == labels[0] for l in labels) and labels[0] != "provisional":
        return labels[0]
    return "provisional (" + ", ".join(labels) + ")"


def check_consistency(per_run):
    """Verify every pooled repeat shares identical params (except seed), knobs, package_domain, and sha256."""
    issues = []
    if len(per_run) < 2:
        return issues
    _, s0, _ = per_run[0]
    p0 = {k: v for k, v in s0["params"].items() if k != "seed"}
    for rep, s, _ in per_run[1:]:
        p = {k: v for k, v in s["params"].items() if k != "seed"}
        if p != p0:
            issues.append(f"{rep}: params mismatch vs {per_run[0][0]}")
        if s.get("knobs") != s0.get("knobs"):
            issues.append(f"{rep}: knobs mismatch vs {per_run[0][0]}")
        if s.get("sha256") != s0.get("sha256"):
            issues.append(f"{rep}: sha256 mismatch vs {per_run[0][0]}")
        if s.get("package_domain") != s0.get("package_domain"):
            issues.append(f"{rep}: package_domain mismatch vs {per_run[0][0]}")
    return issues


def main(args):
    if not args:
        print(__doc__)
        return 2
    per_run, errors, pooled = [], [], []
    for run in args:
        for rep, s, trials in load(run):
            if "error" in s:
                errors.append(f"{rep}: {s['error']}")
                continue
            p = s["params"]
            arms, tasks, ref = list(p["arms"]), list(p["tasks"]), p["ref"]
            m = run36b.summarize(trials, s["package_domain"], arms, tasks, ref, int(p["n_boot"]), int(s["seed"]))
            per_run.append((rep, s, m))
            for t in trials:
                if not t["warmup"]:
                    pooled.append(dict(t, block=f"{rep}:{t['block']}"))
    print("E36b analysis (proposals). Package domain; non-Silesia corpus; ratios are arm / ref (above idle).\n")
    for e in errors:
        print("ERROR", e)
    if not per_run:
        return 1
    consistency_issues = check_consistency(per_run)
    for c in consistency_issues:
        print("CONSISTENCY ERROR", c)
    p0 = per_run[0][1]["params"]
    arms, tasks, ref = list(p0["arms"]), list(p0["tasks"]), p0["ref"]
    for rep, s, m in per_run:
        k = s["knobs"]
        print(f"== {rep}")
        print(f"   knobs: governor={k['governor']} epp={k['epp']} no_turbo={k['no_turbo']} smt={k['smt_active']} "
              f"python={k['python']} zlib={k.get('zlib')} max_khz={k.get('max_khz')} cpu={k['cpu_model']}")
        print(f"   trials={m['n_trials']} invalid={m['n_invalid']} warmup_active_s_max={fmt(s.get('warmup_active_s_max'), 2)} "
              f"end_temp={s.get('end_temp_c')} C; idle window median {fmt(m['idle_window_J_median'])} J, CV {fmt(m['idle_window_J_cv'], 4)}")
        for task in tasks:
            print(f"   -- {TASK_NAME.get(task, task)}")
            for a in arms:
                r = m[task][a]
                rr = r.get("ratio_to_ref_above_idle")
                ratio = f"{fmt(rr['point'])} CI95 [{fmt(rr['ci95'][0])}, {fmt(rr['ci95'][1])}]" if rr else "(ref)"
                print(f"   {a} {r['name']:18s} n={r['n']:2d} act {fmt(r['active_s_median'])}s call {fmt(r['call_s_median'])}s "
                      f"above {fmt(r['above_idle_J_median'])}J ({fmt(r['above_idle_W_active'], 1)}W) out {r['out_bytes_median']}B /{ref}: {ratio}")
        print()
    pm = run36b.summarize(pooled, per_run[0][1]["package_domain"], arms, tasks, ref, int(p0["n_boot"]), int(p0["seed"]))
    print(f"== pooled ({len(per_run)} repeats)")
    for task in tasks:
        for a in arms:
            rr = pm[task][a].get("ratio_to_ref_above_idle")
            if rr:
                pts = [m[task][a]["ratio_to_ref_above_idle"]["point"] for _, _, m in per_run if "ratio_to_ref_above_idle" in m[task][a]]
                print(f"   {TASK_NAME.get(task, task):12s} {a}/{ref} {pm[task][a]['name']:18s} {fmt(rr['point'])} CI95 "
                      f"[{fmt(rr['ci95'][0])}, {fmt(rr['ci95'][1])}]; per-repeat {fmt(min(pts))} – {fmt(max(pts))}")
    invalid = sum(m["n_invalid"] for _, _, m in per_run)
    idle_ok = all((m["idle_window_J_cv"] or 0) <= IDLE_CV_MAX for _, _, m in per_run)
    v_ok = not errors and not consistency_issues and invalid == 0 and len(per_run) >= 2
    print("\nRules (pre-registered NOTEBOOK:2026-12-21-E36b, proposals):")
    print(f"   E36b-validity: {'HELD' if v_ok else 'NOT HELD'} (repeats={len(per_run)}, errors={len(errors)}, "
          f"consistency_issues={len(consistency_issues)}, invalid={invalid}); "
          f"idle CV <= {IDLE_CV_MAX}: {'yes' if idle_ok else 'NO (every verdict stays provisional)'}")
    rules = [
        ("E36b-rattle-vs-zlib-rs-pgo", "G", "F", cmp_label),
        ("E36b-rattle-vs-zlib-rs", "Z", "F", cmp_label),
        ("E36b-rattle-vs-python", "P", "F", cmp_label),
        ("E36b-pgo-effect", "G", "Z", lambda ci: band_label(ci, "PGO LESS", "PGO MORE")),
        ("E36b-assembly-vs-faster", "A", "F", lambda ci: band_label(ci, "ASSEMBLY LESS", "ASSEMBLY MORE")),
    ]
    for name, a, b, label_fn in rules:
        if a not in arms or b not in arms:
            print(f"   {name}: not run (arms {a}/{b} absent)")
            continue
        for task in tasks:
            labels, details = [], []
            for rep, s, m in per_run:
                if b == ref:
                    rr = m[task][a].get("ratio_to_ref_above_idle")
                else:
                    trials = [json.loads(l) for l in (rep / "trials.jsonl").read_text().splitlines() if l.strip()]
                    mm = run36b.summarize(trials, s["package_domain"], arms, [task], b, int(p0["n_boot"]), int(s["seed"]))
                    rr = mm[task][a].get("ratio_to_ref_above_idle")
                lbl = label_fn(rr["ci95"]) if rr else "provisional"
                labels.append(lbl)
                if b != ref and rr:
                    details.append(f"      ({rep}: {a}/{b} = {fmt(rr['point'])} CI95 [{fmt(rr['ci95'][0])}, {fmt(rr['ci95'][1])}] -> {lbl})")
            if b != ref:
                pm2 = run36b.summarize(pooled, per_run[0][1]["package_domain"], arms, [task], b, int(p0["n_boot"]), int(p0["seed"]))
                rr = pm2[task][a].get("ratio_to_ref_above_idle")
                if rr:
                    details.append(f"      (pooled, descriptive: {a}/{b} = {fmt(rr['point'])} CI95 [{fmt(rr['ci95'][0])}, {fmt(rr['ci95'][1])}])")
            verdict = agree(labels) if (v_ok and idle_ok) else "provisional (validity or idle CV)"
            print(f"   {name} [{TASK_NAME.get(task, task)}]: {verdict}  (per repeat: {', '.join(labels)})")
            for line in details:
                print(line)
    print("\nunknown / scope: governor, EPP, turbo, SMT recorded not controlled; one CPU model (i7-11700F); "
          "PGO trained on Silesia (zero test overlap); decompress streams made by zlib 1.3 L6 with stdout=/dev/null.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
