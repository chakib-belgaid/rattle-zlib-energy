#!/usr/bin/env python3
"""Python driver for the zlib benchmark interface of anthropics/rattle examples/zlib/benchmark:

    py_zlib.py TASK LEVEL [SIZE FILE]..

TASK is compress-zlib or decompress-zlib. For each file in order: read it, time one call of CPython's zlib
module (the C zlib the interpreter links), write the output to stdout, and print "<nanoseconds> <bytes>" to stderr.
"""
import sys
import time
import zlib


def main(argv):
    task, level = argv[1], int(argv[2])
    pairs = argv[3:]
    if task not in ("compress-zlib", "decompress-zlib") or len(pairs) % 2:
        sys.stderr.write("usage: py_zlib.py compress-zlib|decompress-zlib LEVEL [SIZE FILE]..\n")
        return 2
    out = sys.stdout.buffer
    for i in range(1, len(pairs), 2):
        with open(pairs[i], "rb") as fh:
            data = fh.read()
        t0 = time.perf_counter_ns()
        res = zlib.compress(data, level) if task == "compress-zlib" else zlib.decompress(data)
        dt = time.perf_counter_ns() - t0
        out.write(res)
        sys.stderr.write(f"{dt} {len(res)}\n")
    out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
