#!/usr/bin/env python3
"""E39 pilot (time only): CPU seconds per check of every usable module, by the N-versus-2N method, in a container.
  python3 -B pilot_slope.py ANTT CORPUS.tar.xz CANDIDATES.jsonl OUT.jsonl [N] [ROUNDS]
"""
import json
import os
import statistics
import subprocess
import sys
import tarfile

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../experiments/39-rattle-check-energy"))
import corpus_lib as cl  # noqa: E402

binary, corpus, cand, out = sys.argv[1:5]
n = int(sys.argv[5]) if len(sys.argv) > 5 else 8
rounds = int(sys.argv[6]) if len(sys.argv) > 6 else 3
work = "/mnt/e39"
rows = [r for r in map(json.loads, open(cand, encoding="utf-8")) if r.get("ok")]
os.makedirs(work, exist_ok=True)
subprocess.run(["mount", "-t", "tmpfs", "-o", "size=5G", "tmpfs", work], check=True)
with tarfile.open(corpus) as t:
    t.extractall(work, filter="data")
cache = os.path.join(work, "cache")
logic = os.path.join(work, "rattle/logic")
os.makedirs(cache)
subprocess.run(["mount", "-t", "tmpfs", "-o", "size=2G", "tmpfs", cache], check=True)
cl.install_holders(logic, rows)
for lib in cl.LIBS:
    assert cl.antt(binary, ["check", "-j", "8", lib], cache, logic).returncode == 0, lib
for r in rows:
    r["dirs"] = [cl.write_copies(os.path.join(logic, r["lib"]), r["file"], arm, k) for arm, k in (("A", n), ("B", 2 * n))]
subprocess.run(["mount", "-o", "remount,ro", cache], check=True)


def cpu(folder):
    env = {"PATH": "/usr/bin:/bin", "HOME": "/root", "ANTT_CACHE_DIR": cache}
    p = subprocess.Popen(["taskset", "-c", "2", binary, "check", "-j", "1", folder], cwd=logic, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _, status, ru = os.wait4(p.pid, 0)
    assert status == 0, folder
    return ru.ru_utime + ru.ru_stime


with open(out, "w") as fh:
    got = {r["module"]: [] for r in rows}
    load = []
    for _ in range(rounds):
        for r in rows:
            a, b = cpu(r["dirs"][0]), cpu(r["dirs"][1])
            got[r["module"]].append((b - a) / n)
            load.append(2 * a - b)
    for r in rows:
        r.pop("dirs")
        r["cpu_ms"] = 1000 * statistics.median(got[r["module"]])
        fh.write(json.dumps(r, ensure_ascii=False) + "\n")
print("files", len(rows), "load median ms %.0f" % (1000 * statistics.median(load)))
