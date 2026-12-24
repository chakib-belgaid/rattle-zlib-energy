"""39-rattle-check-energy: the corpus and its copies (used by run.py, tests and tools/e39-build/select_files.py).

A target is one AnTT module, src/A/B/Name.antt. Its copies stand in two sibling modules that nobody imports,
A/B/E39NameA (N copies) and A/B/E39NameB (2N copies), each copy a module C<i> with the target's text. Checking such a
folder over a read-only cache loads the imports from the cache and elaborates and checks every copy, so the difference
between B and A is N checks of the target, with start-up and loading cancelled. Stdlib only.
"""
import json
import os
import re
import subprocess

LIBS = ("sep", "typing", "ownership", "triples")
CHILD_LINE = re.compile(r"^(?:pub )?mod ([^\s{(]+)[ \t]*$", re.M)  # an inline block goes on with parameters or `where`


def text_size(text):
    """(characters, lines) of the non-blank, non-comment lines, each stripped: the size metric of the pilot."""
    keep = [x.strip() for x in text.split("\n")]
    keep = [x for x in keep if x and not x.startswith("--")]
    return sum(map(len, keep)), len(keep)


def header_name(text, name):
    """How the file names itself: True if it has a 'mod Name ...' line of its own (a parameterised module)."""
    return bool(re.search(r"^(?:pub )?mod " + re.escape(name) + r"(?=[\s{(]|$)", text, re.M))


def children(text, name):
    """Names of the child modules that a file lists, but for its own header line."""
    return [m for m in CHILD_LINE.findall(text) if m != name]


def copy_text(text, name, new):
    return re.sub(r"^((?:pub )?mod )" + re.escape(name) + r"(?=[\s{(]|$)", lambda m: m.group(1) + new, text, count=1, flags=re.M)


def parent_file(src_rel):
    """The module that lists src/A/B/Name.antt: src/A/B.antt, or src/Lib.antt at the root."""
    folder = os.path.dirname(src_rel)
    return "src/Lib.antt" if folder == "src" else folder + ".antt"


def holder(name, arm):
    return f"E39{name}{arm}"


def add_holders(text, name, arms="AB"):
    """The parent's text with a 'pub mod' line for each holder, right after the line that lists the target."""
    pat = re.compile(r"^(?:pub )?mod " + re.escape(name) + r"[ \t]*$", re.M)
    if len(pat.findall(text)) != 1:
        raise ValueError(f"parent does not list {name} exactly once")
    return pat.sub(lambda m: m.group(0) + "".join(f"\npub mod {holder(name, a)}" for a in arms), text)


def install_holders(logic, targets, arms="AB"):
    """Lists the (still empty) holders of every target in its parent. Done once, before the cache is filled."""
    for t in targets:
        lib_dir = os.path.join(logic, t["lib"])
        name = os.path.basename(t["file"])[:-5]
        parent = os.path.join(lib_dir, parent_file(t["file"]))
        text = add_holders(open(parent, encoding="utf-8").read(), name, arms)
        with open(parent, "w", encoding="utf-8") as fh:
            fh.write(text)
        for a in arms:
            open(os.path.join(lib_dir, os.path.dirname(t["file"]), holder(name, a) + ".antt"), "w").close()


def write_copies(lib_dir, src_rel, arm, n):
    """Writes the holder of an arm with n copies of the target; returns the holder's folder."""
    name = os.path.basename(src_rel)[:-5]
    text = open(os.path.join(lib_dir, src_rel), encoding="utf-8").read()
    base = os.path.join(lib_dir, os.path.dirname(src_rel), holder(name, arm))
    os.makedirs(base, exist_ok=True)
    for f in os.listdir(base):
        os.unlink(os.path.join(base, f))
    for i in range(1, n + 1):
        with open(os.path.join(base, f"C{i}.antt"), "w", encoding="utf-8") as fh:
            fh.write(copy_text(text, name, f"C{i}"))
    with open(base + ".antt", "w", encoding="utf-8") as fh:
        fh.write("".join(f"pub mod C{i}\n" for i in range(1, n + 1)))
    return base


def summarize_report(doc, holder_name):
    """What a JSON report of a holder's folder says of its copies."""
    mods = [m for m in doc["modules"] if f".{holder_name}.C" in m["name"]]
    fresh = [m for m in mods if m.get("elaborated_this_run") and m.get("steps") and m.get("reused_declarations") == 0]
    return {"verdict": doc["verdict"], "copies": len(mods), "fresh": len(fresh),
            "steps": sorted({(m["steps"]["elaboration"], m["steps"]["kernel"]) for m in fresh}),
            "declarations": sorted({m["counts"]["admitted"] for m in fresh})}


def antt(binary, args, cache, cwd, prefix=(), **kw):
    env = {"PATH": "/usr/bin:/bin", "HOME": "/root", "LC_ALL": "C.UTF-8", "ANTT_CACHE_DIR": cache}
    return subprocess.run([*prefix, binary, *args], cwd=cwd, env=env, capture_output=True, text=True, **kw)


def report(binary, folder, cache, cwd, prefix=()):
    r = antt(binary, ["report", "-j", "1", folder], cache, cwd, prefix)
    return r, (json.loads(r.stdout) if r.stdout.strip() else None)
