# Rattle zlib Energy: Verified Code, Proof Checking, and Runtime Cost

Reproducibility repository for the bare-metal CPU package energy experiments measuring [Anthropic's Rattle](https://github.com/anthropics/rattle) verified `zlib` codec (commit `3237c1496bb7566637d2bacf51c67d8c984d4e56`) against Rust (`zlib-rs` with and without PGO, `miniz_oxide`) and Python (CPython 3.12 calling system C `zlib 1.3`), with formal proof checking enabled and disabled. A follow-up experiment (E39) measures what predicts the energy of checking a single proof file.

- **Article (publish-ready Markdown with TL;DR and figures):** [`article/rattle-zlib-energy.md`](article/rattle-zlib-energy.md)
- **E39, what predicts proof-checking energy:** [`experiments/39-rattle-check-energy/`](experiments/39-rattle-check-energy/)
- **Generated figures:** [`figures/`](figures/)
- **Raw measurements (`trials.jsonl`, `builds.jsonl`, `summary.json`, sanitized `index.json`):** [`results/`](results/)

## Key results (Intel Core i7-11700F, Linux 7.0, Intel RAPL `package-0`)

| Experiment | Scope | Headline finding (package energy above idle) |
|---|---|---|
| **E36b** | 6 non-Silesia files (`30.6 MB`/pass), L1 / L6 / L9 / Decompress, 2 runs × 12 paired blocks (`0/504` invalid) | `rattle-faster` uses **44.5%–48.1% less** excess energy than PGO `zlib-rs` (`1.80×–1.93×`) with **3.3%–18.1% smaller** archives, and **72.0%–75.4% less** than CPython/`zlib 1.3` (`3.57×–4.06×`), with archives 3.8% smaller to 0.2% larger. |
| **E34** | 6 Silesia files (`61.7 MB`/pass), L6 + Decompress, 2 runs × 12 paired blocks (`0/360` invalid) | At L6, turning proof checking off does not change `rattle-faster` runtime energy (`U/F = 1.007 [0.999, 1.017]`, `EQUIVALENT`); decompress is provisional. For `rattle-assembly`, `proved = False` ignores `--processor` (`proofs.bzl:299`) and drops AVX-512 (`V/A = 1.66×`). |
| **E35 v2** | Bazel build of `rattle-faster`, 16 threads, tmpfs, `n = 2` builds/cell | Clean proved build costs **26,088 J** (`212.3 s`) vs **233 J** (`3.1 s`) unproved (**93.5–138.9×**). The proved build also re-checks Rattle's logic and standard library. A proved rebuild after a comment-only edit costs **3,172 J** (`25.9 s`), without the final compile and link. See the erratum below. |
| **E39** | 150 AnTT proof files, one core, N vs 2N copies per 5 s window, 2 runs (`2/600` and `0/600` invalid windows) | CPU time × one constant predicts joules per check within **1.2%** (median, held-out files). Proof size misses by **24–25%**, the checker's step counts by **21%**, both together by about 10%. [Write-up](experiments/39-rattle-check-energy/). |

## Reproduce every table, report, and figure

All analysis scripts use the Python 3 standard library only.

```bash
# 1. Run integrity, reproducibility, and hygiene checks
python3 -B -m unittest discover -s tests -v

# 2. Recompute E34, E35, E36b, and E39 reports directly from raw JSONL files
python3 -B scripts/analyze_e34.py \
  results/20261220-025400-34-rattle-zlib-energy \
  results/20261220-031705-34-rattle-zlib-energy

python3 -B scripts/analyze_e35.py \
  results/20261220-035119-35-rattle-build-energy-v2 \
  --e34 results/20261220-025400-34-rattle-zlib-energy \
        results/20261220-031705-34-rattle-zlib-energy

python3 -B scripts/analyze_e36b.py \
  results/20261222-012201-36b-rattle-zlib-robustness \
  results/20261222-015302-36b-rattle-zlib-robustness

python3 -B scripts/analyze_e39.py \
  results/20261224-144019-39-rattle-check-energy \
  results/20261224-153822-39-rattle-check-energy

# 3. Regenerate figures 1 to 3 (PNG + SVG) and figure 4 (SVG)
uv run --with matplotlib python3 -B scripts/make_figures.py
python3 -B scripts/plot_e39.py \
  results/20261224-144019-39-rattle-check-energy \
  results/20261224-153822-39-rattle-check-energy \
  figures/fig4-e39-check-energy.svg
```

## Repository structure

- `article/rattle-zlib-energy.md` — full write-up with TL;DR, figures, methodology, and caveats.
- `experiments/` — exact frozen `run.py`, `experiment.toml`, `SHA256SUMS`, `CORPUS-SOURCES.txt`, `BUILD-INFO-*.txt`, and `UNPROVED.diff` for E34, E35 v2, and E36b, and the harness, `files.json` and write-up for E39. Prebuilt x86-64 binaries and compressed corpus archives (~35 MB, plus 21 MB for E39) are omitted from git and reproducible from `tools/` + pinned checksums.
- `tools/` — Docker and chroot build scripts (`build-rust-drivers.sh`, `lab-build-rattle.sh`, `lab-build-drivers.sh`, `build-e36-artifacts.sh`) the C/Rust benchmark drivers (`tools/drivers/`), and the E39 build, sampling and pilot scripts (`tools/e39-build/`).
- `results/` — raw per-trial `trials.jsonl` (E34, E36b, E39), per-build `builds.jsonl` (E35 v2), `summary.json`, `stderr.log`, and `index.json` (with the local LAN IP redacted to `<redacted-lan-ip>`; all measurement fields unmodified). Saved script outputs live in `results/reports/`.
- `scripts/` — standalone analysis scripts, `audit_e39.py`, `make_figures.py` and `plot_e39.py`.
- `figures/` — publication PNG and SVG charts.
- `tests/` — automated reproducibility and release-hygiene tests (run in GitHub Actions CI).

## Transparent erratum (E35 incremental unproved)

In E35 v2, incremental builds were triggered by appending a comment (`// e35 nonce <n>`) to the 10 `.rt` crate roots. Inspection of `results/20261220-035119-35-rattle-build-energy-v2/r001/builds.jsonl` after the run showed that comments were stripped into identical post-parse artifacts, so Bazel's action cache **skipped the final whole-program O3 compile/link step** in both proved and unproved incremental builds (`U incremental` finished in `0.188 s` / `12 J` with `3 action cache hit` and never emitted `Running the build step`).

- **What stands:** E35 clean proved (`26,088 J`, `212.3 s`), clean unproved (`233 J`, `3.1 s`, `93.5–138.9×`), and proved incremental proof-checking of the 9 zlib crates (`3,172 J`, `25.9 s`).
- **What is excluded:** We do **not** cite `U incremental = 12 J` or `P/U = 256–296×` as a real code-edit incremental rebuild ratio. The raw `builds.jsonl` and `analyze_e35.py` output are preserved verbatim for transparency.

## License

Experiment harnesses, analysis scripts, and article text are released under the Apache-2.0 License ([`LICENSE`](LICENSE)). Third-party benchmark driver files under `tools/drivers/` retain their upstream Apache-2.0 notices (`RATTLE-LICENSE`).
