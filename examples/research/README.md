# Research example: Monte Carlo estimation of pi

Follow the [research example tutorial](../../README.md#4-define-your-own-experiments). Copy experiments.toml and simulate.py into a new project directory. Adjust the partition/account/QoS and ensure python3 is available on compute nodes.

The baseline and refined experiments use the same seed with 200,000 and 1,000,000 samples, respectively. Both print one JSON object to stdout with the seed, sample count, estimated pi, and computation time. The optional per-run progress file is updated atomically. No third-party packages or shared output files are required.

Run `slurm-tui project plan` to preview; after review, `slurm-tui project run --yes` submits both. Use `slurm-tui project runs` to obtain actual job IDs for comparisons and notebooks. This demonstrates named experiments, not automatic parameter sweeping. Very short workloads may finish before the TUI observes an intermediate progress report.
