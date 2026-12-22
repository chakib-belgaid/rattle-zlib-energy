#!/usr/bin/env python3
"""35-rattle-build-energy: package energy of building Rattle's zlib benchmark driver with proof checking on (P, the
target as shipped) and off (U, `proved = False` on the driver), as clean builds and as incremental builds after a
comment is appended to every zlib crate in the driver's closure.

Runs as root on the lab host; builds run inside the chroot prepared by tools/e34-build/lab-build-rattle.sh, as the
chroot's user, with Bazel (Bazelisk) already warm in its caches. Each measured build is preceded by an idle window
that gives the idle power subtracted from it. Sources are restored from git at the end.
Stdlib only. Writes only under $WATTCH_OUT (and, by design, the chroot's work tree and Bazel caches).
"""
import hashlib
import json
import os
import platform
import subprocess
import sys
import time

POWERCAP = os.environ.get("WATTCH_POWERCAP_ROOT", "/sys/class/powercap")
NONCE = "// e35 nonce"
DRIVER_LINE = '    name = "driver",\n'
UNPROVED_LINE = "    proved = False,\n"


# ---------- pure functions (unit-tested off-hardware) ----------

def delta_uj(before, after, max_range):
    if after >= before:
        return after - before
    return after + max_range + 1 - before


def round_orders(rounds, modes="PU"):
    """Mode order per round, alternating: PU, UP, PU, ..."""
    return [modes if r % 2 == 0 else modes[::-1] for r in range(rounds)]


def patch_build_file(text, mode):
    """Mode P: the file as shipped. Mode U: `proved = False` added to the driver target (exactly once)."""
    clean = text.replace(DRIVER_LINE + UNPROVED_LINE, DRIVER_LINE)
    if mode == "P":
        return clean
    if clean.count(DRIVER_LINE) != 1:
        raise ValueError("driver target not found exactly once")
    return clean.replace(DRIVER_LINE, DRIVER_LINE + UNPROVED_LINE)


def closure_packages(cquery_out, prefix="//examples/zlib"):
    """Packages under prefix in `bazel cquery --output=label` lines like '//examples/zlib/zip:zip (abc)'."""
    pkgs = set()
    for line in cquery_out.splitlines():
        label = line.split(" ")[0]
        if label.startswith(prefix + "/") or label.startswith(prefix + ":"):
            pkgs.add(label[2:].split(":")[0])
    return sorted(pkgs)


def workspace_ready(status_rc, status_out, info_rc):
    """git status --porcelain printed nothing (an empty output has no first line) and the info commands succeeded."""
    return status_rc == 0 and status_out.strip() == "" and info_rc == 0


def cpu_jiffies(stat_text):
    """Busy jiffies (user+nice+system+irq+softirq+steal) and total, from the first line of /proc/stat."""
    f = [int(x) for x in stat_text.splitlines()[0].split()[1:]]
    busy = f[0] + f[1] + f[2] + f[5] + f[6] + (f[7] if len(f) > 7 else 0)
    return busy, sum(f[:8])


def above_idle(build_j, build_s, idle_j, idle_s):
    return build_j - (idle_j / idle_s) * build_s if idle_s > 0 else None


def compare(builds, kind, threshold=1.10):
    """Range of P/U above-idle energy for one kind, and the rule's inputs."""
    p = [b["above_idle_J"] for b in builds if b["kind"] == kind and b["mode"] == "P" and b["rc"] == 0]
    u = [b["above_idle_J"] for b in builds if b["kind"] == kind and b["mode"] == "U" and b["rc"] == 0]
    if not p or not u:
        return {"kind": kind, "n_P": len(p), "n_U": len(u)}
    return {"kind": kind, "n_P": len(p), "n_U": len(u), "P_J": p, "U_J": u,
            "ratio_min": min(p) / max(u), "ratio_max": max(p) / min(u),
            "held": min(p) > threshold * max(u), "overlap": min(p) <= max(u)}


# ---------- lab access ----------

def rapl_domains(root):
    doms = {}
    for d in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        if not d.startswith("intel-rapl:"):
            continue
        p = os.path.join(root, d)
        try:
            name = open(os.path.join(p, "name")).read().strip()
            doms[f"{name}@{d}"] = (os.path.join(p, "energy_uj"), int(open(os.path.join(p, "max_energy_range_uj")).read()))
        except OSError:
            continue
    return doms


def read_energy(doms):
    return {k: int(open(path).read()) for k, (path, _) in doms.items()}


def read_text(path, default=None):
    try:
        return open(path).read().strip()
    except OSError:
        return default


def max_temp_c():
    """Hottest coretemp sensor (CPU package and cores), in degrees C; None if there is none."""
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


class Lab:
    def __init__(self, p, doms, pkg, log):
        self.p, self.doms, self.pkg, self.log = p, doms, pkg, log
        self.root, self.ws = p["chroot"], p["workspace"]
        self.host_ws = self.root + self.ws

    def sh(self, command, timeout=None):
        """Runs `command` in the workspace as the chroot user; returns (rc, stdout, stderr)."""
        argv = ["chroot", f"--userspec={self.p['uid']}:{self.p['uid']}", self.root, "/usr/bin/env", "-i",
                f"HOME={self.p['home']}", f"PATH={self.p['home']}/.cargo/bin:/usr/local/bin:/usr/bin:/bin", "LC_ALL=C",
                "bash", "-c", f"cd {self.ws} && {command}"]
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr

    def bazel_build_args(self):
        p = self.p
        return (f"--jobs={p['jobs']} --local_resources=memory={p['local_memory_mb']} --define=variant={p['variant']} "
                f"--color=no --curses=no --noshow_progress {p['target']}")

    def set_mode(self, mode):
        path = os.path.join(self.host_ws, self.p["build_file"])
        text = open(path).read()
        new = patch_build_file(text, mode)
        if new != text:
            open(path, "w").write(new)

    def idle(self, seconds):
        e0, t0 = read_energy(self.doms), time.monotonic()
        time.sleep(seconds)
        e1, t1 = read_energy(self.doms), time.monotonic()
        return {k: delta_uj(e0[k], e1[k], self.doms[k][1]) / 1e6 for k in self.doms}, t1 - t0

    def measured_build(self):
        temp0 = max_temp_c()
        s0 = cpu_jiffies(open("/proc/stat").read())
        e0, t0 = read_energy(self.doms), time.monotonic()
        rc, out, err = self.sh(f"bazel build {self.bazel_build_args()}", timeout=float(self.p["build_timeout_s"]))
        e1, t1 = read_energy(self.doms), time.monotonic()
        s1 = cpu_jiffies(open("/proc/stat").read())
        hz = os.sysconf("SC_CLK_TCK")
        return {"rc": rc, "wall_s": t1 - t0, "temp_c_start": temp0, "temp_c_end": max_temp_c(), "J": {k: delta_uj(e0[k], e1[k], self.doms[k][1]) / 1e6 for k in self.doms},
                "cpu_s": (s1[0] - s0[0]) / hz, "stderr_tail": err[-600:]}

    def driver_sha(self):
        rc, out, _ = self.sh(f"sha256sum bazel-bin/{self.p['target'].lstrip('/').replace(':', '/')}")
        return out.split()[0] if rc == 0 and out else None


def main():
    out_dir = os.environ.get("WATTCH_OUT", ".")
    p = json.loads(os.environ.get("WATTCH_PARAMS", "{}"))
    doms = rapl_domains(POWERCAP)
    pkg = next((k for k in doms if k.startswith("package-0@")), None)
    summary = {"experiment": "35-rattle-build-energy-v2", "params": p, "domains": sorted(doms),
               "knobs": {"governor": read_text("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor"),
                         "epp": read_text("/sys/devices/system/cpu/cpu0/cpufreq/energy_performance_preference"),
                         "no_turbo": read_text("/sys/devices/system/cpu/intel_pstate/no_turbo"),
                         "smt_active": read_text("/sys/devices/system/cpu/smt/active"),
                         "kernel": platform.release(), "nproc": os.cpu_count()}}
    builds = []
    logf = open(os.path.join(out_dir, "builds.jsonl"), "w")

    def log(msg):
        print(f"{time.strftime('%H:%M:%S')} {msg}", file=sys.stderr, flush=True)

    def done(rc):
        summary["end_temp_c"] = max_temp_c()
        json.dump(summary, open(os.path.join(out_dir, "summary.json"), "w"), indent=1)
        return rc

    if pkg is None:
        summary["error"] = "no package-0 RAPL domain"
        return done(2)
    lab = Lab(p, doms, pkg, log)
    try:
        os.sched_setaffinity(0, set(range(os.cpu_count())))
    except OSError:
        pass
    src, sout, serr = lab.sh("git status --porcelain --untracked-files=no")
    rc, out, err = lab.sh("git rev-parse HEAD && sha256sum build/rattle && bazel --version")
    summary["workspace"] = {"status": sout, "info": out}
    if not workspace_ready(src, sout, rc):
        summary["error"] = f"workspace not clean or not ready: status rc={src} {sout[:300]!r} {serr[-200:]}; info rc={rc} {err[-300:]}"
        return done(2)
    # A fresh Bazel server, started from this process, so its actions are not limited by an earlier unit.
    lab.sh("bazel shutdown")
    rc, _, err = lab.sh("bazel info release")
    summary["bazel_info_rc"] = rc
    try:
        for mode in "PU":  # warm-up, unmeasured
            lab.set_mode(mode)
            w = lab.measured_build()
            w["sha256"] = lab.driver_sha()
            summary.setdefault("warmup", {})[mode] = {k: w[k] for k in ("rc", "wall_s", "sha256", "stderr_tail")}
            log(f"warmup {mode}: rc={w['rc']} wall={w['wall_s']:.0f}s")
            if w["rc"] != 0:
                summary["error"] = f"warm-up build {mode} failed"
                return done(3)
        lab.set_mode("P")
        rc, out, err = lab.sh(f"bazel cquery 'deps({p['target']})' --define=variant={p['variant']} --output=label")
        pkgs = closure_packages(out)
        roots = []
        for pk in pkgs:
            for name in ("src/lib.rt", "src/main.rt"):
                if os.path.exists(os.path.join(lab.host_ws, pk, name)):
                    roots.append(os.path.join(pk, name))
        summary["nonce_roots"] = roots
        if not roots:
            summary["error"] = f"no zlib crate roots found (cquery rc={rc})"
            return done(3)
        nonce = 0
        for r, order in enumerate(round_orders(int(p["rounds"]))):
            for mode in order:
                lab.set_mode(mode)
                lab.sh("bazel clean")
                time.sleep(float(p["settle_s"]))
                for kind in ("clean", "incremental"):
                    if kind == "incremental":
                        nonce += 1
                        for f in roots:
                            with open(os.path.join(lab.host_ws, f), "a") as fh:
                                fh.write(f"\n{NONCE} {nonce}\n")
                    idle_j, idle_s = lab.idle(float(p["idle_s"]))
                    b = lab.measured_build()
                    b.update(round=r, mode=mode, kind=kind, idle_J=idle_j, idle_s=idle_s, sha256=lab.driver_sha(),
                             above_idle_J=above_idle(b["J"][pkg], b["wall_s"], idle_j[pkg], idle_s))
                    builds.append(b)
                    logf.write(json.dumps(b) + "\n")
                    logf.flush()
                    log(f"round {r} {mode} {kind}: rc={b['rc']} wall={b['wall_s']:.0f}s pkg={b['J'][pkg]:.0f}J "
                        f"above_idle={b['above_idle_J']:.0f}J cpu={b['cpu_s']:.0f}s")
                    time.sleep(float(p["settle_s"]))
    finally:
        lab.sh("git checkout -- examples/zlib && git status --porcelain --untracked-files=no")
        lab.sh("bazel shutdown")
    summary["builds"] = len(builds)
    summary["compare"] = {k: compare(builds, k, float(p["threshold"])) for k in ("clean", "incremental")}
    shas = {m: sorted({b["sha256"] for b in builds if b["mode"] == m and b["kind"] == "clean"}) for m in "PU"}
    summary["driver_sha256"] = shas
    summary["all_rc0"] = all(b["rc"] == 0 for b in builds)
    summary["deterministic"] = all(len(v) == 1 and v[0] for v in shas.values())
    summary["package_domain"] = pkg
    summary["proposal_note"] = "Rules applied by scripts/analyze-35-rattle-build.py (NOTEBOOK E35)."
    return done(0 if summary["all_rc0"] else 4)


if __name__ == "__main__":
    sys.exit(main())
