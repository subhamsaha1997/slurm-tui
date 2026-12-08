# slurm-tui

A lightweight, keyboard-driven Slurm job and research experiment manager. Define experiments in TOML, submit dependency-aware jobs, browse their execution history, inspect logs and resource usage, and document your results from a terminal.

Designed for MIT ORCD Engaging and other single-cluster Slurm environments. The built-in resource profiles use MIT partition names; adapt them to your site. Inspired by [Yazi](https://yazi-rs.github.io/), with no dependency on Yazi.

**Current version: 0.11.0.** No pip installation, root privileges, or persistent background service required.

## Contents

- [Install](#1-install)
- [Run your first project](#2-run-your-first-project)
- [Navigate the workspace](#3-navigate-the-workspace)
- [Define your own experiments](#4-define-your-own-experiments)
- [Monitor and recover jobs](#5-monitor-and-recover-jobs)
- [Compare runs and record results](#6-compare-runs-and-record-results)
- [Single-job and Bash workflows](#7-single-job-and-bash-workflows)
- [Configuration and data](#8-configuration-and-data)
- [Troubleshooting and testing](#9-troubleshooting-and-testing)

## 1. Install

Run the application on your cluster's **login node**. Do not run compute-intensive workloads directly on that node.

Requirements:

- A Slurm account and access to the relevant partitions/accounts.
- Bash 4.2+ and standard Linux utilities, including GNU `timeout` for controller fallback.
- Slurm commands: `sbatch`, `squeue`, `sacct`, `scontrol`, `sinfo`, `scancel`. Resource analysis also uses `sstat` for running jobs.
- Python 3.11+ with `tomllib` and `curses` for the project workspace. The original Bash interface does not require Python.
- An interactive terminal (80×24 or larger recommended). Use SSH with a terminal allocated for the TUI.

### Clone and check the installation

On your workstation, log in to your cluster. For MIT Engaging:

```sh
ssh YOUR_MIT_KERBEROS@orcd-login.mit.edu
```

Replace the username and hostname as appropriate. On the login node:

```sh
cd "$HOME"
git clone https://github.com/subhamsaha1997/slurm-tui.git
export PATH="$HOME/slurm-tui/bin:$PATH"

slurm-tui --version
slurm-tui doctor
slurm-tui project doctor
```

Add the following line to your `~/.bashrc` to keep the command available on subsequent logins:

```sh
export PATH="$HOME/slurm-tui/bin:$PATH"
```

The project frontend first checks the current Python. If it is missing, too old, or lacks the required standard-library modules, slurm-tui automatically tries `module load miniforge` in a temporary shell and selects the resulting Python interpreter if it can run independently. This does not change your login shell or the inherited workload environment. An explicit `SLURM_TUI_PROJECT_PYTHON` takes precedence. If automatic discovery fails (for example, the site requires additional module-provided environment variables), load a suitable Python module manually and re-run `slurm-tui project doctor`, or use `slurm-tui bash`.

If the login node cannot reach GitHub, download the repository source archive on your workstation, transfer it with `scp`, extract it on the cluster, and run its `bin/slurm-tui` directly. No installation script is necessary.

### Update an existing installation

```sh
cd "$HOME/slurm-tui"
git pull --ff-only
slurm-tui --version
```

Your job records and preferences are stored separately from the source tree.

## 2. Run your first project

A **project** contains an `experiments.toml` file. An **experiment** is a reusable job definition. A **run** is a specific saved submission with its own Slurm job ID and immutable configuration.

The [quickstart example](examples/quickstart/experiments.toml) needs only shell utilities on the compute node. It defines two independent jobs and a third that runs after both succeed.

### Step 1: Check your partitions and copy the example

```sh
sinfo -o "%P %a %l"
slurm-tui resources

mkdir "$HOME/slurm-tui-demo"
cp "$HOME/slurm-tui/examples/quickstart/experiments.toml" "$HOME/slurm-tui-demo/"
cd "$HOME/slurm-tui-demo"
```

Use a new directory if that directory already exists. Open `experiments.toml` in your editor. The example uses `mit_quicktest`, one CPU, 1G of memory, and a five-minute wall-time limit. Change the partition and add your account or QoS if your site requires them. Visible partitions are not necessarily available to your account.

The complete example configuration:

```toml
schema_version = 1

[project]
name = "Slurm TUI Quickstart"

[defaults]
directory = "."
# MIT Engaging example; replace with a partition you can use.
partition = "mit_quicktest"
cpus = 1
memory = "1G"
time = "00:05:00"
requeue = false

[experiments.first]
command = "hostname; sleep 10; echo First completed; date"

[experiments.second]
command = "hostname; sleep 15; echo Second completed; date"

[experiments.final]
command = "echo Both prerequisites succeeded; date"
depends_on = ["first", "second"]
```

### Step 2: Preview the plan (no jobs submitted)

```sh
slurm-tui project register .
slurm-tui project list
slurm-tui project plan
```

Expected plan structure (abridged):

```text
Plan: 3 experiments; 3 NEW, 0 REUSE; no automatic retries.
first: SUBMIT; after successful: none
second: SUBMIT; after successful: none
final: SUBMIT; after successful: first, second
```

The first two jobs may execute concurrently if Slurm has resources. The final job receives an `afterok` dependency; it cannot run unless both prerequisites succeed.

### Step 3: Submit using either the CLI or TUI

**CLI:** after reviewing the plan, submit exactly once:

```sh
slurm-tui project run --yes
```

**TUI alternative:** instead of the preceding submission command, run `slurm-tui` inside the demo directory. Press `sa` (the keys `s`, then `a`) to review all experiments, and `y` to confirm. Press Esc to back out.

Do not use both submission methods for the same run.

### Step 4: Monitor and inspect results

```sh
slurm-tui project status --refresh
slurm-tui project runs
slurm-tui project plans
slurm-tui workspace
```

In the workspace, highlight the demo project, press `l` to enter, highlight an experiment and press `l` again to see its runs. Select a run and press `o` for stdout or `x` for stderr. Press `h` to go back.

Once the jobs finish, refresh with `r` or the status command. All three should be COMPLETED if the workloads succeed and final scheduler evidence is available. Actual queue wait times and accounting delays vary. Closing the TUI does not stop running jobs.

## 3. Navigate the workspace

Launch from anywhere with `slurm-tui workspace`. From a project directory, `slurm-tui` opens the project interface directly. Outside a project, the no-argument command opens the original Bash interface.

```text
Projects / My Project / baseline / Run 12345
 PARENT           CURRENT                  PREVIEW
 experiments      run artifacts            selected artifact
 baseline         Overview                 job state
 proposed         stdout                   elapsed / remaining
 validation       stderr                   saved configuration
                  Batch script
                  Configuration
                  Execution receipt
                  Run history
```

The active list is the middle column on wide terminals. Narrow terminals automatically hide panes. Navigate from projects to experiments to runs to run artifacts, just like folders and files. This is a schematic, not a screenshot.

### Default workspace keybindings

Two-character shortcuts are typed sequentially, not simultaneously. The following table describes the **modern** project keymap, not the separate Bash interface.

| Keys | Action |
|---|---|
| `h` / `l`, `j` / `k` | Parent / open, down / up |
| `gg` / `G`, Ctrl-D / Ctrl-U | First / last, half-page scrolling |
| `[` / `]` | Scroll preview |
| `/`, `n` / `N`, `f`, `,` | Search, next/previous match, filter, sort |
| `g[` / `g]` | Back / forward in tab navigation history |
| Space, `v` / `V`, Ctrl-A | Mark item, visual select/deselect, mark visible definitions |
| `ss` / `sa` / `sp` | Review selected / all submissions / preview plan |
| `sr` / `sc` / `st` | Edit and rerun saved job / cancel blocked job / time management |
| `a` / `ee` / `ex` | Create definition / edit definition / external TOML editor |
| `o` / `x` | Selected run's stdout / stderr |
| `tn` / `th` / `tl` / `tc` | Open tab / previous / next / close |
| `gm` / `gb`, `z`, `P` | Save/jump bookmark, global finder, projects |
| `dc` / `du` / `dn` / `de` | Compare / resource usage / notebook / report |
| `yy`, `C`, `r`, `I`, `J` | Copy/info picker, settings, refresh, diagnostics, journals |
| `:`, `?`, Esc, `q` | Command palette, active keybindings, cancel, quit |

Press a prefix such as `s`, `e`, `t` or `d` to see its available actions. Search/filter suggestions update as you type; Enter applies them, Esc cancels. For example, filter with `state:failed`. Marks hidden by filters are included in the submission review. Always inspect the scope before confirming.

In the log viewer, use `j/k` to scroll, `/` to search, `F` to toggle following, and `h` to return. The log window is bounded (64 KiB by default); open the actual file with a pager for earlier output.

## 4. Define your own experiments

### Create a new project

```sh
mkdir "$HOME/my-research"
cd "$HOME/my-research"
slurm-tui project init
```

This creates an example configuration without overwriting an existing file. Replace its commands, paths and resources with your own, or use `a` and `ee` in the workspace to create/edit definitions. In the typed editor, `b` opens the path/resource picker where supported, `m` edits multiline commands, and `S` reviews and saves. Saving does not submit.

### A real Python example

The [research example](examples/research/) is a self-contained Monte Carlo simulation with two named experiments, fixed seeds, different sample counts, JSON output to stdout and optional progress reports. It needs only Python 3's standard library on the compute node.

```sh
mkdir "$HOME/slurm-tui-research-demo"
cp "$HOME/slurm-tui/examples/research/experiments.toml" \
   "$HOME/slurm-tui/examples/research/simulate.py" "$HOME/slurm-tui-research-demo/"
cd "$HOME/slurm-tui-research-demo"
```

Review the partition and Python environment in `experiments.toml`, then:

```sh
slurm-tui project plan
slurm-tui project run --yes
slurm-tui project status --refresh
```

The simulation prints its estimate, sample count, seed and runtime. No third-party Python packages are needed. You can use its [progress reporting function](examples/research/simulate.py) in your own workload; progress instrumentation is entirely optional.

### Common resource fields

| Field | Example | Meaning |
|---|---|---|
| `directory` | `"./sim"` | Working directory relative to project root |
| `command` | `"python simulate.py"` | Trusted shell command executed on compute node |
| `partition` | `"mit_normal"` | Slurm partition (site-specific) |
| `account`, `qos` | `"mygroup"` | Optional site-specific allocation/QoS |
| `nodes`, `tasks`, `cpus` | `1`, `1`, `8` | Nodes, tasks, CPUs per task |
| `memory`, `time` | `"16G"`, `"04:00:00"` | Memory per node, total requested wall time |
| `gpus` | `1` or `"l40s:1"` | Optional GPU request |
| `environment` | `"research"` | Existing named environment profile |
| `depends_on` | `["baseline"]` | Experiment names that must succeed |
| `progress`, `requeue` | `true`, `false` | Optional progress, explicit Slurm requeue policy |

Values in `[defaults]` are inherited by all experiments. Individual definitions override defaults; one-run CLI overrides take precedence. The project schema validates fields and rejects dependency cycles. See [advanced configuration](docs/reference.md#project-configuration) for the complete list.

Requesting extra CPUs or GPUs does not automatically parallelize your workload; use an appropriate launcher and code.

### Select or modify one run

```sh
slurm-tui project plan baseline
slurm-tui project run baseline --set cpus=4 --set 'memory="8G"'
```

These commands only preview. Add `--yes` to the second command after review to submit. Selecting a dependent experiment includes its transitive prerequisites as new jobs unless explicitly reused. `--sequential` adds success dependencies between planned jobs.

## 5. Monitor and recover jobs

| Command | Purpose |
|---|---|
| `slurm-tui jobs` | Live queue, including jobs submitted elsewhere |
| `slurm-tui project status --refresh` | Reconcile and display project jobs |
| `slurm-tui project runs` | All saved runs in this project |
| `slurm-tui project plans` | Submission journals |
| `slurm-tui show JOB_ID` | Exact saved job details |
| `slurm-tui log JOB_ID out` | Print path to stdout (use `err` for stderr) |
| `slurm-tui project diagnostics` | Cached scheduler errors and unresolved records |

Replace `JOB_ID` with an actual ID from `project runs`. For example, read an entire log using `less "$(slurm-tui log JOB_ID out)"`.

The application uses the live queue, accounting and retained controller records. A local execution receipt records batch start and observed exit separately from scheduler confirmation. **AWAITING_ACCOUNTING is not proof of success or failure.** Inspect diagnostics and logs before taking recovery actions.

A dependent job may be blocked or cancelled when a prerequisite fails. No automatic retry occurs. To reuse a confirmed successful baseline when rerunning a downstream experiment:

```sh
# Replace 12345 with the matching successful baseline job ID.
slurm-tui project plan validation --reuse baseline=12345
slurm-tui project run validation --reuse baseline=12345 --yes
```

This example assumes your project defines both baseline and validation. Reuse requires a matching saved specification, confirmed successful exit, and compatible prerequisite IDs. See [recovery and reuse](docs/reference.md#recovery-and-reuse).

### Wall time

Select a run to view elapsed time and remaining time from the last scheduler observation. The preview warns when a running job has five minutes or less left. Estimates are labeled when the scheduler does not provide remaining time. `st` reviews the current limit and optionally requests a change after explicit confirmation. Increasing a running job's limit normally requires elevated Slurm privileges. The cluster decides; the application cannot bypass policy or revive an expired job.

## 6. Compare runs and record results

Use two actual IDs from the research example or another project. In the workspace, `dc` compares the selected run with another saved run; `du` opens resource usage; `dn` opens the research notebook; `de` opens a report preview.

```sh
slurm-tui project runs
# Replace 12345 and 12346 with your own saved job IDs.
slurm-tui project compare 12345 12346
slurm-tui project compare 12345 12346 --format markdown > comparison.md
slurm-tui project usage 12345 --refresh
slurm-tui project notebook 12345 --note "Baseline checked"
slurm-tui project notebook 12345 --add-tag baseline
slurm-tui project notebook 12345 --paper-result yes
slurm-tui project notebook 12345 --artifact comparison.md
slurm-tui project report --paper-only > research-results.md
```

Run comparisons use saved configurations, not today's TOML. Runtime ratios are observational, not proof that a resource change caused a speedup. Resource evidence depends on site accounting; missing measurements remain unknown. MaxRSS is the maximum reported step/task peak, not total job memory. Cached usage without `--refresh` does not query Slurm.

Notebook operations and report generation never submit jobs. Artifacts are references to existing files within the project, not copies. Git provenance and a dirty flag do not freeze code or input data.

## 7. Single-job and Bash workflows

For an ordinary job without a TOML project, use the original interface:

```sh
slurm-tui bash
```

Press `n` to create a job, Enter to edit fields, `v` to preview, `s` to review and confirm submission. Press `?` for the Bash-specific shortcuts.

Or use the CLI (change the partition to one you can access):

```sh
slurm-tui submit --partition mit_quicktest --name hello \
    --cpus 1 --memory 1G --time 00:05:00 --command 'hostname; date'
```

Append `--test` for Slurm validation or `--yes` to submit after reviewing. See the [Bash reference](docs/reference.md#original-bash-tui-workflow) for templates, environments, historical reruns and filesystem completion.

## 8. Configuration and data

Register existing projects with `slurm-tui project register /path/to/project`, list them with `slurm-tui project projects`, or discover projects from saved job records using `slurm-tui project import-history`. To remove a project, press `P` (or navigate back with `h`) to open the Projects list, highlight it, press `d`, and confirm with `y`. The project is unregistered and any open tab for it is closed; its files, experiment history, logs, notebooks and running jobs are preserved. Missing or invalid project configurations can also be removed. If you remove the currently open project and leave the picker without selecting another, the workspace exits. You can also use `slurm-tui project unregister PATH --yes` from the CLI.

To restore a removed project, run `slurm-tui project register PATH`. Opening it directly from its directory, opening a saved bookmark, or importing its history can register it again. Removal is not permanent deletion.

Default locations:

| Path | Contents |
|---|---|
| `~/.config/slurm-tui/` | Profiles, preferences, keymaps, themes, bookmarks |
| `~/.local/state/slurm-tui/jobs/` | Saved job specifications, logs, scheduler evidence |
| `~/.local/state/slurm-tui/projects/` | Plan journals, resource cache, notebooks and recovery metadata |

XDG directories are honored; override using absolute `SLURM_TUI_STATE_DIR` and `SLURM_TUI_CONFIG_DIR` paths. Keep state on a durable shared filesystem and back it up. Project identity is its canonical absolute directory, so moving a project does not migrate history. See [customization and storage](docs/reference.md#customization).

## Performance with large histories

The workspace uses a rebuildable display index and asynchronous reconciliation. Navigation no longer scans every historical record or waits for a scheduler refresh. The original job records are authoritative and are preserved.

```sh
slurm-tui project index
slurm-tui project index --rebuild
```

The second command rebuilds the local cache without contacting Slurm. Restart the workspace to pick up an externally rebuilt snapshot. Press `r` inside a project for a full scheduler refresh. Automatic reconciliation prioritizes active jobs and rate-limits historical accounting.

See [performance and scaling](docs/performance.md) for benchmark results, refresh policies, and limitations.

## 9. Troubleshooting and testing

| Symptom | Action |
|---|---|
| Command not found | Add the repository's `bin` directory to PATH |
| Project frontend fails to launch | Run `project doctor`; use Python 3.11+ with curses or `slurm-tui bash` |
| Invalid partition or access denied | Check `sinfo`, account/QoS, and cluster policy |
| Job remains pending | Inspect scheduler reason using `squeue -j JOB_ID` |
| Accounting unavailable | Run `project status --refresh`, `project diagnostics` and inspect logs |
| Submission acknowledgement lost | Do not submit again; inspect journal, queue and saved response |
| Terminal display corrupted | Resize the terminal or use Ctrl-L |
| Missing workload software | Select a compute-node environment/module in the job definition |

Developers can run the full mock regression suite from the repository root:

```sh
bash tests/run-all.sh
```

Tests use disposable state and fake scheduler commands, never real allocations. See [TEST-RESULTS.txt](TEST-RESULTS.txt) and the [CI workflow](.github/workflows/tests.yml). The latest release passed local regressions; real-cluster behavior depends on scheduler configuration and permissions. Start with the quickstart demo before relying on it for production research.

**Scope:** single-cluster tracking, explicit submissions and reuse, no automatic retries, no parameter sweeps, no automatic checkpoint/resume, no background daemon. Externally submitted jobs are visible in the live queue but are not automatically imported into saved history.

MIT users: [ORCD documentation](https://orcd-docs.mit.edu/) · Other sites: [Slurm documentation](https://slurm.schedmd.com/).
