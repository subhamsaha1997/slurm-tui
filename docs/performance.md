# Performance and scaling (v0.11.0)

The workspace builds a read-only index of the existing run records. A background worker checks directory signatures and rereads changed or incomplete records. Project/experiment/run navigation uses the indexed snapshot; selected previews still read their own saved files. A missing or corrupt cache is rebuilt. No database or migration is necessary. The initial scan can take time on a large history, but the project list is usable while it loads. The cache is an atomic, versioned JSON snapshot at `$SLURM_TUI_STATE_DIR/cache/run-index-v1.json` (by default `~/.local/state/slurm-tui/cache/run-index-v1.json`). Large snapshots are not rewritten on every automatic refresh. The cache is not authoritative and is never used to authorize submissions, reuse, cancellation, or time changes.

## Usage

- `slurm-tui project index` shows cache information.
- `slurm-tui project index --rebuild` performs a full local metadata read and writes a fresh snapshot without contacting Slurm. Close/reopen the workspace to use it immediately.
- `r` inside a project requests a full scheduler refresh and local index rebuild. During an in-flight refresh, the explicit request is queued.
- `r` in the project list reloads the registry and local evidence; a concurrent worker may still be finishing. Normal project/tab switching and browsing remain available during synchronization. Configurations are loaded at startup and explicit project opening/reload; saved tab definitions may be cached until reloaded. Submission still rejects changed definitions and rechecks original job records.
- Increase `refresh_interval` in `[scheduler]` in `config.toml` (or use `SLURM_TUI_REFRESH=120`) to reduce polling.

Automatic sync uses the live queue first, skips already terminal accounting-confirmed history, and prioritizes active and newly absent jobs. Historical controller-confirmed terminal and unresolved accounting records are eligible at 300- and 120-second minimum intervals respectively, with a combined 50-ID budget per cycle ordered by oldest probe. The existing controller RPC budget remains unchanged. Explicit sync ignores the new automatic accounting budget, not the existing controller limits. No automatic submission or retry is introduced. A historical record can remain stale between checks; source timestamps remain visible.

## Benchmark

Run `python3 tests/scalability-benchmark.py --sizes 100 1000 10000` from the repository. It uses temporary synthetic data (20 projects, ten experiments each) and makes no Slurm requests. For 100,000 on-disk records, explicitly pass `--sizes 100000` only on suitable scratch storage; it creates many small files. Do not run large fixture creation on a busy login node.

Local development benchmark (median milliseconds, not Engaging measurements):

| Runs | Fresh project scan | Fresh registry scan | First index build | Warm indexed project | Warm indexed registry | Unchanged index refresh |
|---:|---:|---:|---:|---:|---:|---:|
| 100 | 2.999 | 12.479 | 18.996 | 0.002 | 0.016 | 0.410 |
| 1,000 | 27.246 | 81.957 | 266.837 | 0.002 | 0.017 | 4.707 |
| 10,000 | 277.160 | 698.487 | 1946.039 | 0.002 | 0.016 | 52.175 |

Warm lookup timings measure model operations, not terminal redraw or SSH latency. The fresh-scan columns use the authoritative readers retained in the new version; before the changes, the 10,000-run baseline was 272.482 ms for one project and 674.579 ms for the registry. Initial construction is intentionally more expensive because it indexes all projects. Startup cache decoding, directory signature checks, Bash reconciliation, and initial registry loading still scale with history size; the optimization eliminates repeated global record reads during navigation, not all filesystem work. Explicit CLI safety checks and full refreshes still read authoritative files. No 100,000-record on-disk or live Engaging benchmark has been certified.
