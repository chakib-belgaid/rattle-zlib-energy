#!/usr/bin/env python3
"""E39: is the CPU time of a check linear in the number of copies, at the counts the experiment uses?
  python3 -B linearity.py ANTT CORPUS.tar.xz PILOT.jsonl [FILES] [ROUNDS]     (root; tmpfs mounts; pins to CPU 2)
Prints, for files spread over the range of cost, CPU ms per copy between 0.5N, N, 1.5N and 2N copies (2N is about 2.4 s).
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

binary, corpus, pilot = sys.argv[1:4]
k = int(sys.argv[4]) if len(sys.argv) > 4 else 10
rounds = int(sys.argv[5]) if len(sys.argv) > 5 else 3
work = "/mnt/e39lin"
rows = sorted((json.loads(x) for x in open(pilot, encoding="utf-8")), key=lambda r: r["cpu_ms"])
rows = [r for r in rows if r["cpu_ms"] > 1]
rows = [rows[round(i * (len(rows) - 1) / (k - 1))] for i in range(k)]
os.makedirs(work, exist_ok=True)
subprocess.run(["mount", "-t", "tmpfs", "-o", "size=6G", "tmpfs", work], check=True)
with tarfile.open(corpus) as t:
    t.extractall(work, filter="data")
cache, logic = os.path.join(work, "cache"), os.path.join(work, "rattle/logic")
os.makedirs(cache)
subprocess.run(["mount", "-t", "tmpfs", "-o", "size=2G", "tmpfs", cache], check=True)
cl.install_holders(logic, rows, "A")
for lib in cl.LIBS:
    assert cl.antt(binary, ["check", "-j", "8", lib], cache, logic).returncode == 0, lib
subprocess.run(["mount", "-o", "remount,ro", cache], check=True)


def cpu(folder):
    env = {"PATH": "/usr/bin:/bin", "HOME": "/root", "ANTT_CACHE_DIR": cache}
    with open("/tmp/lin.out", "w") as out:
        p = subprocess.Popen(["taskset", "-c", "2", binary, "check", "-j", "1", folder], cwd=logic, env=env, stdout=out, stderr=subprocess.STDOUT)
        _, status, ru = os.wait4(p.pid, 0)
    assert status == 0, open("/tmp/lin.out").read()[-500:]
    return ru.ru_utime + ru.ru_stime, ru.ru_maxrss / 1024


for r in rows:
    n = min(1000, max(10, round(1200 / r["cpu_ms"])))
    counts = [max(1, round(n * f)) for f in (0.5, 1, 1.5, 2)]
    t = []
    for c in counts:
        base = cl.write_copies(os.path.join(logic, r["lib"]), r["file"], "A", c)
        got = [cpu(base) for _ in range(rounds)]
        t.append((statistics.median(g[0] for g in got), got[0][1]))
    slopes = [1000 * (t[i + 1][0] - t[i][0]) / (counts[i + 1] - counts[i]) for i in range(3)]
    print(f"{r['lib']}/{r['file']} pilot {r['cpu_ms']:.2f} ms N={n} active {t[1][0]:.2f}/{t[3][0]:.2f} s rss {t[3][1]:.0f} MB; ms per copy "
          + " ".join(f"{s:.3f}" for s in slopes) + f"; last/first {slopes[2] / slopes[0]:.3f}", flush=True)
out = open("/tmp/lin.out").read()
print("OUTPUT HEAD", out[:300].replace("\n", " | "))
print("OUTPUT TAIL", out[-700:].replace("\n", " | "))
