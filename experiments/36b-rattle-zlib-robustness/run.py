#!/usr/bin/env python3
"""36b-rattle-zlib-robustness: run-time package energy of zlib compress (levels 1, 6, 9) and low-I/O-dilution
decompress on a non-Silesia corpus, comparing Rattle faster/assembly against zlib-rs (no-PGO and PGO) and Python zlib.

Improvements over E34:
- Non-Silesia 6-file corpus (zero tuning overlap with Rattle's Silesia benchmark).
- Tests levels 1, 6, and 9 plus decompress with stdout=/dev/null during measured trials (eliminating E34's 37% /dev/shm
  write dilution; full byte-for-byte sha256 verification runs to /dev/shm on every warmup pass, and every measured
  trial verifies exit_code=0, call count, and exact decompressed byte count).
- Records temp_c_active at process exit (t1) in addition to temp_c at window end (t2), and reads end_temp_c BEFORE
  running bootstrap summarization (avoiding E34's 47-48 C bootstrap-temp artifact).
- Enforces idle trial overrun validity in both recording and summarize().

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
    "P": "python-zlib",
    "Z": "zlib-rs",
    "G": "zlib-rs-pgo",
    "F": "rattle-faster",
    "A": "rattle-assembly",
}
DRIVER = {
    "Z": "zlib-rs",
    "G": "zlib-rs-pgo",
    "F": "rattle-faster",
    "A": "rattle-assembly",
}
TASKS = {
    "1": ("compress-zlib", 1),
    "6": ("compress-zlib", 6),
    "9": ("compress-zlib", 9),
    "d": ("decompress-zlib", 6),
}


# ---------- pure functions (unit-tested off-hardware) ----------

def delta_uj(before, after, max_range):
    if after >= before:
        return after - before
    return after + max_range + 1 - before


def plan_blocks(n_blocks, arms, tasks, seed):
    """Per block: every arm x task once in random order, with idle 'I' at a random slot."""
    rng = random.Random(seed)
    plan = []
    for b in range(n_blocks):
        order = [a + t for a in arms for t in tasks]
        rng.shuffle(order)
        order.insert(rng.randrange(len(order) + 1), "I")
        plan.append({"block": b, "order": order})
    return plan


def parse_driver_stderr(text):
    out = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            out.append((int(parts[0]), int(parts[1])))
    return out


def check_compress(output, sizes, originals):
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
    meas = [t for t in trials if not t["warmup"]]
    out = {"domain": domain, "n_trials": len(meas), "n_invalid": sum(1 for t in meas if not t["valid"])}
    by_block = {}
    for t in meas:
        by_block.setdefault(t["block"], []).append(t)
    idle_j = {}
    for b, ts in by_block.items():
        idle = [t for t in ts if t["arm"] == "I" and t["valid"]]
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
            ab_vals = [x for v in above[a].values() for x in v]
            act_s = med([t["active_s"] for t in rows])
            ab_med = med(ab_vals)
            res[a] = {
                "name": ARMS[a], "n": len(rows),
                "above_idle_J_median": ab_med,
                "above_idle_W_active": (ab_med / act_s) if (ab_med is not None and act_s and act_s > 0) else None,
                "window_J_median": med([t["window_uj"][domain] / 1e6 for t in rows]),
                "active_J_median": med([t["active_uj"][domain] / 1e6 for t in rows]),
                "active_s_median": act_s,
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
            with open(os.path.join(p, "name")) as fh:
                name = fh.read().strip()
            with open(os.path.join(p, "max_energy_range_uj")) as fh:
                maxr = int(fh.read())
            with open(os.path.join(p, "energy_uj")) as fh:
                fh.read()
        except OSError:
            continue
        doms[f"{name}@{d}"] = (os.path.join(p, "energy_uj"), maxr)
    return doms


def read_energy(doms):
    out = {}
    for k, (path, _) in doms.items():
        with open(path) as fh:
            out[k] = int(fh.read())
    return out


def energy_delta(doms, a, b):
    return {k: delta_uj(a[k], b[k], doms[k][1]) for k in doms}


def read_text(path, default=None):
    try:
        with open(path) as fh:
            return fh.read().strip()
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
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def unpack_corpus(corpus, dest):
    os.makedirs(dest, exist_ok=True)
    files = []
    for n in sorted(os.listdir(corpus)):
        path = os.path.join(corpus, n)
        if n.startswith(".") or n in ("SHA256SUMS", "CORPUS-SOURCES.txt"):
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
        with open(sums) as fh:
            want = dict(reversed(line.split()) for line in fh if line.strip())
        have = {os.path.basename(f): sha256_file(f) for f in files}
        bad = sorted(n for n in set(want) | set(have) if want.get(n) != have.get(n))
    return files, bad


# ---------- run ----------

def driver_argv(arm, task, inputs):
    task_name, level = TASKS[task]
    pairs = [w for path in inputs for w in (str(os.path.getsize(path)), path)]
    if arm == "P":
        head = [sys.executable, "-B", os.path.join(HERE, "drivers", "py_zlib.py")]
    else:
        head = [os.path.join(HERE, "drivers", DRIVER[arm])]
    return head + [task_name, str(level)] + pairs


class Runner:
    def __init__(self, p, doms, scratch, files, streams, originals, d_expect, d_expect_bytes):
        self.p, self.doms, self.scratch = p, doms, scratch
        self.files, self.streams, self.originals = files, streams, originals
        self.d_expect, self.d_expect_bytes = d_expect, d_expect_bytes

    def task_inputs(self, task):
        reps = self.p.get("task_repeats", {})
        k = int(reps.get(task, 1))
        base = self.streams if task == "d" else self.files
        return base * k, k

    def window(self, code, meta):
        p = self.p
        cpu, window_s = int(p["cpu"]), float(p["window_s"])
        arm, task = (code, None) if code == "I" else (code[0], code[1])
        is_warmup = bool(meta.get("warmup"))
        # For measured decompress, stream stdout to /dev/null to eliminate tmpfs write dilution.
        # Full byte-for-byte verification runs to /dev/shm during warmup (and on every compress trial).
        sink_null = (arm != "I" and task == "d" and not is_warmup and bool(p.get("decompress_devnull", True)))
        rec = dict(meta, arm=arm, task=task, exit_code=None, active_s=0.0, output_ok=None, overrun=False, sink_null=sink_null)
        out_path = os.path.join(self.scratch, "out.bin")
        t0 = time.monotonic()
        e0 = read_energy(self.doms)
        temp_active = None
        if arm == "I":
            e1 = e0
            err = b""
            inputs, k = [], 1
        else:
            inputs, k = self.task_inputs(task)
            target_out = os.devnull if sink_null else out_path
            with open(target_out, "wb") as out:
                proc = subprocess.Popen(
                    driver_argv(arm, task, inputs), stdout=out, stderr=subprocess.PIPE,
                    preexec_fn=lambda: os.sched_setaffinity(0, {cpu}),
                )
                try:
                    _, err = proc.communicate(timeout=3 * window_s)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    _, err = proc.communicate()
            t1 = time.monotonic()
            e1 = read_energy(self.doms)
            temp_active = max_temp_c()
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
        rec["temp_c_active"] = temp_active
        rec["temp_c"] = max_temp_c()
        if arm != "I":
            calls = parse_driver_stderr(err.decode(errors="replace"))
            rec["call_ns"] = sum(ns for ns, _ in calls)
            rec["out_bytes"] = sum(n for _, n in calls)
            if task == "d":
                if sink_null:
                    rec["output_ok"] = (len(calls) == len(inputs) and rec["out_bytes"] == self.d_expect_bytes)
                else:
                    with open(out_path, "rb") as fh:
                        output = fh.read()
                    rec["output_ok"] = (hashlib.sha256(output).hexdigest() == self.d_expect and len(calls) == len(inputs))
            else:
                with open(out_path, "rb") as fh:
                    output = fh.read() if os.path.exists(out_path) else b""
                rec["output_ok"] = check_compress(output, [n for _, n in calls], self.originals * k)
            if rec["exit_code"] != 0 or not rec["output_ok"]:
                rec["stderr_tail"] = err.decode(errors="replace")[-300:]
            if not sink_null:
                try:
                    os.remove(out_path)
                except OSError:
                    pass
            time.sleep(float(p["settle_s"]))
            rec["valid"] = (rec["exit_code"] == 0 and bool(rec["output_ok"]) and not rec["overrun"])
        else:
            rec["valid"] = not rec["overrun"]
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
    corpus = os.path.join(HERE, p.get("corpus", "corpus"))
    shm = "/dev/shm" if os.path.isdir("/dev/shm") else None
    scratch = tempfile.mkdtemp(prefix="e36b-", dir=shm)
    files, bad = unpack_corpus(corpus, os.path.join(scratch, "corpus"))
    names = [os.path.basename(f) for f in files]
    summary = {
        "experiment": "36b-rattle-zlib-robustness", "repeat": repeat, "seed": seed, "params": p,
        "knobs": knobs(int(p["cpu"])), "domains": sorted(doms), "corpus": names,
        "sha256": {
            os.path.relpath(f, HERE): sha256_file(f)
            for f in [os.path.join(corpus, n) for n in sorted(os.listdir(corpus)) if not n.startswith(".")]
            + [os.path.join(HERE, "drivers", DRIVER[a]) for a in arms if a != "P"]
            + [os.path.join(HERE, "drivers", "py_zlib.py")]
            if os.path.exists(f)
        },
    }
    missing = [a for a in arms if a != "P" and not os.access(os.path.join(HERE, "drivers", DRIVER[a]), os.X_OK)]
    if pkg is None or missing or bad:
        summary["error"] = (
            f"no package-0 RAPL domain under {POWERCAP}" if pkg is None else
            f"drivers missing or not executable: {missing}" if missing else
            f"corpus files with a wrong sha256: {bad}"
        )
        with open(os.path.join(out_dir, "summary.json"), "w") as fh:
            json.dump(summary, fh, indent=1)
        shutil.rmtree(scratch, ignore_errors=True)
        return 2

    try:
        originals = []
        for f in files:
            with open(f, "rb") as fh:
                originals.append(fh.read())
        streams = []
        for n, data in zip(names, originals):
            s = os.path.join(scratch, n + ".z")
            with open(s, "wb") as fh:
                fh.write(zlib.compress(data, 6))
            streams.append(s)
        summary["stream_sha256"] = {os.path.basename(s): sha256_file(s) for s in streams}
        d_reps = int(p.get("task_repeats", {}).get("d", 1))
        d_blob = b"".join(originals) * d_reps
        d_expect = hashlib.sha256(d_blob).hexdigest()
        d_expect_bytes = len(d_blob)
        del d_blob
        run = Runner(p, doms, scratch, files, streams, originals, d_expect, d_expect_bytes)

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
            bad_w = [f"{t['arm']}{t['task']}" for t in trials if not t["valid"]]
            summary["warmup_active_s_max"] = slowest
            if slowest > float(p["max_active_frac"]) * float(p["window_s"]):
                summary["error"] = f"a warmup trial took {slowest:.2f} s, above max_active_frac x window_s"
            elif bad_w:
                summary["error"] = f"warmup trials failed their checks: {bad_w}"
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

    # Read end_temp_c BEFORE heavy bootstrap summarization (fixes E34's 47-48 C bootstrap-temp artifact).
    summary["end_temp_c"] = max_temp_c()
    if "error" not in summary:
        summary["metrics"] = {d: summarize(trials, d, arms, tasks, ref, int(p["n_boot"]), seed) for d in doms}
        summary["package_domain"] = pkg
        summary["proposal_note"] = "Ratios only; pre-registered rules (NOTEBOOK E36b) applied by scripts/analyze-36b-robustness.py."
    with open(os.path.join(out_dir, "summary.json"), "w") as fh:
        json.dump(summary, fh, indent=1)
    return 0 if "error" not in summary else 3


if __name__ == "__main__":
    sys.exit(main())
