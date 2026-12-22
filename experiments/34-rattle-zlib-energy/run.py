#!/usr/bin/env python3
"""34-rattle-zlib-energy: run-time package energy of zlib compress (level 6) and decompress, for Rattle's verified
codec built with proof checking on and off, two Rust codecs and CPython's zlib module.

Every trial is a fresh driver process (interface of anthropics/rattle examples/zlib/benchmark: DRIVER TASK LEVEL
[SIZE FILE]..) pinned to one CPU, owning a fixed window of `window_s`; energy is read at window start, process exit
and window end. A block holds one idle window and every (arm, task) trial once, in a seeded random order. Outputs
go to /dev/shm and are checked after the window closes, so checking costs no window energy.
Stdlib only. Writes only under $WATTCH_OUT (and a scratch folder in /dev/shm, removed at the end).
"""
import hashlib
import json
import os
import platform
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import zipfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
POWERCAP = os.environ.get("WATTCH_POWERCAP_ROOT", "/sys/class/powercap")
ARMS = {
    "P": "python-zlib", "Z": "zlib-rs", "M": "miniz_oxide",
    "F": "rattle-faster", "U": "rattle-faster-unproved",
    "A": "rattle-assembly", "V": "rattle-assembly-unproved",
}
DRIVER = {"Z": "zlib-rs", "M": "miniz_oxide", "F": "rattle-faster", "U": "rattle-faster-unproved",
          "A": "rattle-assembly", "V": "rattle-assembly-unproved"}
TASKS = {"c": "compress-zlib", "d": "decompress-zlib"}


# ---------- pure functions (unit-tested off-hardware) ----------

def delta_uj(before, after, max_range):
    """Energy counter difference with one wraparound allowed."""
    if after >= before:
        return after - before
    return after + max_range + 1 - before


def plan_blocks(n_blocks, arms, tasks, seed):
    """Per block: every arm x task once in random order, with the idle window 'I' at a random slot."""
    rng = random.Random(seed)
    plan = []
    for b in range(n_blocks):
        order = [a + t for a in arms for t in tasks]
        rng.shuffle(order)
        order.insert(rng.randrange(len(order) + 1), "I")
        plan.append({"block": b, "order": order})
    return plan


def parse_driver_stderr(text):
    """Lines '<ns> <bytes>' -> list of (ns, bytes); other lines are ignored."""
    out = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            out.append((int(parts[0]), int(parts[1])))
    return out


def check_compress(output, sizes, originals):
    """Each consecutive stream of `sizes` must decode (zlib) to the matching original."""
    if len(sizes) != len(originals) or sum(sizes) != len(output):
        return False
    o = 0
    for n, ref in zip(sizes, originals):
        try:
            if zlib.decompress(output[o:o + n]) != ref:
                return False
        except zlib.error:
            return False
        o += n
    return True


def block_bootstrap_ratio(blocks, n_boot, seed):
    """blocks: list of (arm_above_J_list, ref_above_J_list). Ratio of medians arm/ref, resampling whole blocks."""
    def ratio(sample):
        a = [x for blk in sample for x in blk[0]]
        b = [x for blk in sample for x in blk[1]]
        mb = statistics.median(b)
        return statistics.median(a) / mb if mb > 0 else float("inf")

    point = ratio(blocks)
    rng = random.Random(seed)
    boots = sorted(ratio([rng.choice(blocks) for _ in blocks]) for _ in range(n_boot))
    return point, boots[int(0.025 * (n_boot - 1))], boots[int(0.975 * (n_boot - 1))]


def summarize(trials, domain, arms, tasks, ref, n_boot, seed):
    """Per task: median above-idle energy per arm, and each arm's ratio to `ref` with a block-bootstrap CI."""
    meas = [t for t in trials if not t["warmup"]]
    out = {"domain": domain, "n_trials": len(meas), "n_invalid": sum(1 for t in meas if not t["valid"])}
    by_block = {}
    for t in meas:
        by_block.setdefault(t["block"], []).append(t)
    idle_j = {}
    for b, ts in by_block.items():
        idle = [t for t in ts if t["arm"] == "I"]
        if idle:
            idle_j[b] = idle[0]["window_uj"][domain] / 1e6
    vals = list(idle_j.values())
    out["idle_window_J_median"] = statistics.median(vals) if vals else None
    out["idle_window_J_cv"] = (statistics.pstdev(vals) / statistics.mean(vals)) if len(vals) > 1 and statistics.mean(vals) > 0 else None
    med = lambda xs: statistics.median(xs) if xs else None
    for task in tasks:
        res = {}
        above = {a: {} for a in arms}
        for a in arms:
            rows = [t for t in meas if t["arm"] == a and t["task"] == task and t["valid"] and t["block"] in idle_j]
            for t in rows:
                above[a].setdefault(t["block"], []).append(t["window_uj"][domain] / 1e6 - idle_j[t["block"]])
            res[a] = {
                "name": ARMS[a], "n": len(rows),
                "above_idle_J_median": med([x for v in above[a].values() for x in v]),
                "window_J_median": med([t["window_uj"][domain] / 1e6 for t in rows]),
                "active_J_median": med([t["active_uj"][domain] / 1e6 for t in rows]),
                "active_s_median": med([t["active_s"] for t in rows]),
                "call_s_median": med([t["call_ns"] / 1e9 for t in rows if t.get("call_ns") is not None]),
                "out_bytes_median": med([t["out_bytes"] for t in rows if t.get("out_bytes") is not None]),
            }
        if ref in arms:
            for a in arms:
                if a == ref:
                    continue
                pairs = [(above[a][b], above[ref][b]) for b in sorted(idle_j) if above[a].get(b) and above[ref].get(b)]
                if pairs:
                    r, lo, hi = block_bootstrap_ratio(pairs, n_boot, seed)
                    res[a]["ratio_to_ref_above_idle"] = {"ref": ref, "point": r, "ci95": [lo, hi], "n_blocks": len(pairs)}
                    wr = res[ref]["window_J_median"]
                    res[a]["ratio_to_ref_window"] = res[a]["window_J_median"] / wr if wr else None
        out[task] = res
    return out


# ---------- hardware access ----------

def rapl_domains(root):
    doms = {}
    if not os.path.isdir(root):
        return doms
    for d in sorted(os.listdir(root)):
        if not d.startswith("intel-rapl:"):
            continue
        p = os.path.join(root, d)
        try:
            name = open(os.path.join(p, "name")).read().strip()
            maxr = int(open(os.path.join(p, "max_energy_range_uj")).read())
            open(os.path.join(p, "energy_uj")).read()
        except OSError:
            continue
        doms[f"{name}@{d}"] = (os.path.join(p, "energy_uj"), maxr)
    return doms


def read_energy(doms):
    return {k: int(open(path).read()) for k, (path, _) in doms.items()}


def energy_delta(doms, a, b):
    return {k: delta_uj(a[k], b[k], doms[k][1]) for k in doms}


def read_text(path, default=None):
    try:
        return open(path).read().strip()
    except OSError:
        return default


def max_temp_c():
    best = None
    base = "/sys/class/hwmon"
    if os.path.isdir(base):
        for h in os.listdir(base):
            if read_text(os.path.join(base, h, "name")) != "coretemp":
                continue
            for f in os.listdir(os.path.join(base, h)):
                if f.startswith("temp") and f.endswith("_input"):
                    v = read_text(os.path.join(base, h, f))
                    if v and v.isdigit():
                        best = max(best or 0, int(v) / 1000)
    return best


def knobs(cpu):
    c = f"/sys/devices/system/cpu/cpu{cpu}/cpufreq"
    return {
        "governor": read_text(f"{c}/scaling_governor"),
        "epp": read_text(f"{c}/energy_performance_preference"),
        "max_khz": read_text(f"{c}/cpuinfo_max_freq"),
        "no_turbo": read_text("/sys/devices/system/cpu/intel_pstate/no_turbo"),
        "smt_active": read_text("/sys/devices/system/cpu/smt/active"),
        "kernel": platform.release(),
        "python": platform.python_version(),
        "zlib": [zlib.ZLIB_VERSION, zlib.ZLIB_RUNTIME_VERSION],
        "cpu_model": next((l.split(":", 1)[1].strip() for l in (read_text("/proc/cpuinfo", "") or "").splitlines() if l.startswith("model name")), None),
    }


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def unpack_corpus(corpus, dest):
    """Unzips every corpus/*.zip into dest (plain files are used as they are), checks corpus/SHA256SUMS if present.
    Returns (sorted file paths, names whose sha256 differs)."""
    os.makedirs(dest, exist_ok=True)
    files = []
    for n in sorted(os.listdir(corpus)):
        path = os.path.join(corpus, n)
        if n.startswith(".") or n == "SHA256SUMS":
            continue
        if n.endswith(".zip"):
            with zipfile.ZipFile(path) as zf:
                for member in zf.namelist():
                    if member.endswith("/"):
                        continue
                    target = os.path.join(dest, os.path.basename(member))
                    with zf.open(member) as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    files.append(target)
        else:
            files.append(path)
    files.sort(key=os.path.basename)
    bad = []
    sums = os.path.join(corpus, "SHA256SUMS")
    if os.path.exists(sums):
        want = dict(reversed(line.split()) for line in open(sums) if line.strip())
        have = {os.path.basename(f): sha256_file(f) for f in files}
        bad = sorted(n for n in set(want) | set(have) if want.get(n) != have.get(n))
    return files, bad


# ---------- run ----------

def driver_argv(arm, task, level, inputs):
    pairs = [w for path in inputs for w in (str(os.path.getsize(path)), path)]
    if arm == "P":
        head = [sys.executable, "-B", os.path.join(HERE, "drivers", "py_zlib.py")]
    else:
        head = [os.path.join(HERE, "drivers", DRIVER[arm])]
    return head + [TASKS[task], str(level)] + pairs


class Runner:
    def __init__(self, p, doms, scratch, files, streams, originals, d_expect):
        self.p, self.doms, self.scratch = p, doms, scratch
        self.files, self.streams, self.originals, self.d_expect = files, streams, originals, d_expect

    def window(self, code, meta):
        """One fixed window for trial `code` ('I' or arm+task)."""
        p = self.p
        cpu, window_s = int(p["cpu"]), float(p["window_s"])
        arm, task = (code, None) if code == "I" else (code[0], code[1])
        rec = dict(meta, arm=arm, task=task, exit_code=None, active_s=0.0, output_ok=None, overrun=False)
        out_path = os.path.join(self.scratch, "out.bin")
        t0 = time.monotonic()
        e0 = read_energy(self.doms)
        if arm == "I":
            e1 = e0
            err = b""
        else:
            inputs = self.files if task == "c" else self.streams * int(p["decompress_repeats"])
            with open(out_path, "wb") as out:
                proc = subprocess.Popen(
                    driver_argv(arm, task, int(p["level"]), inputs), stdout=out, stderr=subprocess.PIPE,
                    preexec_fn=lambda: os.sched_setaffinity(0, {cpu}))
                try:
                    _, err = proc.communicate(timeout=3 * window_s)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    _, err = proc.communicate()
            t1 = time.monotonic()
            e1 = read_energy(self.doms)
            rec["exit_code"] = proc.returncode
            rec["active_s"] = t1 - t0
        remaining = window_s - (time.monotonic() - t0)
        if remaining < 0:
            rec["overrun"] = True
        else:
            time.sleep(remaining)
        t2 = time.monotonic()
        e2 = read_energy(self.doms)
        rec["window_s"] = t2 - t0
        rec["active_uj"] = energy_delta(self.doms, e0, e1)
        rec["window_uj"] = energy_delta(self.doms, e0, e2)
        rec["temp_c"] = max_temp_c()
        # Checking happens after the window closed.
        if arm != "I":
            calls = parse_driver_stderr(err.decode(errors="replace"))
            rec["call_ns"] = sum(ns for ns, _ in calls)
            rec["out_bytes"] = sum(n for _, n in calls)
            output = open(out_path, "rb").read() if os.path.exists(out_path) else b""
            if task == "c":
                rec["output_ok"] = check_compress(output, [n for _, n in calls], self.originals)
            else:
                rec["output_ok"] = hashlib.sha256(output).hexdigest() == self.d_expect and len(calls) == len(self.streams) * int(p["decompress_repeats"])
            if rec["exit_code"] != 0 or not rec["output_ok"]:
                rec["stderr_tail"] = err.decode(errors="replace")[-300:]
            try:
                os.remove(out_path)
            except OSError:
                pass
            time.sleep(float(p["settle_s"]))
        rec["valid"] = arm == "I" or (rec["exit_code"] == 0 and bool(rec["output_ok"]) and not rec["overrun"])
        return rec


def main():
    out_dir = os.environ.get("WATTCH_OUT", os.path.join(HERE, "out"))
    os.makedirs(out_dir, exist_ok=True)
    p = json.loads(os.environ.get("WATTCH_PARAMS", "{}"))
    repeat = int(os.environ.get("WATTCH_REPEAT", "1"))
    seed = int(p["seed"]) * 100 + repeat
    arms, tasks, ref = list(p["arms"]), list(p["tasks"]), p["ref"]
    try:
        os.sched_setaffinity(0, {int(p.get("housekeeping_cpu", 0))})
    except OSError:
        pass

    doms = rapl_domains(POWERCAP)
    pkg = next((k for k in doms if k.startswith("package-0@")), None)
    corpus = os.path.join(HERE, p.get("corpus", "corpus"))  # an absolute path replaces HERE (tests only)
    shm = "/dev/shm" if os.path.isdir("/dev/shm") else None
    scratch = tempfile.mkdtemp(prefix="e34-", dir=shm)
    files, bad = unpack_corpus(corpus, os.path.join(scratch, "corpus"))
    names = [os.path.basename(f) for f in files]
    summary = {
        "experiment": "34-rattle-zlib-energy", "repeat": repeat, "seed": seed, "params": p,
        "knobs": knobs(int(p["cpu"])), "domains": sorted(doms), "corpus": names,
        "sha256": {os.path.relpath(f, HERE): sha256_file(f) for f in
                   [os.path.join(corpus, n) for n in sorted(os.listdir(corpus)) if not n.startswith(".")]
                   + [os.path.join(HERE, "drivers", DRIVER[a]) for a in arms if a != "P"]
                   + [os.path.join(HERE, "drivers", "py_zlib.py")]},
    }
    missing = [a for a in arms if a != "P" and not os.access(os.path.join(HERE, "drivers", DRIVER[a]), os.X_OK)]
    if pkg is None or missing or bad:
        summary["error"] = (f"no package-0 RAPL domain under {POWERCAP}" if pkg is None else
                            f"drivers missing or not executable: {missing}" if missing else f"corpus files with a wrong sha256: {bad}")
        json.dump(summary, open(os.path.join(out_dir, "summary.json"), "w"), indent=1)
        shutil.rmtree(scratch, ignore_errors=True)
        return 2

    try:
        originals = [open(f, "rb").read() for f in files]
        streams = []
        for n, data in zip(names, originals):
            s = os.path.join(scratch, n + ".z")
            with open(s, "wb") as fh:
                fh.write(zlib.compress(data, int(p["level"])))
            streams.append(s)
        summary["stream_sha256"] = {os.path.basename(s): sha256_file(s) for s in streams}
        d_expect = hashlib.sha256(b"".join(originals) * int(p["decompress_repeats"])).hexdigest()
        run = Runner(p, doms, scratch, files, streams, originals, d_expect)

        trials = []
        with open(os.path.join(out_dir, "trials.jsonl"), "w") as tf:
            def log(rec):
                trials.append(rec)
                tf.write(json.dumps(rec) + "\n")
                tf.flush()

            for w in range(int(p["warmup_passes"])):
                for a in arms:
                    for t in tasks:
                        log(run.window(a + t, {"warmup": True, "block": -1, "slot": w}))
            slowest = max((t["active_s"] for t in trials), default=0.0)
            bad = [f"{t['arm']}{t['task']}" for t in trials if not t["valid"]]
            summary["warmup_active_s_max"] = slowest
            if slowest > float(p["max_active_frac"]) * float(p["window_s"]):
                summary["error"] = f"a warmup trial took {slowest:.2f} s, above max_active_frac x window_s"
            elif bad:
                summary["error"] = f"warmup trials failed their checks: {bad}"
            else:
                plan = plan_blocks(int(p["blocks"]), arms, tasks, seed)
                summary["plan"] = plan
                for blk in plan:
                    for slot, code in enumerate(blk["order"]):
                        rec = run.window(code, {"warmup": False, "block": blk["block"], "slot": slot})
                        log(rec)
                        print(f"[{blk['block']+1}/{len(plan)} {slot:2d}] {code:2s} active={rec['active_s']:.3f}s "
                              f"pkg={rec['window_uj'][pkg]/1e6:.2f}J valid={rec['valid']}", file=sys.stderr, flush=True)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    if "error" not in summary:
        summary["metrics"] = {d: summarize(trials, d, arms, tasks, ref, int(p["n_boot"]), seed) for d in doms}
        summary["package_domain"] = pkg
        summary["proposal_note"] = "Ratios only; the pre-registered rules (NOTEBOOK E34) are applied by scripts/analyze-34-rattle-zlib.py."
    summary["end_temp_c"] = max_temp_c()
    json.dump(summary, open(os.path.join(out_dir, "summary.json"), "w"), indent=1)
    return 0 if "error" not in summary else 3


if __name__ == "__main__":
    sys.exit(main())
