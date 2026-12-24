# E39: what predicts the energy of checking a Rattle proof?

**Short answer: CPU time does. Proof size and the checker's own step counts are only rough guides.**

On [Hacker News](https://news.ycombinator.com/item?id=51032975), sujayakar from the Rattle team asked whether the energy of proof checking can be profiled "without it necessarily being just lines of proof code", and suspected that checking time "doesn't have a simple relationship to the size of the proof". E39 measures joules per check for 150 single proof files and asks what predicts them.

![Joules per check against proof size, checker steps and CPU time](../../figures/fig4-e39-check-energy.png)

## Results

Error is the median of |predicted / measured − 1| over files, each predicted from a fit to all the other files.

| Predictor of joules per check | Run 1 (149 files) | Run 2 (150 files) |
|---|---:|---:|
| Size (characters) | 24.7% | 23.9% |
| Checker steps (elaboration + kernel) | 21.3% | 20.9% |
| Elaboration and kernel steps as two predictors | 18.7% | 18.6% |
| Size and both step counts together | 10.5% | 10.4% |
| **CPU time × one constant** | **1.20%** | **1.22%** |

- **CPU time.** Each CPU second costs about 34.4 J of package energy above idle (10th to 90th percentile over files: 33.8 to 35.4 J). The 1.2% error is about the difference between the two runs for the same file (median 1.13%). CPU time and joules come from the same windows, so as a check made after seeing the data, one run's CPU time was used to predict the other run's joules: 1.10% median, 8.2% at worst.
- **Size and steps.** Neither has a fixed price. Between the 10th and 90th percentile (run 2), files cost 0.071 to 0.163 J per 1,000 characters and 0.018 to 0.049 J per 1,000 steps.
- **Why time works here.** The core ran at a steady 4.88 to 4.89 GHz, so power barely changed from file to file.

### Pre-registered rules

The rules, sample and analysis were fixed in a private lab notebook before any energy was measured, so that order cannot be checked from this repository.

| Rule | Outcome |
|---|---|
| Steps beat size: size error minus steps error, 95% bootstrap interval wholly above 10 points in both runs | **No.** 3.4 points [−3.0, 10.3] and 3.1 points [−1.6, 8.8]. Both intervals contain zero. |
| CPU time is enough: median error at most 5% in both runs | **Yes.** 1.20% and 1.22%. |

"No" was the expected outcome of the first rule. A pilot that timed only the checker's internal elaboration and kernel phases had shown a gap of 22.8 points. Timing whole checks cut it to 5.4 points over all 321 usable files and 2.9 on the drawn 150 ([pilot report](../../results/reports/pilot-gap-39-check-energy.txt)). The rule was kept as it was.

## Method

- **Subject.** AnTT, Rattle's proof checker, from [`anthropics/rattle`](https://github.com/anthropics/rattle) at `3237c1496bb7566637d2bacf51c67d8c984d4e56`, checking files of its `sep`, `typing`, `ownership` and `triples` libraries.
- **Sample.** 349 files; 321 usable (no child modules, and copies check with the original's exact step counts); 252 with at least 1 ms of elaboration and kernel time in the pilot; 150 drawn at random in proportion to library and size. The list is [`files.json`](files.json).
- **Joules per check.** One process pinned to one core checks N copies of a file in a 5 s window, then 2N copies in another. The energy difference divided by N is the cost of one check. Start-up, import loading and idle power cancel out, so this is energy above idle.
- **Protocol.** Two runs of about 57 minutes. In each, every file was measured in two blocks, in random order, with the network off.
- **Size** is the characters of non-blank, non-comment lines. **Steps** are the elaboration and kernel steps that AnTT reports, which its documentation calls machine-independent. The same documentation says not to add the two, as they are different units, so they are also reported apart.

## Limits

- One core of one desktop CPU (i7-11700F) at a steady clock. The CPU-time result does not carry over to multi-threaded builds, other clock speeds or other machines without a new measurement.
- Whole files, not functions inside the checker. That a CPU profiler would also split the energy correctly by function is likely but untested.
- Files below 1 ms of checking are left out: each would need thousands of copies.
- Copies in one process share warm caches and a warm allocator, so the first check of a file costs more than this.
- RAPL package and core domains only, no DRAM.
- Tactic and explicit proofs of the same statement were not compared.
- One file (`RattleSep.Statements.Effects`) is missing from run 1. In one window the checker stopped with exit code 3, which its documentation gives as a limit being met, on 1 of 40 identical copies. The same file passed in its other block and in run 2. The cause is unknown.

## Reproduce

From the repository root, standard library only:

```bash
python3 -B scripts/analyze_e39.py \
  results/20261224-144019-39-rattle-check-energy \
  results/20261224-153822-39-rattle-check-energy
```

- [`scripts/audit_e39.py`](../../scripts/audit_e39.py) recomputes the main numbers from the raw windows without that script, and lists the excluded windows.
- [`scripts/plot_e39.py`](../../scripts/plot_e39.py) redraws the figure as SVG.
- Saved output: [analysis](../../results/reports/analysis-39-check-energy.txt), [audit](../../results/reports/audit-39-check-energy.txt), [per-file values](../../results/reports/per-file-39-check-energy.csv).

To measure again you need a Linux machine with Intel RAPL and `perf`, and root. The checker binary and the packed libraries (21 MB) are not in git:

1. Build AnTT with [`tools/e39-build/lab-build-antt.sh`](../../tools/e39-build/lab-build-antt.sh), then put the result here as `antt.xz`.
2. Pack the libraries with [`tools/e39-build/pack-corpus.sh`](../../tools/e39-build/pack-corpus.sh) into `corpus.tar.xz` here.
3. Run `run.py` as root, with `WATTCH_OUT` set to an output folder and `WATTCH_PARAMS` to the `[params]` table of `experiment.toml` as JSON.

[`SHA256SUMS`](SHA256SUMS) pins the two archives that were used. A rebuild has the same contents but not necessarily the same bytes; if your binary differs, set `antt_sha256` to an empty string.
