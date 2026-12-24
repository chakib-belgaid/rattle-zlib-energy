#!/usr/bin/env python3
"""E39 pilot, time only: held-out error of each predictor on both pilots, for every usable module and for the drawn sample.
  python3 -B pilot_gap.py pilot.jsonl ../../experiments/39-rattle-check-energy/files.json
Uses the functions of scripts/analyze_e39.py, so pilot and result have one definition."""
import importlib.util
import json
import os
import sys

sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("a39", os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../scripts/analyze_e39.py"))
a39 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a39)
rows = [r for r in map(json.loads, open(sys.argv[1], encoding="utf-8")) if r.get("ok")]
want = {(f["lib"], f["file"]) for f in json.load(open(sys.argv[2], encoding="utf-8"))["files"]}
for label, part in (("all usable", rows), ("drawn", [r for r in rows if (r["lib"], r["file"]) in want])):
    for t in ("mac_ek_ms", "container_cpu_ms"):
        part_t = [r for r in part if r[t] and r[t] > 0]
        err = {n: a39.loo_errors(part_t, f, t) for n, f in a39.PREDICTORS.items()}
        gap, lo, hi = a39.gap_ci(err["size"], err["steps"], 4000, 39)
        print(f"{label:10s} {t:16s} n={len(part_t):3d} median held-out error % " + "  ".join(f"{n} {100 * a39.median(e):.1f}" for n, e in err.items())
              + f"  | size - steps {100 * gap:.1f} points, CI95 [{100 * lo:.1f}, {100 * hi:.1f}]")
