#!/usr/bin/env python3
"""Tests every candidate module of the four libraries for E39: do copies of it check, with the original's steps?
Runs in a Linux container or on the lab, as root (tmpfs mounts):
  python3 -B select_files.py ANTT CORPUS.tar.xz OUT.jsonl [WORKDIR]
"""
import json
import os
import subprocess
import sys
import tarfile
import time

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../experiments/39-rattle-check-energy"))
import corpus_lib as cl  # noqa: E402

binary, corpus, out = sys.argv[1:4]
work = sys.argv[4] if len(sys.argv) > 4 else "/mnt/e39"
os.makedirs(work, exist_ok=True)
subprocess.run(["mount", "-t", "tmpfs", "-o", "size=5G", "tmpfs", work], check=True)
with tarfile.open(corpus) as t:
    t.extractall(work, filter="data")
cache = os.path.join(work, "cache")
os.makedirs(cache)
subprocess.run(["mount", "-t", "tmpfs", "-o", "size=2G", "tmpfs", cache], check=True)
logic = os.path.join(work, "rattle/logic")
rows = []
for lib in cl.LIBS:
    d = os.path.join(logic, lib)
    for root, _, files in os.walk(os.path.join(d, "src")):
        for f in sorted(files):
            rel = os.path.relpath(os.path.join(root, f), d)
            if not f.endswith(".antt") or rel == "src/Lib.antt":
                continue
            text = open(os.path.join(root, f), encoding="utf-8").read()
            name = f[:-5]
            row = {"lib": lib, "file": rel, "own_header": cl.header_name(text, name)}
            row["chars"], row["lines"] = cl.text_size(text)
            rows.append(row)
            if cl.children(text, name):
                row["why"] = "has child modules"
                continue
            parent = os.path.join(d, cl.parent_file(rel))
            try:
                pt = cl.add_holders(open(parent, encoding="utf-8").read(), name, "A")
            except (OSError, ValueError) as exc:
                row["why"] = f"parent: {exc}"
                continue
            open(parent, "w", encoding="utf-8").write(pt)
            open(os.path.join(root, cl.holder(name, "A") + ".antt"), "w").close()
t0 = time.time()
orig = {}
for lib in cl.LIBS:
    r = cl.antt(binary, ["report", "-j", "8", lib], cache, logic)
    doc = json.loads(r.stdout)
    print(lib, doc["verdict"], len(doc["modules"]), "modules", f"{time.time() - t0:.1f} s", flush=True)
    for m in doc["modules"]:
        if m.get("steps"):
            orig[os.path.abspath(os.path.join(logic, m["file"]))] = (m["name"], m["steps"]["elaboration"], m["steps"]["kernel"], m["counts"]["admitted"])
for row in rows:
    if "why" in row:
        continue
    d = os.path.join(logic, row["lib"])
    got = orig.get(os.path.abspath(os.path.join(d, row["file"])))
    if not got:
        row["why"] = "no steps for the original"
        continue
    row["module"], row["E"], row["K"], row["declarations"] = got
    name = os.path.basename(row["file"])[:-5]
    base = cl.write_copies(d, row["file"], "A", 3)
    r, doc = cl.report(binary, base, cache, logic)
    if doc is None:
        row["why"] = "no report: " + r.stderr[-200:]
        continue
    s = cl.summarize_report(doc, cl.holder(name, "A"))
    if s["verdict"] != "accepted" or s["copies"] != 3 or s["fresh"] != 3:
        row["why"] = f"copies: {s}"
    elif s["steps"] != [(row["E"], row["K"])]:
        row["why"], row["copy_steps"] = "steps differ from the original", s["steps"]
    else:
        row["ok"] = True
with open(out, "w") as fh:
    for row in rows:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
print("candidates", len(rows), "ok", sum(bool(r.get("ok")) for r in rows))
