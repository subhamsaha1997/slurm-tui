# slurm-tui

A small Bash-based experiment manager for MIT ORCD Engaging. Run it on a **login node**, not on a compute node and not on your local workstation. It uses the cluster's existing Slurm CLI. No Python, package installation, root privileges, or persistent process is needed.

## Quick start

Copy `slurm-tui-0.1.0.tar.gz` from your workstation (replace the username and path as needed):

```sh
scp slurm-tui-0.1.0.tar.gz YOUR_MIT_KERBEROS@orcd-login.mit.edu:~/
ssh YOUR_MIT_KERBEROS@orcd-login.mit.edu
cd ~
tar -xzf slurm-tui-0.1.0.tar.gz
~/slurm-tui/bin/slurm-tui doctor
```

If doctor passes, optionally make the command available for the current shell:

```sh
export PATH="$HOME/slurm-tui/bin:$PATH"
cd ~/your-project
slurm-tui
```

Add that export to `~/.bashrc` if desired. No install script is needed. For a direct launch from your workstation, `ssh -t YOUR_MIT_KERBEROS@orcd-login.mit.edu '~/slurm-tui/bin/slurm-tui'` also works. Run `doctor` on the cluster before relying on the application. Bash 4.2+ and ordinary Linux utilities are expected; `less`, `jobstats` and your editor are optional.

## TUI workflow

1. Start in your project directory. The default screen is **Active jobs**, showing all your jobs currently known to Slurm.
2. Press `n` to create a job. Select a field with `j/k` or the arrow keys, press Enter to edit, and use `E` for multiline command/setup editing in `$EDITOR` (an executable name or path, not a command with arguments). Blank retains the value; `!` clears it.
3. Choose a resource profile with `p`, then customize the fields. Use absolute directory paths, not `~` or shell variable expressions. A command can be `make simulation`, `python simulate.py --seed 7`, or a shell fragment; the setup field can load modules or activate an environment. Use `srun` or the MPI launcher as appropriate for distributed jobs. Asking for more CPUs does not make your code parallel.
4. Press `v` to preview the generated script and scheduler arguments. `T` uses `sbatch --test-only` for optional scheduler-side validation; it does not submit a job. Neither validation method guarantees the workload itself will run correctly.
5. Press `w` to save a named reusable template, or `s` to submit after confirming. The new job is recorded automatically.
6. On the active screen, select a job, then Enter for details, `o/e` for saved stdout/stderr, `u` for ORCD `jobstats` if available, or `c` for confirmed cancellation. `C` clones a previously tracked job into the editable form, without submitting it automatically.
7. Use `h` for history, `/` to filter the current list, `t` for templates, `p` for live partition details, `r` to refresh, `?` for help, and `q` to exit. `g/G` jump to the first/last item. `less` is used when available (`F` follows a growing log, Ctrl-C stops following, `q` returns).

The TUI requires an interactive terminal (SSH `-t` if launching directly). A terminal at least 80 columns by 24 rows is recommended. Long lines are truncated in the list; Enter reveals full details. Press `q` to leave the application at any time; Slurm jobs keep running.

## Engaging profiles

These are **editable starting points**, not hard-coded entitlement checks:

| Profile | Partition | Initial walltime | GPU default |
|---|---|---|---|
| cpu | mit_normal | 01:00:00 | none |
| quick | mit_quicktest | 00:10:00 | none |
| gpu | mit_normal_gpu | 01:00:00 | 1, generic |
| preemptable | mit_preemptable | 12:00:00 | none |

All start with one node, one task, one CPU per task and 4G memory per node; applying a profile to an existing spec changes partition, walltime, GPU request and requeue setting only. `--gpus` specifies total GPUs, or `l40s:1` for a typed request. Supply your actual group partition, account and QoS when needed. The resource view shows what Slurm reports, not a guarantee of access or immediate availability. Slurm makes the final admission decision. The preemptable profile defaults to **no requeue**; explicitly enable requeue only if your code can safely restart. Requeue does not implement checkpoints.

Reference: [ORCD scheduler overview](https://orcd-docs.mit.edu/running-jobs/overview/), [resource requests](https://orcd-docs.mit.edu/running-jobs/requesting-resources/), [application analysis](https://orcd-docs.mit.edu/running-jobs/application-analysis/).

## CLI examples

The same backend is available without a TUI. `submit` and `clone` **only preview by default**; use `--yes` for actual submission or `--test` for scheduler validation. Options are evaluated left to right: apply a profile or template before individual overrides.

```sh
# From the project directory, preview a small batch job
slurm-tui submit --profile quick --name smoke --command 'hostname; date'

# Optional validation, no job launched
slurm-tui submit --profile quick --name smoke --command 'hostname; date' --test

# Submit when ready
slurm-tui submit --profile quick --name smoke --command 'hostname; date' --yes

# Save and reuse a numerical simulation template (edit resources as needed)
slurm-tui template-save simulation --profile cpu --name simulation \
  --cpus 8 --memory 16G --time 04:00:00 --command 'make simulation'
slurm-tui submit --template simulation --name simulation-01 --yes

# GPU example: adapt environment setup to your own cluster environment
slurm-tui submit --profile gpu --name training --cpus 4 --memory 16G \
  --setup 'module load miniforge' --command 'python train.py' --yes

# Queue, sync, and export a plain-text history
slurm-tui jobs
slurm-tui sync
slurm-tui history > history.tsv
slurm-tui show 12345
less "$(slurm-tui log 12345 out)"
slurm-tui clone 12345 --name simulation-02 --command 'make simulation' --yes
```

`--setup-file PATH` and `--command-file PATH` read shell fragments from files. The setup and workload run in a generated Bash script on the compute node, with `set -e` and `set -o pipefail`. They are not evaluated by the TUI. Edit shell code only if you trust it. Module availability and Conda activation depend on your environment; adapt the setup field accordingly. Templates are full job specifications, including working directory and output settings; use `--directory "$PWD"` to reuse one in another project. Template names are unique; create a new name to revise a template or edit its plain-text field files when the tool is not running.

## Persistent records and storage

Defaults honor the XDG base directories. Override with `SLURM_TUI_STATE_DIR` and `SLURM_TUI_CONFIG_DIR` if needed (absolute paths only). Use the same state directory across logins for a single cluster.

```text
~/.config/slurm-tui/templates/<template>/<field>
~/.local/state/slurm-tui/
  jobs/run-YYYYMMDD-HHMMSS-XXXXXX/
    spec/<field>       # original request (one plain text file per field)
    job.sh             # generated workload
    submit.sh          # exact shell-quoted sbatch invocation, for reference
    submit.stdout      # original scheduler acknowledgement
    submit.stderr      # submission diagnostics
    job_id             # confirmed numeric Slurm ID
    cluster_response   # original sbatch --parsable response
    submitted          # local submission timestamp
    status.tsv         # state, start, end, elapsed, exit code
    events.tsv         # timestamps of observed state transitions
    output_dir         # actual output directory
    logs/              # stdout/stderr by default
  cache/               # recent scheduler data, timestamps and errors
```

Keep state in your home directory; do not put the job registry on scratch storage. Default stdout/stderr is also stored in the per-run home record. For verbose logs, set `--output "$HOME/orcd/scratch/slurm-logs"` (or another shared directory). Large simulation output should go to your chosen project or scratch location; the tool does not move application output automatically. Scratch data may be lost and should not be treated as a backup. Stdout and stderr use `slurm-%j.out` and `slurm-%j.err` and append on requeue. Do not put `%`, tabs or newlines in path fields.

`history` returns a TSV table without querying Slurm; use `sync` first for the latest status. History is derived from the saved per-run records; it is not lost when Slurm purges old accounting entries **after they have been synchronized**. If jobs finish while you are disconnected, their completion time comes from `sacct`, not the time you reopen the tool. If accounting is unavailable, delayed, or purged before reconciliation, the tool cannot determine a reliable completion time. `AWAITING_ACCOUNTING` means a tracked job is absent from the queue but has no final accounting confirmation. A queue/accounting command failure preserves existing records rather than claiming success.

By default the active/history/template screens refresh at a 30-second cadence while the TUI is open; queue queries are batched, accounting requests are grouped (50 IDs at a time) for nonfinal records absent from the queue, and utilization/partition queries are on demand. Set `SLURM_TUI_REFRESH` to an integer of at least 15 seconds if needed. No daemon runs when the TUI is closed. Event logs reflect observed transitions, not a complete offline execution trace. Job history includes only submissions through this tool; externally submitted jobs appear in the live queue but are not adopted or cloned automatically.

### Interrupted submission and stale locks

The spec and submission files are saved before `sbatch`. If acknowledgement is lost, a `SUBMITTING` or `SUBMISSION_UNCERTAIN` record remains, with no assumed job ID. **Do not resubmit blindly.** Inspect `squeue`, `sacct`, and the saved scheduler output; if you can positively identify the accepted job ID, run:

```sh
slurm-tui recover run-YYYYMMDD-HHMMSS-XXXXXX 12345
slurm-tui sync
```

Recovery is manual and does not verify ownership/identity of the supplied ID. A short-lived directory lock prevents overlapping submit/sync writes on shared storage. If a machine crashes or is killed, the lock can remain. Only after confirming no process on any login node is writing to the state directory, remove the empty `~/.local/state/slurm-tui/.lock` (or the override path) with `rmdir`. Never remove the state directory to unlock it.

## Testing and scope

```sh
bash tests/test.sh
```

The test suite uses temporary state and mocked Slurm executables, and never submits real jobs. Version 0.1 implements single batch-job submission, templates, cloning, dependency requests, monitoring, history, output viewing, resource discovery, and optional utilization viewing. It is not yet a full Slurm workflow engine: job arrays/parameter sweeps, detailed per-attempt accounting, interactive allocations, Git provenance, account-specific quota enforcement, automatic resource recommendations and multiple cluster routing are deferred. Array jobs submitted elsewhere may be displayed in the live queue but are not imported into history. The tool assumes a single cluster and that numeric IDs are not reused while a record is unresolved; it is not designed for federated Slurm accounting. Final records are treated as final, except a PREEMPTED job with requeue enabled remains eligible for reconciliation. An externally requeued terminal job may require manual investigation. `jobstats` availability varies with node and job. The application has not been exercised against a real Engaging account; run `doctor`, then a quick test job before production use.

## Source tree

- `bin/slurm-tui`: entry point
- `lib/core.sh`: configuration, record storage, submission, scheduler synchronization
- `lib/ui.sh`: ANSI TUI and command-line routing
- `tests/test.sh`: mock integration tests

All files are ordinary Bash and text. Copy or clone the directory to a new location and run the entry point directly. The state lives separately, so source upgrades do not overwrite historical records.
