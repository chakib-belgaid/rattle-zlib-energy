#!/usr/bin/env python3
"""39-rattle-check-energy: package joules per check of 150 AnTT proof files, from N versus 2N copies of a file checked by
one pinned process inside equally long windows (corpus_lib.py says how the copies are made). Stdlib only.

Everything lives in a tmpfs in a private mount namespace, so nothing stays on the lab when the process ends. The antt
cache is filled once with the imports and then mounted read-only, so no trial can make a later one cheaper.
Writes only under $WATTCH_OUT.
"""
import hashlib
import json
import lzma
import os
import platform
import random
import re
import signal
import statistics
import subprocess
import sys
import tarfile
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import corpus_lib as cl  # noqa: E402

POWERCAP = os.environ.get("WATTCH_POWERCAP_ROOT", "/sys/class/powercap")
WORK = "/mnt"
EVENTS = {"task-clock": "task_clock_ms", "cycles": "cycles", "instructions": "instructions", "cache-misses": "cache_misses"}
ADMITTED = re.compile(r"(\d+) declaration\(s\) admitted, (\d+) not, in")


# ---------- pure functions (unit-tested off-hardware) ----------

def delta_uj(before, after, max_range):
    return after - before if after >= before else after + max_range + 1 - before


def plan_windows(n_files, blocks, idle_every, seed):
    """[(block, file index or None, arm)]: per block all files in random order, the two arms of a file back to back; the
    arm order of a file is random in block 0 and flips in each next block; an idle window before every idle_every-th pair."""
    rng = random.Random(seed)
    first = [rng.random() < 0.5 for _ in range(n_files)]
    plan = []
    for b in range(blocks):
        order = list(range(n_files))
        rng.shuffle(order)
        for k, i in enumerate(order):
            if k % idle_every == 0:
                plan.append((b, None, "I"))
            plan += [(b, i, arm) for arm in ("AB" if first[i] ^ (b % 2 == 1) else "BA")]
    return plan


def parse_perf(text):
    """perf stat -x, lines -> {name: value}; an event that was not counted is left out."""
    out = {}
    for line in text.splitlines():
        parts = line.split(",")
        if len(parts) > 2 and parts[2].split(":")[0] in EVENTS:
            try:
                out[EVENTS[parts[2].split(":")[0]]] = float(parts[0])
            except ValueError:
                pass
    return out


def admitted(text):
    """Declarations admitted, from the last summary line of antt check; None if a declaration was refused or no line."""
    m = ADMITTED.findall(text)
    return int(m[-1][0]) if m and m[-1][1] == "0" else None


def check_pair(a, b, f):
    """The work of a pair: arm B admitted N x the file's declarations more than arm A."""
    return None not in (a["admitted"], b["admitted"]) and b["admitted"] - a["admitted"] == f["n"] * f["declarations"]


# ---------- hardware access ----------

def read_text(path, default=None):
    try:
        with open(path) as fh:
            return fh.read().strip()
    except OSError:
        return default


def rapl_domains(root):
    doms = {}
    for d in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        p = os.path.join(root, d)
        name, maxr = read_text(os.path.join(p, "name")), read_text(os.path.join(p, "max_energy_range_uj"))
        if d.startswith("intel-rapl:") and name and maxr and read_text(os.path.join(p, "energy_uj")):
            doms[f"{name}@{d}"] = (os.path.join(p, "energy_uj"), int(maxr))
    return doms


def read_energy(doms):
    out = {}
    for k, (path, _) in doms.items():
        with open(path) as fh:
            out[k] = int(fh.read())
    return out


def max_temp_c():
    best, base = None, "/sys/class/hwmon"
    for h in os.listdir(base) if os.path.isdir(base) else []:
        if read_text(os.path.join(base, h, "name")) == "coretemp":
            for f in os.listdir(os.path.join(base, h)):
                v = read_text(os.path.join(base, h, f)) if re.fullmatch(r"temp\d+_input", f) else None
                if v and v.isdigit():
                    best = max(best or 0, int(v) / 1000)
    return best


def cpu_ticks(cpu):
    """(busy, total) ticks of one logical CPU."""
    for line in (read_text("/proc/stat", "") or "").splitlines():
        if line.startswith(f"cpu{cpu} "):
            v = [int(x) for x in line.split()[1:9]]
            return sum(v) - v[3] - v[4], sum(v)
    return None


def sibling_of(cpu):
    sibs = read_text(f"/sys/devices/system/cpu/cpu{cpu}/topology/thread_siblings_list", "") or ""
    other = [int(x) for x in re.findall(r"\d+", sibs) if int(x) != cpu]
    return other[0] if other and "-" not in sibs else None


def knobs(cpu):
    c = f"/sys/devices/system/cpu/cpu{cpu}/cpufreq"
    return {"governor": read_text(f"{c}/scaling_governor"), "epp": read_text(f"{c}/energy_performance_preference"),
            "max_khz": read_text(f"{c}/cpuinfo_max_freq"), "no_turbo": read_text("/sys/devices/system/cpu/intel_pstate/no_turbo"),
            "smt_active": read_text("/sys/devices/system/cpu/smt/active"), "sibling": sibling_of(cpu), "kernel": platform.release(),
            "python": platform.python_version(),
            "cpu_model": next((x.split(":", 1)[1].strip() for x in (read_text("/proc/cpuinfo", "") or "").splitlines() if x.startswith("model name")), None)}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------- run ----------

class Bench:
    def __init__(self, p, files, doms):
        self.p, self.files, self.doms = p, files, doms
        self.cpu, self.window_s = int(p["cpu"]), float(p["window_s"])
        self.sibling = sibling_of(self.cpu)
        self.antt = os.path.join(WORK, "antt-bin")  # the corpus has a folder antt/
        self.cache = os.path.join(WORK, "cache")
        self.logic = os.path.join(WORK, "rattle/logic")
        self.folders = {}

    def prepare(self):
        """Unpacks, fills the cache with the imports, writes the copies, and checks through antt's report that every copy is
        elaborated afresh with the original's steps. Returns the list of problems."""
        os.unshare(os.CLONE_NEWNS)
        subprocess.run(["mount", "--make-rprivate", "/"], check=True)
        subprocess.run(["mount", "-t", "tmpfs", "-o", "size=8G,mode=755", "tmpfs", WORK], check=True)
        os.mkdir(self.cache)
        subprocess.run(["mount", "-t", "tmpfs", "-o", "size=2G", "tmpfs", self.cache], check=True)
        src = os.path.join(HERE, self.p["antt"])
        with (lzma.open(src) if src.endswith(".xz") else open(src, "rb")) as i, open(self.antt, "wb") as o:
            o.write(i.read())
        os.chmod(self.antt, 0o755)
        if self.p["antt_sha256"] and sha256(self.antt) != self.p["antt_sha256"]:
            return ["antt: wrong sha256"]
        with tarfile.open(os.path.join(HERE, "corpus.tar.xz")) as t:
            t.extractall(WORK, filter="data")
        cl.install_holders(self.logic, self.files)
        for lib in cl.LIBS:
            r = cl.antt(self.antt, ["check", "-j", "8", lib], self.cache, self.logic)
            if r.returncode != 0:
                return [f"{lib}: rc {r.returncode} {r.stderr[-300:]}"]
        for i, f in enumerate(self.files):
            for arm, n in (("A", f["n"]), ("B", 2 * f["n"])):
                self.folders[i, arm] = cl.write_copies(os.path.join(self.logic, f["lib"]), f["file"], arm, n)
        subprocess.run(["mount", "-o", "remount,ro", self.cache], check=True)
        problems = []
        for (i, arm), folder in self.folders.items():
            f, n = self.files[i], self.files[i]["n"] * (1 if arm == "A" else 2)
            r = cl.antt(self.antt, ["report", "-j", "8", folder], self.cache, self.logic)
            s = cl.summarize_report(json.loads(r.stdout), cl.holder(os.path.basename(f["file"])[:-5], arm)) if r.stdout.strip() else {"stderr": r.stderr[-300:]}
            if s != {"verdict": "accepted", "copies": n, "fresh": n, "steps": [(f["E"], f["K"])], "declarations": [f["declarations"]]}:
                problems.append(f"{f['module']} {arm}: {s}")
        return problems

    def window(self, block, i, arm):
        rec = {"block": block, "file": i, "arm": arm, "exit_code": None, "active_s": 0.0, "admitted": None}
        out, stat = os.path.join(WORK, "out.txt"), os.path.join(WORK, "perf.txt")
        argv = ["taskset", "-c", str(self.cpu), self.antt, "check", "-j", "1", self.folders.get((i, arm), "")]
        if self.p["perf"]:
            argv = ["perf", "stat", "-x", ",", "-o", stat, "-e", ",".join(EVENTS), "--"] + argv
        env = {"PATH": "/usr/bin:/bin", "HOME": "/root", "LC_ALL": "C.UTF-8", "ANTT_CACHE_DIR": self.cache}
        sib0 = cpu_ticks(self.sibling) if self.sibling is not None else None
        t0, e0 = time.monotonic(), read_energy(self.doms)
        t1, e1, ru = t0, e0, None
        if arm != "I":
            with open(out, "wb") as fh:
                proc = subprocess.Popen(argv, cwd=self.logic, env=env, stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT, start_new_session=True)
                signal.signal(signal.SIGALRM, lambda *_: os.killpg(proc.pid, signal.SIGKILL))
                signal.alarm(int(3 * self.window_s) + 1)
                _, status, ru = os.wait4(proc.pid, 0)
                signal.alarm(0)
                proc.returncode = rec["exit_code"] = os.waitstatus_to_exitcode(status)
            t1, e1 = time.monotonic(), read_energy(self.doms)
            rec["active_s"] = t1 - t0
        left = self.window_s - (time.monotonic() - t0)
        if left > 0:
            time.sleep(left)
        t2, e2 = time.monotonic(), read_energy(self.doms)
        sib1 = cpu_ticks(self.sibling) if self.sibling is not None else None
        rec.update(window_s=t2 - t0, overrun=left <= 0, temp_c=max_temp_c(),
                   sibling_busy=(sib1[0] - sib0[0]) / max(1, sib1[1] - sib0[1]) if sib0 and sib1 else None,
                   active_uj={k: delta_uj(e0[k], e1[k], self.doms[k][1]) for k in self.doms},
                   window_uj={k: delta_uj(e0[k], e2[k], self.doms[k][1]) for k in self.doms})
        if arm != "I":
            text = read_text(out, "") or ""
            rec["admitted"] = admitted(text)
            rec["ru_cpu_s"] = ru.ru_utime + ru.ru_stime
            perf = parse_perf(read_text(stat, "") or "") if self.p["perf"] else {}
            rec.update({k: perf.get(k) for k in EVENTS.values()})
            rec["cpu_s"] = perf["task_clock_ms"] / 1000 if "task_clock_ms" in perf else rec["ru_cpu_s"]
            if rec["exit_code"] != 0 or rec["admitted"] is None:
                rec["output_tail"] = text[-400:]
            time.sleep(float(self.p["settle_s"]))
        rec["valid"] = not rec["overrun"] and (arm == "I" or (rec["exit_code"] == 0 and rec["admitted"] is not None and (not self.p["perf"] or rec["cycles"] is not None)))
        return rec


def main():
    out_dir = os.environ.get("WATTCH_OUT", os.path.join(HERE, "out"))
    os.makedirs(out_dir, exist_ok=True)
    p = json.loads(os.environ.get("WATTCH_PARAMS", "{}"))
    seed = int(p["seed"]) * 100 + int(os.environ.get("WATTCH_REPEAT", "1"))
    with open(os.path.join(HERE, "files.json"), encoding="utf-8") as fh:
        files = json.load(fh)["files"]
    if int(p.get("max_files", 0)):  # dry runs and tests only
        files = files[::max(1, len(files) // int(p["max_files"]))][:int(p["max_files"])]
    doms = rapl_domains(POWERCAP)
    pkg = next((k for k in doms if k.startswith("package-0@")), None)
    summary = {"experiment": "39-rattle-check-energy", "seed": seed, "params": p, "knobs": knobs(int(p["cpu"])), "domains": sorted(doms), "package_domain": pkg,
               "files": files, "copies_checked": False,
               "sha256": {n: sha256(os.path.join(HERE, n)) for n in ("run.py", "corpus_lib.py", "files.json", "corpus.tar.xz", p["antt"])}}

    def finish(rc):
        with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as fh:
            json.dump(summary, fh, indent=1, ensure_ascii=False)
        return rc

    if pkg is None:
        summary["error"] = f"no package-0 RAPL domain under {POWERCAP}"
        return finish(2)
    bench = Bench(p, files, doms)
    t0 = time.monotonic()
    problems = bench.prepare()
    summary["prepare_s"] = time.monotonic() - t0
    if problems:
        summary["error"], summary["problems"] = f"{len(problems)} problems while preparing", problems[:50]
        return finish(3)
    summary["copies_checked"] = True
    os.sched_setaffinity(0, {int(p["housekeeping_cpu"])})
    time.sleep(float(p["quiet_s"]))
    summary["warmup"] = [bench.window(-1, 0, arm) for arm in "AB"]
    plan = plan_windows(len(files), int(p["blocks"]), int(p["idle_every"]), seed)
    trials, prev = [], None
    with open(os.path.join(out_dir, "trials.jsonl"), "w") as fh:
        for k, (block, i, arm) in enumerate(plan):
            rec = dict(bench.window(block, i, arm), slot=k)
            trials.append(rec)
            if prev and arm != "I" and prev["file"] == i and prev["block"] == block:
                a, b = (prev, rec) if arm == "B" else (rec, prev)
                if not check_pair(a, b, files[i]):
                    a["valid"] = b["valid"] = False
                    a["work_mismatch"] = b["work_mismatch"] = True
            prev = rec if arm != "I" else None
            if k % 50 == 0:
                print(f"[{k}/{len(plan)}] block {block} active {rec['active_s']:.2f} s, invalid so far {sum(not t['valid'] for t in trials)}", file=sys.stderr, flush=True)
        for rec in trials:
            fh.write(json.dumps(rec) + "\n")
    work = [t for t in trials if t["arm"] != "I"]
    idle = [t["window_uj"][pkg] / 1e6 / t["window_s"] for t in trials if t["arm"] == "I" and t["valid"]]
    summary.update(end_temp_c=max_temp_c(), windows=len(work), windows_invalid=sum(not t["valid"] for t in work),
                   idle_w_median=statistics.median(idle) if idle else None, active_s_max=max(t["active_s"] for t in work),
                   proposal_note="Rules of NOTEBOOK:2026-12-24-E39 are applied by scripts/analyze-39-check-energy.py.")
    return finish(0)


if __name__ == "__main__":
    sys.exit(main())
