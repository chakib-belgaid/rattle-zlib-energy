#!/usr/bin/env python3
"""Analyse E34 runs (34-rattle-zlib-energy): recompute every metric from trials.jsonl per run and pooled, and apply
the pre-registered rules (NOTEBOOK:2026-12-20-E34). Stdlib only. Verdicts are proposals.

Usage: python3 -B scripts/analyze-34-rattle-zlib.py results/<run_id> [results/<run_id> ...]
"""
import importlib.util
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
LAB = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("run34", LAB / "experiments/34-rattle-zlib-energy/run.py")
run34 = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(run34)

IDLE_CV_MAX = 0.03
EQ_BAND = (0.97, 1.03)
LESS, MORE = 1.05, 0.95
TASK_NAME = {"c": "compress L6", "d": "decompress"}


def load(run_dir):
    out = []
    for rep in sorted(Path(run_dir).glob("r[0-9][0-9][0-9]")):
        s = json.loads((rep / "summary.json").read_text())
        trials = [json.loads(l) for l in (rep / "trials.jsonl").read_text().splitlines() if l.strip()]
        out.append((rep, s, trials))
    return out


def fmt(x, nd=3):
    return "n/a" if x is None else f"{x:.{nd}f}"


def proof_label(ci):
    lo, hi = ci
    if hi < EQ_BAND[0] or lo > EQ_BAND[1]:
        return "DIFFERENT"
    if EQ_BAND[0] <= lo and hi <= EQ_BAND[1]:
        return "EQUIVALENT"
    return "provisional"


def cmp_label(ci):
    lo, hi = ci
    if lo > LESS:
        return "RATTLE LESS"
    if hi < MORE:
        return "RATTLE MORE"
    if lo <= 1.0 <= hi:
        return "NO DIFFERENCE"
    return "provisional"


def agree(labels):
    """A rule holds only if every run gives the same decisive label."""
    if labels and all(l == labels[0] for l in labels) and labels[0] != "provisional":
        return labels[0]
    return "provisional (" + ", ".join(labels) + ")"


def main(args):
    if not args:
        print(__doc__)
        return 2
    per_run, errors, pooled = [], [], []
    p = None
    for run in args:
        for rep, s, trials in load(run):
            p = s["params"]
            if "error" in s:
                errors.append(f"{rep}: {s['error']}")
                continue
            arms, tasks, ref = list(p["arms"]), list(p["tasks"]), p["ref"]
            m = run34.summarize(trials, s["package_domain"], arms, tasks, ref, int(p["n_boot"]), int(s["seed"]))
            per_run.append((rep, s, m))
            for t in trials:
                if not t["warmup"]:
                    pooled.append(dict(t, block=f"{rep}:{t['block']}"))
    print("E34 analysis (proposals). Package domain; equal work per trial; ratios are arm / ref (above idle).\n")
    for e in errors:
        print("ERROR", e)
    if not per_run:
        return 1
    arms, tasks, ref = list(p["arms"]), list(p["tasks"]), p["ref"]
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
                print(f"   {a} {r['name']:25s} n={r['n']:2d} active {fmt(r['active_s_median'])} s, calls {fmt(r['call_s_median'])} s, "
                      f"above idle {fmt(r['above_idle_J_median'])} J, out {r['out_bytes_median']} B, /{ref}: {ratio}, window/{ref} {fmt(r.get('ratio_to_ref_window'))}")
        print()
    pm = run34.summarize(pooled, per_run[0][1]["package_domain"], arms, tasks, ref, int(p["n_boot"]), int(p["seed"]))
    print(f"== pooled ({len(per_run)} runs)")
    for task in tasks:
        for a in arms:
            rr = pm[task][a].get("ratio_to_ref_above_idle")
            if rr:
                pts = [m[task][a]["ratio_to_ref_above_idle"]["point"] for _, _, m in per_run if "ratio_to_ref_above_idle" in m[task][a]]
                print(f"   {TASK_NAME.get(task, task):12s} {a}/{ref} {pm[task][a]['name']:25s} {fmt(rr['point'])} CI95 "
                      f"[{fmt(rr['ci95'][0])}, {fmt(rr['ci95'][1])}]; per-run points {fmt(min(pts))} – {fmt(max(pts))}")
    invalid = sum(m["n_invalid"] for _, _, m in per_run)
    idle_ok = all((m["idle_window_J_cv"] or 0) <= IDLE_CV_MAX for _, _, m in per_run)
    v_ok = not errors and invalid == 0 and len(per_run) >= 2
    print("\nRules (pre-registered NOTEBOOK:2026-12-20-E34, proposals):")
    print(f"   E34-validity: {'HELD' if v_ok else 'NOT HELD'} (runs={len(per_run)}, errors={len(errors)}, invalid trials={invalid}); "
          f"idle CV <= {IDLE_CV_MAX}: {'yes' if idle_ok else 'NO (every verdict stays provisional)'}")
    rules = [("E34-proof-runtime", "U", "F", proof_label), ("E34-proof-assembly", "V", "A", proof_label),
             ("E34-rattle-vs-rust", "Z", "F", cmp_label), ("E34-rattle-vs-rust (secondary, miniz)", "M", "F", cmp_label),
             ("E34-rattle-vs-python", "P", "F", cmp_label)]
    for name, a, b, label in rules:
        if a not in arms or b not in arms:
            print(f"   {name}: not run (arms {a}/{b} absent)")
            continue
        for task in tasks:
            labels = []
            for _, _, m in per_run:
                if b == ref:
                    rr = m[task][a].get("ratio_to_ref_above_idle")
                    ci = rr["ci95"] if rr else None
                else:  # V/A: recompute against A from the same trials
                    ci = None
                labels.append(label(ci) if ci else "provisional")
            details = []
            if b != ref:
                labels = []
                for rep, s, _ in per_run:
                    trials = [json.loads(l) for l in (rep / "trials.jsonl").read_text().splitlines() if l.strip()]
                    mm = run34.summarize(trials, s["package_domain"], arms, [task], b, int(p["n_boot"]), int(s["seed"]))
                    rr = mm[task][a].get("ratio_to_ref_above_idle")
                    labels.append(label(rr["ci95"]) if rr else "provisional")
                    if rr:
                        details.append(f"      ({rep.parent.name}: {a}/{b} = {fmt(rr['point'])} CI95 [{fmt(rr['ci95'][0])}, {fmt(rr['ci95'][1])}] -> {labels[-1]})")
                pm2 = run34.summarize(pooled, per_run[0][1]["package_domain"], arms, [task], b, int(p["n_boot"]), int(p["seed"]))
                rr = pm2[task][a].get("ratio_to_ref_above_idle")
                if rr:
                    details.append(f"      (pooled, descriptive: {a}/{b} = {fmt(rr['point'])} CI95 [{fmt(rr['ci95'][0])}, {fmt(rr['ci95'][1])}])")
            verdict = agree(labels) if (v_ok and idle_ok) else "provisional (validity or idle CV)"
            print(f"   {name} [{TASK_NAME.get(task, task)}]: {verdict}  (per run: {', '.join(labels)})")
            for line in details:
                print(line)
    print("\nunknown / scope: governor, EPP, turbo and SMT recorded not controlled; one CPU model; Silesia subset (Rattle tuned on it); "
          "Rust drivers without PGO; decompress inputs made by zlib 1.3 level 6.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
