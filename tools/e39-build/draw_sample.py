#!/usr/bin/env python3
"""Draws E39's random sample and freezes the copy counts:
  python3 -B draw_sample.py pilot.jsonl > ../../experiments/39-rattle-check-energy/files.json

150 of the usable modules whose elaboration + kernel time was at least 1 ms in the Mac pilot, in proportion to strata of
library x size tercile (largest remainders), seed 39. One draw; the seed was not tried against any outcome.
N = 900 ms / CPU ms per check in the container pilot, within [8, 750]: 2N copies are about 2.5-3 s on the lab.
"""
import collections
import json
import random
import sys

SEED, N, MIN_MS, ARM_MS = 39, 150, 1.0, 900.0
rows = [json.loads(x) for x in open(sys.argv[1], encoding="utf-8")]
pool = [r for r in rows if r.get("ok") and r["mac_ek_ms"] >= MIN_MS]
pool.sort(key=lambda r: (r["lib"], r["file"]))
cut = sorted(r["chars"] for r in pool)
lo, hi = cut[len(cut) // 3], cut[2 * len(cut) // 3]
strata = collections.defaultdict(list)
for r in pool:
    r["size_band"] = 0 if r["chars"] < lo else 1 if r["chars"] < hi else 2
    strata[r["lib"], r["size_band"]].append(r)
share = {k: N * len(v) / len(pool) for k, v in strata.items()}
take = {k: int(s) for k, s in share.items()}
for k in sorted(share, key=lambda k: (take[k] - share[k], k))[: N - sum(take.values())]:
    take[k] += 1
rng = random.Random(SEED)
picked = [r for k in sorted(strata) for r in rng.sample(strata[k], take[k])]
for r in picked:
    r["n"] = min(750, max(8, round(ARM_MS / r["container_cpu_ms"])))
keep = ("lib", "file", "module", "chars", "lines", "E", "K", "declarations", "size_band", "n")
json.dump({"seed": SEED, "min_pilot_ms": MIN_MS, "arm_ms_container": ARM_MS, "candidates": len(rows),
           "usable": sum(bool(r.get("ok")) for r in rows), "pool": len(pool),
           "taken": {f"{k[0]}/{k[1]}": take[k] for k in sorted(take)}, "files": [{k: r[k] for k in keep} for r in picked]},
          sys.stdout, indent=1, ensure_ascii=False)
