# Quickstart: three dependent jobs

Follow the [first-project tutorial](../../README.md#2-run-your-first-project). Copy experiments.toml into a new writable project directory and adapt the partition/account/QoS to your cluster.

The first and second experiments can run independently. The final experiment only runs after both succeed. Preview with `slurm-tui project plan`, submit explicitly with `slurm-tui project run --yes`, and inspect `slurm-tui project status --refresh`. The workloads only require shell utilities. No outputs other than normal job logs are created.
