#!/usr/bin/env python3
"""Analyse an E35 run (35-rattle-build-energy-v2) from builds.jsonl, apply the pre-registered rules
(NOTEBOOK:2026-12-20-E35), and with --e34 RUN.. print the derived break-even counts against E34's run-time energy.
Stdlib only. Verdicts are proposals.

Usage: python3 -B scripts/analyze-35-rattle-build.py results/<e35_run> [--e34 results/<e34_run> ...]
"""
import importlib.util
import json
import statistics
import sys
from pathlib import Path

sys.dont_write_bytecode = True
LAB = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("run35", LAB / "experiments/35-rattle-build-energy-v2/run.py")
run35 = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(run35)
SPEC34 = importlib.util.spec_from_file_location("run34", LAB / "experiments/34-rattle-zlib-energy/run.py")
run34 = importlib.util.module_from_spec(SPEC34)
SPEC34.loader.exec_module(run34)


def fmt(x, nd=1):
    return "n/a" if x is None else f"{x:.{nd}f}"


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    e34 = argv[argv.index("--e34") + 1:] if "--e34" in argv else []
    runs = argv[:argv.index("--e34")] if "--e34" in argv else argv
    print("E35 analysis (proposals). Package domain; energy above idle = build energy - idle power x build time.\n")
    for run in runs:
        rep = Path(run) / "r001"
        s = json.loads((rep / "summary.json").read_text())
        if "error" in s:
            print(f"ERROR {rep}: {s['error']}")
            continue
        builds = [json.loads(l) for l in (rep / "builds.jsonl").read_text().splitlines() if l.strip()]
        pkg = s["package_domain"]
        k = s["knobs"]
        print(f"== {rep}  knobs: governor={k['governor']} epp={k['epp']} no_turbo={k['no_turbo']} smt={k['smt_active']} nproc={k['nproc']}")
        print(f"   warm-up: " + ", ".join(f"{m} rc={w['rc']} {fmt(w['wall_s'])} s" for m, w in s.get("warmup", {}).items()))
        print(f"   nonce roots ({len(s['nonce_roots'])}): {' '.join(s['nonce_roots'])}")
        print("   round mode kind         rc   wall_s  pkg_J    idle_W  above_idle_J  cpu_s  temp_C   sha256")
        for b in builds:
            iw = b["idle_J"][pkg] / b["idle_s"]
            print(f"   {b['round']:5d} {b['mode']:4s} {b['kind']:12s} {b['rc']:3d} {b['wall_s']:8.1f} {b['J'][pkg]:8.0f} {iw:7.2f} "
                  f"{b['above_idle_J']:12.0f} {b['cpu_s']:7.0f} {fmt(b.get('temp_c_start'), 0):>3s}-{fmt(b.get('temp_c_end'), 0):<3s} {(b['sha256'] or 'none')[:16]}")
        print("\n   medians by cell:")
        for kind in ("clean", "incremental"):
            for mode in "PU":
                rows = [b for b in builds if b["kind"] == kind and b["mode"] == mode and b["rc"] == 0]
                if rows:
                    print(f"   {kind:12s} {mode}: wall {fmt(statistics.median(b['wall_s'] for b in rows))} s, "
                          f"above idle {fmt(statistics.median(b['above_idle_J'] for b in rows), 0)} J, "
                          f"total {fmt(statistics.median(b['J'][pkg] for b in rows), 0)} J, cpu {fmt(statistics.median(b['cpu_s'] for b in rows), 0)} s (n={len(rows)})")
        print(f"\n   driver sha256 per mode (clean builds): {s['driver_sha256']}; deterministic={s['deterministic']}")
        print("\nRules (pre-registered NOTEBOOK:2026-12-20-E35, proposals):")
        valid = s["all_rc0"] and s["deterministic"]
        print(f"   E35-validity (build part): {'HELD' if valid else 'NOT HELD'} (all rc 0: {s['all_rc0']}, deterministic: {s['deterministic']}); "
              "check-run.py VALID is checked separately")
        for kind in ("clean", "incremental"):
            c = run35.compare(builds, kind, float(s["params"]["threshold"]))
            if "ratio_min" not in c:
                print(f"   E35-proof-cost-{kind}: provisional (n_P={c['n_P']}, n_U={c['n_U']})")
                continue
            v = "HELD" if c["held"] and valid else ("NOT HELD" if c["overlap"] else "provisional")
            print(f"   E35-proof-cost-{kind}: {v}; P/U above idle range {c['ratio_min']:.2f} – {c['ratio_max']:.2f} "
                  f"(P {[round(x) for x in c['P_J']]} J, U {[round(x) for x in c['U_J']]} J)")
        if e34:
            print("\nDerived (descriptive, not a rule): break-even E34 passes = (E_build_P - E_build_U) / (E_run_X - E_run_F), per kind")
            pooled, arms, ref = [], None, None
            for run in e34:
                for r in sorted(Path(run).glob("r[0-9][0-9][0-9]")):
                    s34 = json.loads((r / "summary.json").read_text())
                    p34 = s34["params"]
                    arms, ref, pkg34 = list(p34["arms"]), p34["ref"], s34["package_domain"]
                    for t in (json.loads(l) for l in (r / "trials.jsonl").read_text().splitlines() if l.strip()):
                        if not t["warmup"]:
                            pooled.append(dict(t, block=f"{r}:{t['block']}"))
            m = run34.summarize(pooled, pkg34, arms, "cd", ref, 200, 1)
            for kind in ("clean", "incremental"):
                c = run35.compare(builds, kind, 1.0)
                if "P_J" not in c:
                    continue
                extra = statistics.median(c["P_J"]) - statistics.median(c["U_J"])
                for task in "cd":
                    f_j = m[task][ref]["above_idle_J_median"]
                    for x in ("P", "Z", "M"):
                        if x not in arms:
                            continue
                        x_j = m[task][x]["above_idle_J_median"]
                        n = extra / (x_j - f_j) if x_j and f_j and x_j > f_j else None
                        print(f"   {kind:12s} task {task}: extra build {extra:.0f} J; {m[task][x]['name']} {x_j:.2f} J vs "
                              f"{m[task][ref]['name']} {f_j:.2f} J per pass -> break-even {fmt(n, 0) if n else 'never (F not lower)'} passes")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
