#!/usr/bin/env bash
# Runs inside ubuntu:24.04 amd64 to:
#   1. Verify E36a's exact rust_build_cmd() offline with NO zlib1g-dev installed.
#   2. Build zlib-rs-pgo (rustc 1.98.0, target-cpu=rocketlake, PGO trained on E34 Silesia).
#   3. Assemble the 6-file non-Silesia corpus for E36b (~29 MB uncompressed, zipped + SHA256SUMS).
#   4. Smoke-test & time rattle-faster, zlib-rs, zlib-rs-pgo, and py_zlib.py on the corpus at L1, L6, L9, D.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq && apt-get install -y -qq build-essential curl ca-certificates python3 unzip zip >/dev/null
# NOTE: intentionally NO zlib1g-dev installed so E36a's bundled zlib.h/zconf.h is verified.

curl -sSf https://sh.rustup.rs | sh -s -- -y -q --profile minimal --default-toolchain 1.98.0 >/dev/null
. "$HOME/.cargo/env"
rustup component add llvm-tools >/dev/null

echo "=== 1. Verify E36a exact rust_build_cmd() offline (NO zlib1g-dev) ==="
mkdir -p /tmp/e36a-rust/src
cp -r /work/data-template/experiments/36a-rattle-build-inc-and-rust/rust-src/drivers /tmp/e36a-rust/drivers
tar -xzf /work/data-template/experiments/36a-rattle-build-inc-and-rust/rust-src/zlib-rs-0.6.8.crate -C /tmp/e36a-rust/src
tar -xzf /work/data-template/experiments/36a-rattle-build-inc-and-rust/rust-src/libz-rs-sys-0.6.8.crate -C /tmp/e36a-rust/src
CMD=$(python3 -B -c '
import importlib.util
spec = importlib.util.spec_from_file_location("r", "/work/data-template/experiments/36a-rattle-build-inc-and-rust/run.py")
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
print(m.rust_build_cmd("rocketlake", None))
')
bash -euo pipefail -c "$CMD"
ls -lh /tmp/e36a-rust/build/zlib-rs
echo "E36A_OFFLINE_RUST_BUILD_OK"

echo "=== 2. Build zlib-rs-pgo (PGO trained on E34 Silesia, zero test overlap) ==="
mkdir -p /tmp/pgo/crates /tmp/pgo/prof /tmp/pgo/silesia /tmp/pgo/final
for z in /work/data-template/experiments/34-rattle-zlib-energy/corpus/*.zip; do unzip -q -o "$z" -d /tmp/pgo/silesia; done
SYSROOT=$(rustc --print sysroot)
PROF_RLIB=$(find "$SYSROOT" -name 'libprofiler_builtins*.rlib' | head -1)
LLVM_PROFDATA=$(find "$SYSROOT" -name 'llvm-profdata' | head -1)

cd /tmp/e36a-rust
TFLAGS="-Copt-level=3 -Ctarget-cpu=x86-64-v3 -Ccodegen-units=1 -Cpanic=abort -Cllvm-args=-enable-dfa-jump-thread -Cprofile-generate=/tmp/pgo/prof"
CARGO_PKG_VERSION=0.6.8 CARGO_PKG_VERSION_MAJOR=0 rustc --crate-name zlib_rs --edition 2021 --crate-type rlib src/zlib-rs-0.6.8/src/lib.rs $TFLAGS --cfg 'feature="std"' --cfg 'feature="rust-allocator"' --cfg 'feature="__internal-api"' --cfg 'feature="avx512"' --cfg 'feature="vpclmulqdq"' --cap-lints allow -L /tmp/pgo/crates --out-dir /tmp/pgo/crates
CARGO_PKG_VERSION=0.6.8 CARGO_PKG_VERSION_MAJOR=0 rustc --crate-name libz_rs_sys --edition 2021 --crate-type staticlib src/libz-rs-sys-0.6.8/src/lib.rs $TFLAGS -Clto --extern zlib_rs --cfg 'feature="std"' --cfg 'feature="rust-allocator"' --cfg 'feature="export-symbols"' --cap-lints allow -L /tmp/pgo/crates --out-dir /tmp/pgo/crates
gcc -std=gnu2x -O3 -march=x86-64-v3 -Wl,-z,now -I drivers drivers/main.c drivers/zlib.c /tmp/pgo/crates/liblibz_rs_sys.a -u__llvm_profile_runtime "$PROF_RLIB" -ldl -pthread -o /tmp/pgo/zlib-rs-inst

PAIRS=()
for f in /tmp/pgo/silesia/*; do PAIRS+=("$(stat -c%s "$f")" "$f"); done
for lvl in 1 6 9; do
  /tmp/pgo/zlib-rs-inst compress-zlib "$lvl" "${PAIRS[@]}" >/dev/null 2>/dev/null
done
python3 -c '
import glob, zlib
for f in sorted(glob.glob("/tmp/pgo/silesia/*")):
    with open(f, "rb") as fh, open(f + ".z", "wb") as out:
        out.write(zlib.compress(fh.read(), 6))
'
DPAIRS=()
for f in /tmp/pgo/silesia/*.z; do DPAIRS+=("$(stat -c%s "$f")" "$f"); done
/tmp/pgo/zlib-rs-inst decompress-zlib 6 "${DPAIRS[@]}" >/dev/null 2>/dev/null
"$LLVM_PROFDATA" merge -o /tmp/pgo/merged.profdata /tmp/pgo/prof/*.profraw
echo "Profile size: $(stat -c%s /tmp/pgo/merged.profdata) bytes"

PFLAGS="-Copt-level=3 -Ctarget-cpu=rocketlake -Ccodegen-units=1 -Cpanic=abort -Cllvm-args=-enable-dfa-jump-thread -Cprofile-use=/tmp/pgo/merged.profdata"
CARGO_PKG_VERSION=0.6.8 CARGO_PKG_VERSION_MAJOR=0 rustc --crate-name zlib_rs --edition 2021 --crate-type rlib src/zlib-rs-0.6.8/src/lib.rs $PFLAGS --cfg 'feature="std"' --cfg 'feature="rust-allocator"' --cfg 'feature="__internal-api"' --cfg 'feature="avx512"' --cfg 'feature="vpclmulqdq"' --cap-lints allow -L /tmp/pgo/final --out-dir /tmp/pgo/final
CARGO_PKG_VERSION=0.6.8 CARGO_PKG_VERSION_MAJOR=0 rustc --crate-name libz_rs_sys --edition 2021 --crate-type staticlib src/libz-rs-sys-0.6.8/src/lib.rs $PFLAGS -Clto --extern zlib_rs --cfg 'feature="std"' --cfg 'feature="rust-allocator"' --cfg 'feature="export-symbols"' --cap-lints allow -L /tmp/pgo/final --out-dir /tmp/pgo/final
gcc -std=gnu2x -O3 -march=rocketlake -Wl,-z,now -I drivers drivers/main.c drivers/zlib.c /tmp/pgo/final/liblibz_rs_sys.a -ldl -pthread -o /out/zlib-rs-pgo
{ rustc --version; gcc --version | head -1; echo "target-cpu=rocketlake, PGO trained on E34 Silesia (L1,L6,L9,D)"; sha256sum /out/zlib-rs-pgo; } | tee /out/BUILD-INFO-zlib-rs-pgo.txt

# Also build an x86-64-v3 copy ONLY for local Docker timing sanity check (not shipped!)
PFLAGS_V3="-Copt-level=3 -Ctarget-cpu=x86-64-v3 -Ccodegen-units=1 -Cpanic=abort -Cllvm-args=-enable-dfa-jump-thread -Cprofile-use=/tmp/pgo/merged.profdata"
mkdir -p /tmp/pgo/v3
CARGO_PKG_VERSION=0.6.8 CARGO_PKG_VERSION_MAJOR=0 rustc --crate-name zlib_rs --edition 2021 --crate-type rlib src/zlib-rs-0.6.8/src/lib.rs $PFLAGS_V3 --cfg 'feature="std"' --cfg 'feature="rust-allocator"' --cfg 'feature="__internal-api"' --cap-lints allow -L /tmp/pgo/v3 --out-dir /tmp/pgo/v3
CARGO_PKG_VERSION=0.6.8 CARGO_PKG_VERSION_MAJOR=0 rustc --crate-name libz_rs_sys --edition 2021 --crate-type staticlib src/libz-rs-sys-0.6.8/src/lib.rs $PFLAGS_V3 -Clto --extern zlib_rs --cfg 'feature="std"' --cfg 'feature="rust-allocator"' --cfg 'feature="export-symbols"' --cap-lints allow -L /tmp/pgo/v3 --out-dir /tmp/pgo/v3
gcc -std=gnu2x -O3 -march=x86-64-v3 -Wl,-z,now -I drivers drivers/main.c drivers/zlib.c /tmp/pgo/v3/liblibz_rs_sys.a -ldl -pthread -o /tmp/pgo/zlib-rs-pgo-v3

echo "=== 3. Assemble 6-file non-Silesia corpus (~28 MB uncompressed) ==="
rm -rf /tmp/corpus-e36b /out/corpus-e36b && mkdir -p /tmp/corpus-e36b /out/corpus-e36b
# (1) Ubuntu 24.04 x86_64 ELF executable (8.0 MB)
cp /usr/bin/python3.12 /tmp/corpus-e36b/python3.12-elf
# (2) Public-domain English prose (Moby Dick + War and Peace from Project Gutenberg, NOT Dickens!)
curl -sSfL -o /tmp/moby.txt "https://www.gutenberg.org/cache/epub/2701/pg2701.txt"
curl -sSfL -o /tmp/war.txt "https://www.gutenberg.org/cache/epub/2600/pg2600.txt"
cat /tmp/moby.txt /tmp/war.txt > /tmp/corpus-e36b/prose-en.txt
# (3) Python 3.12 stdlib .py source tarball (~5 MB, deterministic, capped cleanly)
python3 - <<'PY'
import glob, io, json, os, random, sqlite3, tarfile, zlib

# (3) Python stdlib .py deterministic tar (~5 MB)
py_files = sorted(glob.glob("/usr/lib/python3.12/**/*.py", recursive=True))
with tarfile.open("/tmp/corpus-e36b/stdlib-py.tar", "w") as tf:
    total = 0
    for p in py_files:
        if os.path.islink(p):
            continue
        sz = os.path.getsize(p)
        if total + sz > 5_200_000:
            break
        ti = tarfile.TarInfo(name=os.path.relpath(p, "/usr/lib/python3.12"))
        ti.size = sz; ti.mtime = 0; ti.uid = 0; ti.gid = 0; ti.mode = 0o644
        with open(p, "rb") as fh:
            tf.addfile(ti, fh)
        total += sz

# (4) Rust + Rattle source deterministic tar (~2.5 MB)
src_files = []
for root in ("/tmp/e36a-rust/src",):
    for d, _, fs in os.walk(root):
        for f in sorted(fs):
            if f.endswith((".rs", ".c", ".h", ".toml", ".md")):
                src_files.append((os.path.relpath(os.path.join(d, f), root), os.path.join(d, f)))
with tarfile.open("/work/data-template/experiments/33-rattle-count-py-vs-rust/data/rattle-zlib.tar.gz") as rtf:
    rattle_members = [(m.name, rtf.extractfile(m).read()) for m in sorted(rtf.getmembers(), key=lambda x: x.name) if m.isfile()]
with tarfile.open("/tmp/corpus-e36b/rust-rattle-src.tar", "w") as tf:
    for rel, path in sorted(src_files):
        data = open(path, "rb").read()
        ti = tarfile.TarInfo(name=rel); ti.size = len(data); ti.mtime = 0; ti.uid = 0; ti.gid = 0; ti.mode = 0o644
        tf.addfile(ti, io.BytesIO(data))
    for name, data in rattle_members:
        ti = tarfile.TarInfo(name=name); ti.size = len(data); ti.mtime = 0; ti.uid = 0; ti.gid = 0; ti.mode = 0o644
        tf.addfile(ti, io.BytesIO(data))

# (5) Deterministic structured JSONL observability telemetry (~5.0 MB)
rng = random.Random(36001)
services = ["api-gateway", "auth-svc", "billing-worker", "search-leaf", "cache-proxy", "ingest-pipe"]
endpoints = ["/v1/search", "/v1/checkout", "/v1/session", "/v2/metrics", "/v1/events", "/healthz"]
regions = ["eu-west-1", "us-east-1", "ap-northeast-1"]
statuses = [200, 200, 200, 200, 200, 201, 204, 304, 400, 404, 429, 500, 503]
with open("/tmp/corpus-e36b/telemetry.jsonl", "w") as fh:
    ts = 1766300000_000
    for i in range(21000):
        ts += rng.randint(1, 50)
        rec = {
            "ts_ms": ts, "trace_id": f"{rng.getrandbits(128):032x}", "span_id": f"{rng.getrandbits(64):016x}",
            "service": rng.choice(services), "region": rng.choice(regions), "endpoint": rng.choice(endpoints),
            "status": rng.choice(statuses), "lat_us": int(rng.expovariate(1/3500) + 120),
            "bytes_in": rng.randint(64, 8192), "bytes_out": rng.randint(128, 65536),
            "cache_hit": rng.random() < 0.72, "retries": 0 if rng.random() < 0.94 else rng.randint(1, 3),
        }
        fh.write(json.dumps(rec, separators=(",", ":")) + "\n")

# (6) Deterministic SQLite 3 database (~4.5 MB, real B-tree pages + mixed text/numbers/blobs)
db_path = "/tmp/corpus-e36b/catalog.sqlite"
words = open("/tmp/moby.txt", errors="ignore").read().split()[:4000]
conn = sqlite3.connect(db_path)
conn.execute("PRAGMA page_size = 4096")
conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, sku TEXT, category TEXT, price REAL, stock INT, desc TEXT, payload BLOB)")
conn.execute("CREATE INDEX idx_cat ON items(category, price)")
cats = ["compute", "storage", "network", "sensor", "power", "thermal", "firmware", "optics"]
rows = []
for i in range(1, 24001):
    desc = " ".join(rng.choices(words, k=rng.randint(8, 18)))
    blob = rng.randbytes(rng.randint(16, 48))
    rows.append((i, f"SKU-{i:06d}-{rng.choice(cats)[:3].upper()}", rng.choice(cats), round(rng.uniform(1.5, 999.9), 2), rng.randint(0, 5000), desc, blob))
conn.executemany("INSERT INTO items VALUES (?,?,?,?,?,?,?)", rows)
conn.commit()
conn.close()
PY

ls -lh /tmp/corpus-e36b
cd /tmp/corpus-e36b
sha256sum * > /out/corpus-e36b/SHA256SUMS
for f in *; do
  zip -q -j -X "/out/corpus-e36b/${f}.zip" "$f"
done
ls -lh /out/corpus-e36b

echo "=== 4. Docker timing & round-trip check on non-Silesia corpus (F, Z-pgo-v3, P) ==="
python3 - <<'PY'
import glob, hashlib, os, subprocess, time, zlib

files = sorted(glob.glob("/tmp/corpus-e36b/*"))
originals = [open(f, "rb").read() for f in files]
print(f"Corpus total uncompressed: {sum(len(x) for x in originals)/1e6:.2f} MB ({len(files)} files)")
streams = []
for f, data in zip(files, originals):
    s = "/tmp/" + os.path.basename(f) + ".z"
    open(s, "wb").write(zlib.compress(data, 6))
    streams.append(s)

pairs_c = [w for f in files for w in (str(os.path.getsize(f)), f)]
pairs_d = [w for s in streams * 6 for w in (str(os.path.getsize(s)), s)]
arms = {
    "F": ["/work/data-template/experiments/34-rattle-zlib-energy/drivers/rattle-faster"],
    "G_v3": ["/tmp/pgo/zlib-rs-pgo-v3"],
    "P": ["python3", "-B", "/work/data-template/experiments/34-rattle-zlib-energy/drivers/py_zlib.py"],
}
for lvl in (1, 6, 9):
    for name, head in arms.items():
        t0 = time.monotonic()
        r = subprocess.run(head + ["compress-zlib", str(lvl)] + pairs_c, capture_output=True, check=True)
        dt = time.monotonic() - t0
        calls = [tuple(map(int, l.split())) for l in r.stderr.decode().splitlines() if len(l.split()) == 2]
        # verify round-trip
        o = 0
        for (_, n), ref in zip(calls, originals):
            assert zlib.decompress(r.stdout[o:o+n]) == ref
            o += n
        assert o == len(r.stdout)
        print(f"  L{lvl} {name:4s}: wall={dt:.3f}s call={sum(c[0] for c in calls)/1e9:.3f}s out={o} B (round-trip OK)")

d_expect = hashlib.sha256(b"".join(originals) * 6).hexdigest()
for name, head in arms.items():
    t0 = time.monotonic()
    r = subprocess.run(head + ["decompress-zlib", "6"] + pairs_d, capture_output=True, check=True)
    dt = time.monotonic() - t0
    assert hashlib.sha256(r.stdout).hexdigest() == d_expect
    calls = [tuple(map(int, l.split())) for l in r.stderr.decode().splitlines() if len(l.split()) == 2]
    print(f"  D6 {name:4s}: wall={dt:.3f}s call={sum(c[0] for c in calls)/1e9:.3f}s out={len(r.stdout)} B (sha256 OK)")
PY
echo "ALL_E36_PREP_OK"
