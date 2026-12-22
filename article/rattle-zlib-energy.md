# Does Formally Verified Code Cost More Energy? Measuring Rattle's `zlib` vs. Rust and Python

**TL;DR:** On bare-metal Linux (Intel Core i7-11700F, Intel RAPL package energy above idle, network off), [Rattle's](https://github.com/anthropics/rattle) formally verified `zlib` codec (`rattle-faster`) uses **44.5%–48.1% less CPU package energy above idle than profile-guided Rust (`zlib-rs`)** across levels 1, 6, 9, and decompression on a six-file corpus *outside* Silesia (`1.80×–1.93×`), and **72.0%–75.4% less than Python (`zlib 1.3`)** (`3.57×–4.06×`) — while producing **3.3%–18.1% smaller archives**. Turning proof checking off does not change runtime energy (`U/F = 1.007`, equivalent within ±3%). The entire energy cost of formal verification sits at **build time**: a clean proved build takes **26.1 kJ (`212 s`)** on 16 threads versus **233 J (`3.1 s`)** unproved (**94–139×**).

All raw measurements (`trials.jsonl`, `builds.jsonl`), experiment harnesses, Docker/chroot build recipes, and figure scripts are open and reproducible in [`github.com/chakib-belgaid/rattle-zlib-energy`](https://github.com/chakib-belgaid/rattle-zlib-energy).

---

## Why measure this?

Formal verification is usually framed as a correctness-versus-engineering-effort trade-off. When Anthropic released [Rattle](https://github.com/anthropics/rattle) with a `zlib` implementation verified down to x86-64 machine code, two empirical energy questions stood out:

1. **At run time:** Does a verified codec pay an energy tax compared to fast unverified codecs (`zlib-rs`, `miniz_oxide`, C `zlib 1.3` via Python) — and does that hold *off* the Silesia corpus Rattle was tuned on, across compression levels 1, 6, and 9, and against profile-guided optimization (PGO)?
2. **At build time:** How much energy does checking the proofs actually cost?

## Hardware and measurement protocol

Every run executed on a dedicated bare-metal Linux testbed (Intel Core i7-11700F Rocket Lake 8C/16T, kernel `7.0.0-44-generic`, `intel_pstate` active, `powersave`, EPP `balance_performance`, turbo and SMT enabled, network interfaces shut down during measurement).

- **Equal work, equal wall time (runtime runs E34 and E36b):** Each trial spawns a fresh driver process pinned to logical CPU 2 (harness on CPU 0) inside a fixed `6.0 s` window. Package energy (`package-0@intel-rapl:0`) is read at window start, process exit, and window end. Fixed windows capture the post-exit P-state/C-state ramp-down tail that active-only timing misses.
- **Paired blocks:** Every block contains one `6.0 s` idle reference window plus every `(driver, task)` trial in seeded random order (`12` blocks per run × `2` runs = `24` paired blocks, with a `60 s` cooldown between E36b runs). Primary metric: ratio of median package energy above each block's idle window, with 95% paired block-bootstrap intervals (`4,000` resamples). Decisions require both runs to pass independently.
- **Correctness checked out-of-window:** Every compression trial is round-trip decompressed via `zlib.decompress` *after* the `6 s` window closes. For E36b decompression, measured trials stream to `/dev/null` (eliminating the `37%` `/dev/shm` tmpfs write dilution observed in E34) while checking exit code, call count, and exact decompressed byte count; warmup trials write to `/dev/shm` and verify full `sha256`.

---

## 1. Runtime energy outside Silesia (E36b)

To test whether E34's Silesia level-6 result (`Z/F = 2.03×`) was an artifact of Silesia tuning or missing PGO on `zlib-rs`, E36b ran five drivers across four tasks (`L1 ×3`, `L6 ×2`, `L9 ×1`, `decompress ×8`) on a **6-file non-Silesia corpus (`30.60 MB` uncompressed/pass)**: a Linux x86-64 ELF binary (`python3.12`), Python stdlib source tar, Rust/Rattle source tar, Project Gutenberg English prose (*Moby-Dick* + *War and Peace*, no Dickens), synthetic JSONL observability logs, and a synthetic SQLite B-tree database.

`zlib-rs-pgo` (`G`) was trained strictly on E34's Silesia files (L1, L6, L9, decompress) so there is zero train/test overlap. Both E36b runs passed validity with `0 / 504` invalid measured trials and idle CV of `0.75%` and `0.49%` (end temperatures `28 °C` and `27 °C`).

![Rattle vs. profile-guided zlib-rs outside Silesia](../figures/fig1-e36b-rattle-vs-pgo.png)

| Task (`30.6 MB`/pass) | `zlib-rs` PGO / `F` | `zlib-rs` no-PGO / `F` | Python `zlib 1.3` / `F` | `F` energy reduction vs. PGO `zlib-rs` | `F` archive size vs. `zlib-rs` |
|---|---:|---:|---:|---:|---:|
| **Compress L1** (`×3`) | `1.802` `[1.771, 1.827]` | `1.797` | `4.064` | **−44.5%** | **−18.1%** |
| **Compress L6** (`×2`) | `1.928` `[1.909, 1.940]` | `1.938` | `3.593` | **−48.1%** | **−3.3%** |
| **Compress L9** (`×1`) | `1.893` `[1.882, 1.907]` | `1.847` | `3.749` | **−47.2%** | **−4.3%** |
| **Decompress** (`×8`) | `1.816` `[1.773, 1.852]` | `1.835` | `3.573` | **−44.9%** | `0.0%` |

*(Pooled ratios across 24 paired blocks; every single run independently exceeded the pre-registered `1.05` lower bound.)*

Three concrete takeaways fall out of E36b:

1. **Silesia tuning was not driving the `2×` gap.** Moving from Silesia L6 (E34: `Z/F = 2.032`) to six unseen non-Silesia file types (E36b: `Z/F = 1.938`, `G/F = 1.928`) narrowed the gap by less than 5%. Rattle `faster` stays roughly 2× more energy-efficient across L1, L6, L9, and decompression while writing smaller compressed outputs at every level.
2. **Silesia-trained PGO did not rescue `zlib-rs`.** `G/Z` stayed inside ±3% equivalence at L1 (`1.003`) and L6 (`0.995`), saved `1.0%` on decompress (`0.990`), and regressed L9 by **`+2.5%`** (`1.025`, `0.748 s` vs `0.717 s`).
3. **Removing tmpfs I/O dilution revealed a larger decompression lead.** Switching measured decompression output from `/dev/shm` (E34, `37%` harness overhead on `F`) to `/dev/null` (E36b, `19%` overhead) increased `Z/F` from `1.692` to **`1.835`** and `P/F` from `2.933` to **`3.573`**.

---

## 2. The AVX-512 speed-versus-power trade-off

Comparing `rattle-assembly` (`A`, using verified AVX-512 kernels) against portable `rattle-faster` (`F`) exposes why wall-clock speedups do not translate one-for-one into energy savings:

![Energy per pass across all five drivers and AVX-512 power trade-off](../figures/fig2-codecs-energy-and-power.png)

- **At level 6**, `rattle-assembly` cuts active time by **−16.0%** (`0.346 s` to `0.290 s`), **but draws +12.3% higher active power above idle** (`37.0 W` vs `33.0 W`). Almost two-thirds of the time speedup is spent on higher AVX-512 power, netting a **−5.7%** energy reduction (`A/F = 0.943 [0.934, 0.950]`, replicating E34's `0.949` on Silesia).
- **At levels 1 and 9**, `rattle-assembly` matches `rattle-faster` in runtime (`0.178` vs `0.179 s` at L1; `0.373` vs `0.373 s` at L9, byte-identical output) while drawing slightly more power (`+2.1%` / `+1.6%`), yielding **`+1.3%` to `+1.6%` more energy** than `rattle-faster`.

---

## 3. Where formal proofs actually cost energy (E34 + E35 v2)

Does turning proof checking off (`proved = False`) produce faster or lower-energy binaries? E34 tested both variants proved and unproved at run time, and E35 v2 measured the Bazel build energy on 16 threads in a tmpfs chroot (`n = 2` balanced builds per cell):

![Formal proofs cost energy at build time, not at run time](../figures/fig3-proofs-runtime-vs-build.png)

- **At run time (E34):** Proved and unproved `rattle-faster` are energy-equivalent (`U/F = 1.007 [0.999, 1.017]`, `11.35` vs `11.43 J` on Silesia L6, identical `.text` size of `256,128 B`). For `rattle-assembly`, setting `proved = False` makes Rattle *worse* (`V/A = 1.66×`), purely because Rattle's Bazel rules ignore `--processor` on unproved builds (`rattle/bazel/proofs.bzl:299`) and silently drop AVX-512.
- **At build time (E35 v2):** Almost all clean-build energy goes to proof checking. A clean proved build of `rattle-faster` consumes **26,088 J** above idle (`212.3 s` wall, `2,071 s` CPU across 16 threads) versus **233 J** (`3.1 s` wall, `14 s` CPU) unproved — a **93.5–138.9×** multiplier. Re-checking the 9 zlib crates after an edit costs **3,172 J** (`25.9 s` wall, `292 s` CPU). (Separately, the one-time bootstrap of the Rattle compiler itself took `141 min` and `712 kJ` gross package energy.)
- **Important framing:** Because the unproved `rattle-faster` binary is just as fast as the proved one at run time, the runtime energy savings come from **the codec's algorithm and code generation**, not from the proofs themselves. Formal proofs are a pure build-time energy cost (`~26 kJ` clean, `~3.2 kJ` proved crate re-check), which is small on a server workload scale — `26 kJ` is equivalent to roughly `2,200` Silesia L6 passes of the difference between `rattle-faster` and `zlib-rs` (or `~4,900` passes of E36b's `30.6 MB` corpus).

---

## Caveats and scope limits

1. **One machine, RAPL package domain only:** All numbers come from one desktop Intel Core i7-11700F (`powersave`, `balance_performance`, turbo and SMT on, recorded not locked). Measurements cover Intel RAPL `package-0` (and nested `core` for diagnostics) — no DRAM RAPL, no wall-socket power, and no multi-threaded scaling.
2. **E35 incremental unproved omitted (erratum):** E35 v2's raw `builds.jsonl` also contains unproved incremental builds triggered by appending comments (`// e35 nonce <n>`). Post-run inspection proved that stripped comments hit Bazel's action cache and skipped final O3 codegen/linking (`0.188 s` / `12 J`, `3 action cache hit`), artificially inflating the unproved incremental ratio. We omit that number here and keep the raw data intact in the repository for transparency.
3. **Rust build energy not measured:** E35 measured Rattle proved vs. Rattle unproved, not a clean `rustc -O3 -Clto` build of `zlib-rs` on the same machine.
4. **PGO instrumentation path:** `zlib-rs-pgo` was instrumented under `x86-64-v3` on Silesia and compiled for `target-cpu=rocketlake` (zero LLVM profile warnings), so AVX-512-only leaf functions in `zlib-rs` were not directly profiled.
5. **Decompress harness floor remains:** Even with `/dev/null` output, E36b `rattle-faster` decompression still spends `19%` of its active time (`0.031` of `0.160 s`) in process launch, 64 MB buffer touch, and reading `78 MB` of compressed streams from `/dev/shm` — making the measured `1.82×–1.84×` energy ratio slightly conservative relative to the `1.92×` codec call-time ratio.

---

## Reproducibility and raw data

Everything required to audit these numbers or regenerate every chart from raw hardware logs is published at:

- **Public repository:** [`https://github.com/chakib-belgaid/rattle-zlib-energy`](https://github.com/chakib-belgaid/rattle-zlib-energy)
- **Raw runs:** `results/20261220-{025400,031705}-34-rattle-zlib-energy/`, `results/20261220-035119-35-rattle-build-energy-v2/`, `results/20261222-{012201,015302}-36b-rattle-zlib-robustness/`
- **One-command verification:** `python3 -B -m unittest discover -s tests -v` (checks raw trial integrity, byte-identical reproduction of all three analysis reports, and sanitized metadata) and `uv run --with matplotlib python3 -B scripts/make_figures.py` (reproduces all three figures).
