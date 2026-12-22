#!/usr/bin/env python3
"""Reproducibility, raw-data integrity, and public-release hygiene tests."""
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ReproducibilityTests(unittest.TestCase):
    def test_all_five_runs_valid_and_zero_invalid_trials(self):
        runtime_runs = [
            ("20261220-025400-34-rattle-zlib-energy", "b53b5a694117b135", 180),
            ("20261220-031705-34-rattle-zlib-energy", "b53b5a694117b135", 180),
            ("20261222-012201-36b-rattle-zlib-robustness", "bc5b89674cc9c0cb", 252),
            ("20261222-015302-36b-rattle-zlib-robustness", "bc5b89674cc9c0cb", 252),
        ]
        for run_id, exp_hash, n_meas in runtime_runs:
            rdir = ROOT / "results" / run_id
            idx = json.loads((rdir / "index.json").read_text())
            self.assertEqual(idx["experiment_hash"], exp_hash)
            self.assertEqual(idx["repeats"][0]["returncode"], 0)
            s = json.loads((rdir / "r001/summary.json").read_text())
            self.assertNotIn("error", s)
            pkg = s["package_domain"]
            self.assertEqual(s["metrics"][pkg]["n_trials"], n_meas)
            self.assertEqual(s["metrics"][pkg]["n_invalid"], 0)
            self.assertLessEqual(s["metrics"][pkg]["idle_window_J_cv"], 0.03)

        bdir = ROOT / "results/20261220-035119-35-rattle-build-energy-v2"
        idx = json.loads((bdir / "index.json").read_text())
        self.assertEqual(idx["experiment_hash"], "340c12fca0ff034e")
        s = json.loads((bdir / "r001/summary.json").read_text())
        self.assertTrue(s["all_rc0"])
        self.assertTrue(s["deterministic"])

    def test_reports_reproduce_byte_for_byte(self):
        cases = [
            (
                ["scripts/analyze_e34.py",
                 "results/20261220-025400-34-rattle-zlib-energy",
                 "results/20261220-031705-34-rattle-zlib-energy"],
                "results/reports/analysis-34-rattle-zlib.txt",
            ),
            (
                ["scripts/analyze_e35.py",
                 "results/20261220-035119-35-rattle-build-energy-v2",
                 "--e34",
                 "results/20261220-025400-34-rattle-zlib-energy",
                 "results/20261220-031705-34-rattle-zlib-energy"],
                "results/reports/analysis-35-rattle-build.txt",
            ),
            (
                ["scripts/analyze_e36b.py",
                 "results/20261222-012201-36b-rattle-zlib-robustness",
                 "results/20261222-015302-36b-rattle-zlib-robustness"],
                "results/reports/analysis-36b-robustness.txt",
            ),
        ]
        for argv, expected_rel in cases:
            out = subprocess.run([sys.executable, "-B"] + argv, cwd=ROOT, capture_output=True, text=True, check=True).stdout
            self.assertEqual(out, (ROOT / expected_rel).read_text())

    def test_no_private_lan_ip_or_local_user_paths(self):
        pat = re.compile(r"(?:192\.168\.\d+\.\d+|/Users/[A-Za-z0-9._-]+)")
        hits = []
        for p in ROOT.rglob("*"):
            if ".git" in p.parts or p.is_dir() or p.suffix in (".png", ".svg"):
                continue
            txt = p.read_text(errors="ignore")
            for m in pat.finditer(txt):
                hits.append((str(p.relative_to(ROOT)), m.group(0)))
        self.assertEqual(hits, [], f"Found disallowed private strings: {hits}")


if __name__ == "__main__":
    unittest.main()
