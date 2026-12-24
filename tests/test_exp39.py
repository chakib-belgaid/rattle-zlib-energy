#!/usr/bin/env python3
"""Off-hardware tests for 39-rattle-check-energy and its analysis (stdlib unittest).

    python3 -B tests/test_exp39.py                      # unit tests, any OS
    # end to end (needs corpus.tar.xz in the experiment folder, see its README, and a machine idle enough to
    # finish each check in 3.5 s), as root in Linux, with a fake power meter (4 W idle + 30 W x busy time of CPU 2) and an antt binary for
    # the container's architecture:
    docker run --rm --privileged -v "$PWD":/lab:ro -v DIR_WITH_ANTT:/tgt:ro python:3.12-slim-bookworm \
      env E39_ANTT=/tgt/antt-linux python3 -B /lab/tests/test_exp39.py
"""
import importlib.util
import json
import math
import os
import random
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXP = os.path.join(ROOT, "experiments/39-rattle-check-energy")


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


run39 = load("run39", os.path.join(EXP, "run.py"))
cl = run39.cl
a39 = load("a39", os.path.join(ROOT, "scripts/analyze_e39.py"))


class Corpus(unittest.TestCase):
    def test_text_size_skips_blank_and_comment_lines(self):
        self.assertEqual(cl.text_size("-- note\n\n  ab c\ndef\n"), (7, 2))

    def test_copy_text_renames_only_the_header(self):
        text = "pub mod Foo (A : Type) where\nx = Foo\nmod Foo' where\n"
        self.assertEqual(cl.copy_text(text, "Foo", "C7"), "pub mod C7 (A : Type) where\nx = Foo\nmod Foo' where\n")
        self.assertEqual(cl.copy_text("x = 1\n", "Foo", "C7"), "x = 1\n")

    def test_children_are_bare_mod_lines(self):
        self.assertEqual(cl.children("pub mod A\nmod B where\npub mod Me\n", "Me"), ["A"])

    def test_add_holders(self):
        self.assertEqual(cl.add_holders("pub mod A\npub mod AB\n", "A"), "pub mod A\npub mod E39AA\npub mod E39AB\npub mod AB\n")
        with self.assertRaises(ValueError):
            cl.add_holders("pub mod AB\n", "A")

    def test_parent_file(self):
        self.assertEqual(cl.parent_file("src/Foo.antt"), "src/Lib.antt")
        self.assertEqual(cl.parent_file("src/A/B/Foo.antt"), "src/A/B.antt")

    def test_files_json_is_the_registered_sample(self):
        with open(os.path.join(EXP, "files.json"), encoding="utf-8") as fh:
            d = json.load(fh)
        self.assertEqual((len(d["files"]), d["seed"], d["pool"], len({f["module"] for f in d["files"]})), (150, 39, 252, 150))
        self.assertTrue(all(8 <= f["n"] <= 750 for f in d["files"]))


class Run(unittest.TestCase):
    def test_delta_wraps(self):
        self.assertEqual(run39.delta_uj(10, 30, 100), 20)
        self.assertEqual(run39.delta_uj(90, 5, 100), 16)

    def test_plan(self):
        plan = run39.plan_windows(31, 2, 15, 1)
        self.assertEqual(sum(a == "I" for _, _, a in plan), 6)
        first = {0: {}, 1: {}}
        work = [x for x in plan if x[2] != "I"]
        for (b, i, arm), (b2, j, arm2) in zip(work[::2], work[1::2]):
            self.assertEqual((b, i, {arm, arm2}), (b2, j, {"A", "B"}))
            first[b][i] = arm
        self.assertEqual(set(first[0]), set(range(31)))
        self.assertTrue(all(first[0][i] != first[1][i] for i in range(31)))
        self.assertEqual(plan, run39.plan_windows(31, 2, 15, 1))

    def test_parse_perf(self):
        text = "# started\n\n2.87,msec,task-clock,2865892,100.00,,\n2213913,,cycles,1,100.00,,\n<not counted>,,instructions,0,0.00,,\n5,,cache-misses:u,1,100.00,,\n"
        self.assertEqual(run39.parse_perf(text), {"task_clock_ms": 2.87, "cycles": 2213913.0, "cache_misses": 5.0})

    def test_admitted_and_pair(self):
        line = "sep/antt-project.json: 1 library checked together: 41 module(s), %d declaration(s) admitted, %d not, in 2.43 s"
        self.assertEqual(run39.admitted(line % (1428, 0)), 1428)
        self.assertIsNone(run39.admitted(line % (1428, 1)))
        self.assertIsNone(run39.admitted("killed"))
        f = {"n": 10, "declarations": 3}
        self.assertTrue(run39.check_pair({"admitted": 100}, {"admitted": 130}, f))
        self.assertFalse(run39.check_pair({"admitted": 100}, {"admitted": 129}, f))
        self.assertFalse(run39.check_pair({"admitted": None}, {"admitted": 130}, f))


class Analysis(unittest.TestCase):
    def rows(self, joules):
        rng = random.Random(3)
        out = []
        for _ in range(150):
            r = {"chars": int(math.exp(rng.uniform(7, 10.5))), "K": int(math.exp(rng.uniform(5, 9)))}
            r["E"] = int(r["chars"] * math.exp(rng.gauss(0, 1)))
            r["J"] = joules(r) * math.exp(rng.gauss(0, 0.05))
            out.append(r)
        return out

    def verdict(self, rows):
        err = {n: a39.loo_errors(rows, a39.PREDICTORS[n], "J") for n in ("size", "steps")}
        return a39.rule_steps([a39.gap_ci(err["size"], err["steps"], 500, 1)[1]] * 2)

    def test_solve(self):
        self.assertEqual([round(v, 9) for v in a39.solve([[1, 0], [1, 1], [1, 2]], [1, 3, 5])], [1, 2])

    def test_rule_says_yes_when_steps_set_the_energy(self):
        self.assertEqual(self.verdict(self.rows(lambda r: (r["E"] + r["K"]) / 1e4)), "YES")

    def test_rule_says_no_when_size_sets_the_energy(self):
        self.assertEqual(self.verdict(self.rows(lambda r: r["chars"] / 1e4)), "NO")

    def test_rules_need_both_runs(self):
        self.assertEqual((a39.rule_steps([0.12, 0.09]), a39.rule_steps([0.12, 0.11]), a39.rule_steps([])), ("NO", "YES", "NO"))
        self.assertEqual((a39.rule_cpu([0.04, 0.06]), a39.rule_cpu([0.04, 0.05])), ("NO", "YES"))

    def test_proportional_error_is_zero_for_a_constant_power(self):
        self.assertAlmostEqual(max(a39.loo_proportional([{"cpu_s": c, "J": 30 * c} for c in (1, 2, 5)], "cpu_s", "J")), 0)

    def test_spearman(self):
        self.assertAlmostEqual(a39.spearman([1, 2, 3, 4], [10, 20, 30, 40]), 1)
        self.assertAlmostEqual(a39.spearman([1, 2, 3, 4], [4, 3, 2, 1]), -1)

    def test_per_file_takes_the_difference_and_drops_invalid_files(self):
        def t(block, i, arm, joules, valid=True):
            return {"block": block, "file": i, "arm": arm, "valid": valid, "window_uj": {"p": joules * 1e6}, "cpu_s": joules / 30}
        trials = [t(b, i, arm, 20 + (10 if arm == "B" else 0), not (i == 1 and b == 1)) for b in (0, 1) for i in (0, 1) for arm in "AB"]
        rows = a39.per_file(trials, [{"n": 5}, {"n": 5}], "p")
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(rows[0]["J"], 2.0)
        self.assertAlmostEqual(rows[0]["cpu_s"], 1 / 15)


def busy_ticks(cpu):
    return run39.cpu_ticks(cpu)[0]


@unittest.skipUnless(os.environ.get("E39_ANTT") and sys.platform == "linux" and os.geteuid() == 0, "needs E39_ANTT, Linux and root")
class EndToEnd(unittest.TestCase):
    def test_known_power(self):
        """The fake meter gives 4 W + 30 W x busy time of CPU 2, so the analysis must find 30 J per CPU second."""
        tmp = tempfile.mkdtemp()
        dom = os.path.join(tmp, "cap", "intel-rapl:0")
        os.makedirs(dom)
        energy = os.path.join(dom, "energy_uj")
        for n, v in (("name", "package-0"), ("max_energy_range_uj", "262143328850"), ("energy_uj", "0")):
            with open(os.path.join(dom, n), "w") as fh:
                fh.write(v)
        stop, t0, b0 = threading.Event(), time.monotonic(), busy_ticks(2)

        def meter():
            while not stop.is_set():
                uj = int(1e6 * (4 * (time.monotonic() - t0) + 30 * (busy_ticks(2) - b0) / os.sysconf("SC_CLK_TCK")))
                with open(energy + ".new", "w") as fh:
                    fh.write(str(uj))
                os.replace(energy + ".new", energy)
                time.sleep(0.002)

        threading.Thread(target=meter, daemon=True).start()
        runs = []
        for seed in (1, 2):
            run = os.path.join(tmp, f"run{seed}")
            os.makedirs(os.path.join(run, "r001"))
            params = {"seed": seed, "antt": os.environ["E39_ANTT"], "antt_sha256": "", "blocks": 2, "window_s": 3.5, "settle_s": 0.1, "quiet_s": 1,
                      "idle_every": 5, "cpu": 2, "housekeeping_cpu": 0, "perf": False, "max_files": 10}
            env = dict(os.environ, WATTCH_OUT=os.path.join(run, "r001"), WATTCH_PARAMS=json.dumps(params), WATTCH_POWERCAP_ROOT=os.path.join(tmp, "cap"))
            r = subprocess.run([sys.executable, "-B", os.path.join(EXP, "run.py")], env=env, capture_output=True, text=True)
            self.assertTrue(os.path.exists(os.path.join(run, "r001/summary.json")), r.stderr[-1500:])
            with open(os.path.join(run, "r001/summary.json"), encoding="utf-8") as fh:
                summary = json.load(fh)
            self.assertEqual(r.returncode, 0, (r.stderr[-800:], summary.get("error"), summary.get("problems")))
            self.assertEqual((summary["windows"], summary["windows_invalid"], summary["copies_checked"]), (40, 0, True))
            runs.append(run)
        stop.set()
        r = subprocess.run([sys.executable, "-B", os.path.join(ROOT, "scripts/analyze_e39.py"), *runs, "--csv", os.path.join(tmp, "o.csv")], capture_output=True, text=True)
        print(r.stdout, r.stderr)
        self.assertEqual(r.returncode, 0)
        self.assertIn("E39-validity: both runs valid", r.stdout)
        self.assertIn("E39-cpu-time-enough: YES", r.stdout)
        lines = []
        for run in runs:
            rows = a39.analyse(run, lines)["rows"]
            power = a39.median(x["J"] / x["cpu_s"] for x in rows)
            self.assertLess(abs(power / 30 - 1), 0.05, power)


if __name__ == "__main__":
    unittest.main()
