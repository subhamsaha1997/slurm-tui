# slurm-tui

A lightweight Slurm experiment manager for MIT ORCD Engaging. Run it on a **login node**, not a compute node or local workstation. The existing Bash CLI and TUI require no Python. The optional project interface uses Python 3.11+ with standard-library TOML and curses support. Neither mode installs packages or requires root privileges or a persistent service.

## Quick start

### Option 1: Clone from GitHub (recommended)

Log in to Engaging and clone the repository into your home directory (replace the username with your MIT Kerberos username):

```sh
ssh YOUR_MIT_KERBEROS@orcd-login.mit.edu
cd ~
git clone https://github.com/subhamsaha1997/slurm-tui.git
~/slurm-tui/bin/slurm-tui doctor
```

For subsequent updates, use:

```sh
cd ~/slurm-tui
git pull --ff-only
./bin/slurm-tui --version
./bin/slurm-tui doctor
```

Job history, templates and environment profiles are stored separately from the source repository and are preserved by updates. If you already have an archive-based installation at `~/slurm-tui`, rename that source directory before cloning; keep your application data in place.

### Option 2: Transfer a source archive

If Git is unavailable or the login node cannot reach GitHub, copy `slurm-tui-0.10.0.tar.gz` from your workstation (replace the username and path as needed):

```sh
scp slurm-tui-0.10.0.tar.gz YOUR_MIT_KERBEROS@orcd-login.mit.edu:~/
ssh YOUR_MIT_KERBEROS@orcd-login.mit.edu
cd ~
tar -xzf slurm-tui-0.10.0.tar.gz
~/slurm-tui/bin/slurm-tui doctor
```

### Configure your shell (both options)

If doctor passes, optionally make the command available for the current shell:

```sh
export PATH="$HOME/slurm-tui/bin:$PATH"
cd ~/your-project
slurm-tui
```

Add that export to `~/.bashrc` if desired. No install script is needed. For a direct launch from your workstation, `ssh -t YOUR_MIT_KERBEROS@orcd-login.mit.edu '~/slurm-tui/bin/slurm-tui'` also works. Run `doctor` on the cluster before relying on the application. Bash 4.2+ and ordinary Linux utilities are expected; `less`, `jobstats` and your editor are optional.

## v0.7.0 — Unified Research Explorer

The v0.7.0 redesign combines the UI foundation, virtual run artifacts, modern keymap,
workspace tabs, bookmarks, typed editor and permission-aware job time management.
Existing project files and saved run records remain compatible. Submission still
requires confirmation; set SLURM_TUI_KEYMAP=legacy for the previous shortcuts.

- Shared `Surface` and `Dialog` rendering primitives provide consistent headers,
  selection, clipping, pane ratios and status lines. All text is clipped to terminal
  cells, including wide characters. The project picker uses the same pane breakpoints
  as the experiment/run view (100+ columns: three panes; 76–99: two; otherwise one).
- Selected-run previews load saved command/resource fields, time information and
  progress via one session-local worker, with a 32-entry cache. Rapid navigation
  coalesces intermediate requests; obsolete results never replace the active preview.
  No additional Slurm requests are made while navigating. A slow shared filesystem
  can still delay a worker or explicit actions; latency targets are not yet certified.
- The existing queue refresh now captures Slurm's time limit (`%l`) and time left
  (`%L`). Preview displays the original requested wall time separately from the
  current scheduler limit and remaining time **at the queue observation**, not a
  live countdown. When only the request and elapsed time are available, the display
  explicitly labels the result an estimate. A running job with at most five minutes
  reported remaining receives a warning. Terminal jobs do not show a countdown.
  Preview is read-only; explicit time-limit requests are described below. No automatic cancellation/retry.
- Old seven-column queue caches still work; the public `jobs` command keeps its
  original seven-column output. No migration of run records is required.

Completed staged milestones: virtual run artifacts (alpha.2); configurable action groups,
which-key, tabs, bookmarks, visual selection and global finder (alpha.3); typed editor,
path picker, TOML configuration/themes migration and explicit permission-aware job
controls (beta.1); performance and live cluster acceptance (v0.7.0). Checkpointing
and experiment comparison are intentionally deferred.

Run `python3 tests/preview-test.py` and `python3 tests/preview-ui-test.py` for
focused checks using local fixtures only.

## Global project workspace (v0.6.2)

```sh
# Register existing projects explicitly (or initialize a new one as below).
slurm-tui project register ~/research/project-one
slurm-tui project register ~/research/project-two
# Optional migration: discover projects from existing saved run records.
slurm-tui project import-history
slurm-tui project projects
slurm-tui workspace     # from any directory; also project workspace
```

Initializing, opening or submitting a project also registers it automatically. The workspace lists cached completion and active-experiment counts for registered projects; these counts describe the latest run of each currently declared experiment, not all queued jobs. It remembers the last opened project. `h` at the experiment level or `P` opens the parent project list; `l`/Enter opens a highlighted project; `r` in the picker reloads local registry summaries without contacting Slurm. The original no-argument behavior outside projects is unchanged (Bash TUI). No filesystem-wide scan is performed.

In the project screen, wide terminals (100+ columns) use a Yazi-inspired parent/current/preview (Miller columns) layout. At 76-99 columns the parent pane is hidden; below 76 columns the current list or detail screen fills the available width. At the project level the picker displays projects and a preview of their experiments. The active list changes as you descend or ascend; `1`, `2`, `3` focus experiments, history and details respectively. `l`/Right/Enter descends from projects to experiments to run history to run details; `h`/Left returns to the parent, without wrapping at either end. `j/k` navigates the current level or scrolls details. Breadcrumbs identify the current level. In-session project and experiment cursors remember selected records when navigating back and forth. `Tab`/`Shift-Tab` and numbered shortcuts remain available. By default the run pane includes every saved run for the highlighted experiment, newest first, including archived runs. Search, filter and sort are local view operations; the job history is not changed. `o/x`, `H`, `E`, and `c` target the selected historical record for logs, saved details, standalone historical editor, and confirmed blocked-job cancellation respectively. `u` in run history or details requests reuse of that exact successful run; from experiments it requests the latest successful run. The planner still verifies reuse eligibility. `s/R` and `a` submit current TOML definitions, not the selected historical specification. Switching projects discards marks and reuse selections only after confirmation. Saved configuration is shown separately from the current definition.

### Explorer commands (v0.6.2)

| Key | Action |
|---|---|
| `h/l`, `j/k` | Parent/child, previous/next item |
| `/`, `n/N` | Find by name, ID or state in the current visible list; repeat forward/backward |
| `f` | Filter current list, e.g. `state:failed`, `state:running`, `alpha`; empty clears |
| `,` | Choose ascending/descending sort by name, state or submission time (where applicable); default restores original order |
| `[` / `]` | Scroll preview by five lines |
| `C` | Persist display settings: panel ratios, experiment/run columns, colors |
| `i` / `A` | Edit highlighted definition / add an experiment with the field editor |
| `e` | Open the original TOML file in `$EDITOR` |
| `o` / `x` | Selected run's stdout / stderr in the log viewer |
| `Ctrl-L` | Force a full redraw after terminal display corruption |
| `s` / `a` | Review and confirm selected/marked / all definitions for submission (unchanged) |

Search and filtering work on cached registered projects, experiment definitions and historical runs without a filesystem-wide scan or scheduler calls. Filters are case-insensitive; multiple words are ANDed. The `state:` prefix matches displayed experiment state, raw run state or project summary (`active`, `completed`, `idle`, `unavailable`). Search finds matches in the current filtered list; `n/N` wraps within it. Existing marks are preserved when hidden by a filter and are explicitly listed in the submission review. Empty filtered lists do not fall back to submitting all definitions. The `a` action is deliberately an explicit ALL action. Project-level counts always describe the entire project, not just filtered rows.

The integrated log viewer starts at the end of the last 64 KiB of a selected log. Use `j/k`, `PgUp/PgDn`, `g/G` to scroll, `H/L` to scroll horizontally, `/` and `n/N` to search the current window, `F` to toggle live following, and `r` to reload. Following refreshes at most once per second, only while that viewer is open; moving vertically pauses follow. No scheduler queries are required. For older portions of large logs, use the full path printed by `slurm-tui log JOB_ID out` or `err` with your usual editor or pager. No daemon is started.

The field editor uses TOML values (e.g. `"python sim.py"`, `8`, `true`, `["baseline"]`). Blank input removes an override and uses inherited defaults; `Ctrl-U` clears input. Single-line bracketed paste is accepted as text only inside input prompts. `S` validates the candidate project and resolved job configuration and opens a save confirmation; `h`/Esc discards changes. It edits or appends one conventional experiment table, preserves other definitions, and may rewrite comments inside the edited table. Unusual TOML layouts that cannot be safely rewritten are refused; use `e` for arbitrary formatting or multi-line edits. Saving checks for external changes and uses the project lock and atomic replacement; it does not submit jobs. Historical specifications are immutable.

Display preferences are stored in `workspace-ui.json` under the existing application configuration directory (`$SLURM_TUI_CONFIG_DIR` or `$XDG_CONFIG_HOME/slurm-tui`, default `~/.config/slurm-tui`). Example:

```json
{
  "ratio": [1, 3, 4],
  "experiment_columns": ["state", "runs"],
  "run_columns": ["state", "elapsed"],
  "color": true
}
```

Experiment columns: `state`, `runs`, `job`, `elapsed`. Run columns: `state`, `elapsed`, `submitted`, `source`, `exit`. Each ratio must be an integer 1-12; minimum pane widths are enforced. Invalid preferences fall back to defaults. The keyboard conventions and layout are inspired by [Yazi](https://yazi-rs.github.io/docs/quick-start/), not a dependency on Yazi itself. No extra runtime packages are needed.

```sh
slurm-tui project unregister ~/research/project-one --yes
```

Unregistering only removes the registry entry, not the project's files, job history or logs. Opening that project again registers it again. Missing/invalid project definitions remain visible but cannot be opened until fixed. Project identity is still the canonical absolute directory; moving a project does not migrate its history. Registry data is stored under the application's state directory. All previous recovery safeguards remain in force.

## Declarative projects (v0.5.0)

A project is a directory containing `experiments.toml`; an experiment is a named reusable definition; a run is a saved submission with its own Slurm ID. Each new submission preserves the resolved specification, rather than depending on the current TOML file. Existing jobs and templates remain readable.

### Runtime check and project setup

```sh
slurm-tui project doctor
# If the system Python is too old, use an existing Python module:
module avail miniforge
module load miniforge
slurm-tui project doctor

cd ~/your-research-project
slurm-tui project init   # creates an example, never overwrites an existing file
$EDITOR experiments.toml # replace example commands/resources before running
slurm-tui                # opens the curses project interface automatically
```

No `pip install` is needed. Use `SLURM_TUI_PROJECT_PYTHON=/absolute/path/to/python3` to choose an existing interpreter, or load an available module in your shell. The project CLI needs Python 3.11+ (`tomllib`); the curses interface additionally needs `curses` and an interactive terminal. If either is missing, `slurm-tui bash` remains usable; automatic startup falls back to Bash when project dependencies are missing. The selected frontend Python is not a workload environment selection: specify the job environment explicitly when needed, particularly if a module was loaded to launch the UI.

### Configuration

```toml
schema_version = 1

[project]
name = "Congestion Game"

[defaults]
directory = "./sim"
partition = "mit_normal"
cpus = 8
memory = "16G"
time = "04:00:00"
requeue = false
progress = false
# environment = "research" # existing slurm-tui environment profile

[experiments.baseline]
command = "python baseline.py"
cpus = 4

[experiments.proposed]
command = "python proposed.py"
cpus = 16
memory = "32G"
progress = true

[experiments.validation]
command = "python validation.py"
depends_on = ["baseline", "proposed"]

[experiments.figures]
command = "make figures"
directory = "."
cpus = 1
memory = "4G"
depends_on = ["validation"]
```

TOML is parsed as data, not sourced. Unknown fields, bad types, missing prerequisites and dependency cycles are rejected. Supported fields in `[defaults]` or an experiment are `profile`, `environment`, `directory`, `command`, `partition`, `nodes`, `tasks`, `cpus`, `memory`, `time`, `gpus`, `account`, `qos`, `constraint`, `requeue`, `setup`, `output`, `env_type`, `env_module`, `env_target`, `env_diagnostics`, and `progress`. Experiment-only fields are `description` and `depends_on` (list of names). The experiment key is the job name. Use integers for nodes/tasks/CPUs, a nonnegative integer or Slurm GPU string for GPUs (zero means none), booleans for requeue/progress, and strings for other fields. The dependency graph is the sole source of project job dependencies; raw `dependency` is not accepted in TOML.

Resolution order is application defaults, project defaults, named experiment, then one-run `--set` overrides. Each layer applies named resource/environment profiles before its individual settings. Directory and output paths are relative to the project root, not the launch directory; use `./` for relative environment prefixes and interpreters. `~` and `$HOME/` are supported for paths; arbitrary shell expansion is not performed. Commands and setup may contain Bash syntax, but run only on the allocated compute node. Legacy `.slurm-tui.conf` is used by the old submission workflow, not TOML projects. Use existing environment profiles or explicit environment fields.

### Plan, submit and monitor

```sh
slurm-tui project list
slurm-tui project plan                    # all declared experiments
slurm-tui project plan validation         # validation + transitive prerequisites
slurm-tui project run validation          # preview only
slurm-tui project run validation --yes    # explicitly submit
slurm-tui project run --sequential --yes  # success-chain in topological order
slurm-tui project run baseline --set cpus=16 --set 'memory="32G"' --yes
slurm-tui project status --refresh
slurm-tui project runs baseline
slurm-tui project plans
```

Use `slurm-tui project --file /path/to/experiments.toml status` for an explicit configuration. Otherwise the nearest `experiments.toml` in the current directory or a parent is discovered. A selected experiment includes its transitive prerequisites as new runs unless explicitly reused. The plan is topologically ordered and preflight-validates every resolved specification before submitting anything. Slurm decides actual execution order and resource availability; independent jobs have no dependencies and may run concurrently or wait. Sequential mode adds `afterok` edges in topological order. Dependent jobs use `--kill-on-invalid-dep=yes` to request cancellation if a prerequisite can never succeed. The tool does not implement its own resource scheduler or continually submit jobs from a daemon. If submission fails or acknowledgement is uncertain, it stops the remaining plan, keeps the accepted jobs and journal, and does not retry or automatically cancel them. Existing active runs of a selected experiment block another project-plan submission by default; `--allow-active` is an explicit override. Uncertain or incomplete project records block project submission until inspected/reconciled. Do not run conflicting legacy submissions concurrently with a project plan.

### Manual failure recovery and reuse

Inspect logs and fix the code first. Use `slurm-tui project status --refresh` to confirm terminal states. If the baseline (job 100) succeeded but the proposed method failed, explicitly reuse the successful baseline while submitting the proposed method and validation again:

```sh
slurm-tui project plan validation --reuse baseline=100
slurm-tui project run validation --reuse baseline=100 --yes
```

Reuse requires a confirmed `COMPLETED` record with exit code `0:0`, matching project/experiment and resolved specification, and matching recorded prerequisite run IDs. Reused prerequisites must themselves be explicitly reused. Their IDs are stored in provenance but not in live Slurm dependencies (a historical ID may no longer be known to the scheduler). This is an explicit choice to reuse prior scientific results; the tool cannot verify that old output files are still correct or that source/input files have not changed. It never automatically retries or silently reuses a successful run. The original Bash `edit`/`rerun` commands still work and preserve project membership for project jobs, but those standalone edits do not create a dependency plan or qualify for automatic matching as reused runs. A failed dependency is shown as `BLOCKED` alongside the raw Slurm state when the relevant failed run is recorded. A preempted run with explicitly enabled Slurm requeue is not treated as permanently failed.

### Curses interface

The split-pane interface shows named experiments on the left and selected experiment details plus recent runs on the right. Narrow terminals display one pane at a time. `Tab`/`h`/`l` switch panes, `j/k` navigate, `Space` marks multiple experiments, `u` toggles explicit reuse of the latest successful compatible candidate (validated at plan time), `v` previews, `s` or `R` reviews/submits the selection after `y` confirmation, `a` reviews/submits ALL experiments, `J` shows recent submission journals, and `m` toggles sequential mode. `e` opens the TOML file in `$EDITOR`, `o/x` view the last 64 KiB of the latest output/error log, Enter or `H` shows the latest recorded run, `E` opens the historical Bash editor, `L` opens the original Bash interface, `r` refreshes, `?` displays help, and `q` exits. A plan can always be cancelled before confirmation. Refresh uses the Bash backend in a session-local worker, and the interface does not repaint when idle; it waits for an in-flight refresh to finish on exit. Plan validation and confirmed submissions are synchronous, and no scheduler process remains after exit. Use the CLI for exact historical run selection, detailed logs, and run-specific overrides. The Bash fallback remains available for all original features including file completion and templates.

### Reliable job-state reconciliation (v0.5.1)

Run `slurm-tui project status --refresh` or press `r` to reconcile. The source of each observation and the time of the last successful synchronization are displayed in the project interface. The CLI status table appends `source` and `local_receipt`; `--json` provides structured details. `slurm-tui show JOB_ID` includes source and receipt information for all tracked jobs. Existing records remain readable.

- The live queue (`squeue`) takes precedence. For jobs absent from it, the backend batches historical accounting (`sacct`) requests as before. Missing or stale accounting is checked against retained controller records (`scontrol -o show job JOB_ID`). Fallback is local-cluster only, and requires matching job ID and owner. At most five controller calls per sync, oldest probe first, with a minimum 60-second interval per job and a three-second timeout (plus one-second kill grace). If GNU `timeout` is unavailable, controller fallback is disabled. Controller-confirmed terminal states are kept if the controller subsequently purges the record, but may be superseded by later accounting. A failed accounting query reports a partial refresh; previously known state is preserved unless new scheduler evidence is obtained. A failed queue query preserves scheduler state.
- `AWAITING_ACCOUNTING` (shown as **Accounting pending** in the project list) means the job is not in the latest queue and no terminal scheduler state has been established. This is not evidence of failure or completion. Older jobs may remain unresolved if both accounting and retained controller records are absent. Do not resubmit blindly.
- Newly generated batch scripts atomically write a private `execution.tsv` receipt containing job ID, restart count, start time and, if the batch wrapper observes an exit, end time and exit code. User setup and workload run in a subshell with the existing error/pipefail semantics; the wrapper preserves its exit status. No scientific code changes or progress instrumentation are needed. The receipt describes the last observed batch attempt, not a scheduler-confirmed result. Node failure, abrupt termination, a missing shared filesystem, and a Slurm requeue can prevent or supersede receipts. Receipts never authorize dependency reuse, change scheduler state, or trigger a retry. Old submitted scripts cannot retroactively generate receipts.
- Use `s` to review the selected/marked experiments and their prerequisites, or `a` to review **all** experiments. The confirmation displays the scope and new/reused counts. `J` shows the latest ten plan journals, including unsubmitted stages and errors. No jobs are launched by refreshing or inspecting journals.

### Explicit recovery (v0.5.2)

Use `slurm-tui project diagnostics` (or `I` in curses) to inspect cached synchronization attempts, the last queue refresh, accounting errors, and unresolved records. Diagnostics are read-only and make no scheduler queries. The status table includes a separate `display_state`: a batch receipt may show `EXITED (42) / unconfirmed` while the canonical scheduler state remains `AWAITING_ACCOUNTING`. A receipt alone never permits reuse. Blocked states follow the actual recorded job IDs, including chains of `afterok` dependencies, and the cached Slurm reason `DependencyNeverSatisfied`. A failed prerequisite cannot be replaced automatically with a newer run.

```sh
# Inspect before deciding whether to cancel or archive
slurm-tui project status --refresh
slurm-tui project diagnostics
slurm-tui project cancel-blocked 12345 --yes
# Archive an old unresolved job only after checking it yourself
slurm-tui project archive 12346 --reason 'Checked logs; final scheduler state unavailable' --yes
slurm-tui project restore 12346 --yes
```

`cancel-blocked` (also `c` in curses, with explicit confirmation) verifies the exact project job ID against a fresh user-scoped queue and requires PENDING with reason DependencyNeverSatisfied. It requests cancellation only for that job, with owner and state filters, and records the acknowledgement separately. Refresh to confirm the final state. Existing project submissions use Slurm's `--kill-on-invalid-dep=yes`, so Slurm may already have cancelled such jobs; the application does not perform additional automatic cancellation or retry.

Archive is an explicit acknowledgement of uncertainty, not a scheduler state change or deletion. Only a job with a confirmed numeric ID in AWAITING_ACCOUNTING and absent from a fresh successful queue query can be archived. Uncertain submissions without IDs must be recovered separately. Archived unresolved runs remain visible and synchronized, cannot be reused, and no longer block an explicitly requested new run unless they reappear in the live queue or acquire an active state. This is not proof the old workload finished: inspect logs and scheduler evidence first. Restore re-enables normal conflict checks without altering the saved scheduler state. Archive/restore is CLI-only in this release.

### Optional workload progress

Set `progress = true` in a definition. Its generated batch script exposes `SLURM_TUI_PROGRESS_FILE`, a private per-run path. A workload may atomically replace that file with UTF-8 text containing `completed`, `total`, and optional `message`. For example, in Python (on the compute node):

```python
import os
from pathlib import Path

path = os.environ.get("SLURM_TUI_PROGRESS_FILE")
if path:
    p = Path(path)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(f"completed={completed}\ntotal={total}\nmessage=Solving\n")
    tmp.replace(p)
```

Write from a single coordinating process. Reports must satisfy `0 <= completed <= total` with positive `total` and be at most 4 KiB. With no valid report, the app displays Slurm status and elapsed time only. It never estimates scientific progress from elapsed walltime. A progress report may be stale, especially after a user-enabled Slurm requeue; workloads should reset it on restart. Project-level progress is the number of latest experiment runs marked complete. No instrumentation is mandatory.

### Persistence and recovery

The project identity is its canonical directory path. Run records remain under the existing `~/.local/state/slurm-tui/jobs/` (or configured location) and include project/experiment identifiers, plan ID, resolved specification hash, prerequisite IDs, progress flag and best-effort Git commit/dirty status. Plan journals are private JSON files under `projects/<path-hash>/plans/`, including the original TOML, fully resolved specifications, reused IDs, submission results, and any failure. Configuration edits do not mutate earlier runs. Source code and inputs are **not** snapshotted: a commit hash is provenance, not a reproducibility guarantee. Moving a project to a different directory currently changes its identity. Old records are not retroactively assigned to a project.

Project submissions use a separate short-lived lock as well as the existing backend lock. A hard interruption may leave a stale lock. Inspect `slurm-tui project plans`, `slurm-tui history`, and Slurm before removing any stale lock; use the existing explicit `recover` command only when the accepted ID is known. Do not remove uncertain records or repeat a submission merely because no acknowledgement was received. There is no automatic retry. Back up the state directory if experiment history is important. No schema migration of legacy records is needed.

## Original Bash TUI workflow

Use `slurm-tui bash` to open this interface even from a TOML project.

1. Start in your project directory. The default screen is **Active jobs**, showing all your jobs currently known to Slurm.
2. Press `n` to create a job. Select a field with `j/k` or the arrow keys, press Enter to edit, and use `E` for multiline command/setup editing in `$EDITOR` (an executable name or path, not a command with arguments). Blank retains the value; `!` clears it.
3. Choose a resource profile with `p`, then customize the fields. In the TUI, path fields support `~`, relative paths and a small allowlist of literal variable prefixes; CLI and project configuration values still require absolute paths where applicable. A command can be `make simulation`, `python simulate.py --seed 7`, or a shell fragment; the setup field can load modules or activate an environment. Use `srun` or the MPI launcher as appropriate for distributed jobs. Asking for more CPUs does not make your code parallel.
4. Press `v` to preview the generated script and scheduler arguments. `T` uses `sbatch --test-only` for optional scheduler-side validation; it does not submit a job. Neither validation method guarantees the workload itself will run correctly.
5. Press `w` to save a named reusable template, or `s` to submit after confirming. The new job is recorded automatically.
6. On the active screen, select a job, then Enter for details, `o/e` for saved stdout/stderr, `u` for ORCD `jobstats` if available, or `c` for confirmed cancellation. `R` (or `C`) opens a previously tracked job into the editable rerun form, without submitting it automatically.
7. Use `h` for history, `/` to filter the current list, `t` for templates, `p` for live partition details, `r` to refresh, `?` for help, and `q` to exit. `g/G` jump to the first/last item. `less` is used when available (`F` follows a growing log, Ctrl-C stops following, `q` returns).

The TUI requires an interactive terminal (SSH `-t` if launching directly). A terminal at least 80 columns by 24 rows is recommended. The job editor redraws only changed rows, without idle refreshes. Long lines are truncated in the list; Enter reveals full details. Press `q` to leave the application; changed drafts require discard confirmation. Slurm jobs keep running. Terminals smaller than 40 columns by 10 rows show a resize guard; actions other than back/quit are disabled there.

## Path completion and filesystem browser (v0.4.0)

Press Enter on `directory`, `output`, `command`, `setup` or a path-based `env_target`, then type a prefix and press Tab. A unique match completes the path; multiple matches show up to 30 hints and extend a common prefix when safe. A nonmatching prefix is retained. Raw path fields accept literal spaces (no shell quoting needed); command/setup completion quotes a simple shell word and retains surrounding arguments. Complex quoted or escaped shell fragments are intentionally left unchanged: use the browser or `E` for those. Completion operates relative to the selected working directory, not the launch terminal's directory.

Press `b` on a supported field to browse, or `S` anywhere in the form to suggest workloads. Directories are listed before compatible files. The browser uses these keys:

| Key | Action |
|---|---|
| `j/k`, arrows, `g/G`, Page Up/Down | Move selection |
| `l` | Open selected directory |
| `h` | Parent directory (or leave recent list) |
| Enter | Select matching file/directory; otherwise open a directory |
| `s` | Select the current directory if it matches the field |
| `/` | Filter by literal substring; blank clears |
| `.` | Toggle hidden entries |
| `~` | Home directory |
| `H` | Recent existing working directories from job history |
| `P` | Go to a typed directory, with Tab completion |
| `r` | Reload listing |
| `q`, Esc | Cancel without changing the draft |

The directory/output browser selects directories; venv and Conda browsers select matching environment directories (for named Conda environments, `D` still discovers environments); interpreter selects executable files; Apptainer suggests readable `.sif` files. Setup selects shell scripts/activation files and appends a safely quoted `source` command. Workload suggestions recognize Python, Bash, Julia, R, MATLAB, Makefiles and executable files. Selecting a workload replaces the command only after confirmation if one already exists. The launcher is a suggestion: review it and choose the appropriate software environment separately. No selected file is executed on the login node.

Relative paths resolve against the current job directory. `~` and literal leading `$HOME`, `$PWD`, `$SCRATCH`, `$WORK`, `$TMPDIR` (also braced forms) are expanded without evaluating shell code; `$PWD` means the job directory. Undefined/non-absolute variables and unsupported leading expressions are rejected. Other shell expansion, including `~user`, is not performed. New output directories can be entered manually and are created only on submission. A nonexistent or mismatched path produces a hint; normal submission validation still applies. Raw CLI values retain the previous absolute-path requirements.

Listings are generated on demand, never recursively or during idle waits. Directory lists are capped at 500 matching entries (narrow the filter for larger directories). Recent directories are capped at 20 unique paths from the newest 500 records. Symlinks are supported, unreadable directories cannot be opened, and control characters are excluded from suggestions. Large shared directories may still take time to enumerate on explicit requests. No extra runtime dependencies are needed.

## Edit and rerun historical jobs (v0.3.0)

1. Press `h` for history; use `/` to search by name, job ID, state, or record key.
2. Select the job and press `R` (`C` remains an alias). Its original name, directory, command, resources, setup and resolved environment populate an editable draft. The title identifies the source job. Old Slurm dependencies are cleared by default, because they might refer to a previous workflow; explicitly set a new dependency if needed.
3. Edit any fields, use `v` for the script preview and `T` for an optional scheduler validation, then `s` and confirm to submit a new job. `q` or Esc returns; if fields were changed you must confirm discarding them.
4. The new record contains `parent_record` and `parent_job_id`, shown by `slurm-tui show NEW_ID`. The original specification and logs are not changed by the application. Default logs live in the new per-run directory; a custom output directory is retained and filenames use the new Slurm ID. Your workload itself can still overwrite shared scientific results, so change its output arguments/directory when appropriate.

This works for completed, failed, cancelled and tracked active jobs. A rerun is a **new submission**, not a Slurm requeue or a modification of the old allocation. Rerunning an active job may therefore run both simultaneously. Uncertain/submitting records are blocked from reruns until manually reconciled; an incomplete specification is rejected instead of silently substituting defaults. Changes to a template or environment profile do not replace the saved specification. An environment or directory may have changed on disk; review the preview and validation before launching again.

```sh
slurm-tui edit 12345                         # interactive editor
slurm-tui rerun 12345 --cpus 16 --memory 32G # preview only
slurm-tui rerun 12345 --cpus 16 --memory 32G --yes
slurm-tui rerun 12345 --dependency afterok:67890 --test
```

## Python and other software environments (v0.2.0)

In the new-job form, press `D` to discover existing project-local virtual environments, active environments, Conda prefixes and saved environment profiles. Select an entry by number (or `pNUMBER` for a profile), `m` for Miniforge, `i` to inherit the current submission environment, or `a` for automatic selection. Press `W` to save the selected environment as a reusable profile. The environment fields are also directly editable, and `v` previews the resulting batch script. The tool never installs packages or runs `conda init`.

The default for a new job is **inherit**, unless a project configuration or explicit choice sets another type. Auto is opt-in: it chooses one unique project-local `.venv` or `venv` found up to the project boundary; otherwise it considers active `VIRTUAL_ENV` and `CONDA_PREFIX`. Multiple or zero candidates cause an error, not a guess. Discovery also lists Conda prefixes reported by `conda env list`, loading Miniforge in a subprocess if needed. Discovery is best-effort, not a guarantee of availability on compute nodes; use a known path or name if not listed. It is never performed periodically.

| Type | env_module | env_target | Execution |
|---|---|---|---|
| inherit / custom | empty | empty | existing environment, plus optional setup |
| module | e.g. miniforge | empty | load specified module |
| conda (also Mamba-created envs) | miniforge or versioned module | name or absolute prefix | load module, `source activate` |
| venv | optional matching module | absolute venv directory | source `bin/activate` |
| interpreter | optional matching module | absolute executable | export `SLURM_TUI_PYTHON`, prepend executable directory to PATH |
| apptainer | optional module | absolute readable SIF image | `apptainer exec IMAGE bash -c COMMAND` |

For venvs created with a module, explicitly select the same module before activation. For interpreter mode use `"$SLURM_TUI_PYTHON"` in the command to guarantee the exact executable; a bare `python` may resolve differently. For Apptainer, additional `setup` runs on the host before container execution; use explicit shell commands inside the container workload for container-side setup. GPU/container bind flags are not automatically added. This is basic local-image execution, not a container management system.

```sh
# Discover without submitting
slurm-tui environments
slurm-tui modules
# Save a profile (once)
slurm-tui environment-save scipy --env-type conda \
    --env-module miniforge --env-target research
# Preview, then submit when satisfied
slurm-tui submit --environment scipy --profile cpu --command 'python simulate.py'
slurm-tui submit --environment scipy --profile cpu --command 'python simulate.py' --yes
# Project-local venv, if there is exactly one candidate
slurm-tui submit --environment auto --command 'python simulate.py'
# Explicit venv and matching module
slurm-tui submit --env-type venv --env-module miniforge \
    --env-target "$PWD/.venv" --command 'python simulate.py'
```

`environment-profiles` lists saved names. Profiles are stored as plain text fields under `~/.config/slurm-tui/environments/` (or configured XDG location); names cannot be overwritten. A job or template stores the resolved environment fields rather than depending on a mutable profile. To switch types using individual CLI flags, clear incompatible module/target fields with `--env-module ''` / `--env-target ''`. A named profile replaces all environment fields. Options are applied left-to-right.

### Project defaults

Create `.slurm-tui.conf` in the project root. Format is literal `key=value` (no INI sections, expansion, quotes, or spaces around the key; comments start with `#`). Example:

```ini
name=monte-carlo
partition=mit_normal
cpus=8
memory=16G
time=04:00:00
env_type=conda
env_module=miniforge
env_target=research
env_diagnostics=basic
command=make simulation
```

The nearest file is read for new jobs, searching upward from the working directory (including an explicit `--directory` on the CLI), stopping at a Git boundary or home. Templates and clones use their saved specification instead. Explicit CLI options override project defaults; changing the directory in the TUI does not reload them. The file is parsed as data, never sourced; however, the `command` value is intentionally executed in the submitted job, so only use trusted project configs and review the preview. Paths must be absolute where required. Project settings support the listed job fields except `directory`, `setup` and `output`; use the TUI or CLI for those. Older records and templates default to inherited environment and diagnostics off.

### Runtime metadata

New jobs default to `basic` diagnostics: the allocated node records hostname, selected Python executable/version (if available), loaded modules and active environment paths in `environment-runtime-N.txt` in the local job record, where N is Slurm's restart count. Set `--env-diagnostics packages` to also capture `pip freeze`, or `off` to disable. Diagnostics are best-effort and do not intentionally fail a job; a failed activation prevents the workload and is reported in stderr. Apptainer diagnostics include the host environment and the container Python version; package listing runs in the container when requested. Review these files with `slurm-tui show JOB_ID`. Package inventories may contain private paths or URLs; keep job records private. These records are not a fully reproducible environment snapshot. Activation follows [ORCD Python documentation](https://orcd-docs.mit.edu/software/python/).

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

The same backend is available without a TUI. `submit`, `rerun` and its alias `clone` **only preview by default**; use `--yes` for actual submission or `--test` for scheduler validation. Options are evaluated left to right: apply a profile or template before individual overrides.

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
    parent_record      # source local record, for reruns only
    parent_job_id      # original Slurm ID, for reruns only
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

By default only the active jobs screen polls Slurm, at a 30-second cadence during idle input waits. The job form, history and templates do not poll automatically; use `r` to refresh history or the active queue. The form emits no terminal output while idle, and navigation updates only changed rows. Terminal dimensions are queried on entry and resize, and list data is cached between navigation events. Scheduler requests are still synchronous when made; queue queries are batched, accounting requests are grouped (50 IDs at a time) for nonfinal records absent from the queue, and utilization/partition queries are on demand. Set `SLURM_TUI_REFRESH` to an integer of at least 15 seconds if needed. No daemon runs when the TUI is closed. Event logs reflect observed transitions, not a complete offline execution trace. Job history includes only submissions through this tool; externally submitted jobs appear in the live queue but are not adopted or cloned automatically.

### Interrupted submission and stale locks

The spec and submission files are saved before `sbatch`. If acknowledgement is lost, a `SUBMITTING` or `SUBMISSION_UNCERTAIN` record remains, with no assumed job ID. **Do not resubmit blindly.** Inspect `squeue`, `sacct`, and the saved scheduler output; if you can positively identify the accepted job ID, run:

```sh
slurm-tui recover run-YYYYMMDD-HHMMSS-XXXXXX 12345
slurm-tui sync
```

Recovery is manual and does not verify ownership/identity of the supplied ID. It rejects IDs already associated with a local record. If a submission acknowledgement is ambiguous, the TUI returns to history instead of leaving a ready-to-resubmit form. A short-lived directory lock prevents overlapping submit/sync writes on shared storage. If a machine crashes or is killed, the lock can remain. Only after confirming no process on any login node is writing to the state directory, remove the empty `~/.local/state/slurm-tui/.lock` (or the override path) with `rmdir`. Never remove the state directory to unlock it.

## Testing and scope

```sh
bash tests/test.sh
bash tests/environment-test.sh
bash tests/paths-test.sh
# Optional development-only terminal tests (Python 3 standard library):
python3 tests/tui-test.py
python3 tests/ui-actions.py
python3 tests/path-ui-test.py
```

The test suite uses temporary state and mocked Slurm executables, and never submits real jobs. The UI action matrix exercises navigation, all 21 field editors, chooser branches, viewers, confirmation/decline paths, invalid inputs, scheduler errors and historical rerun lineage. The legacy Bash interface requires no Python; the project interface and its development tests use standard-library Python. These checks cover finite action classes and representative values, not all possible input strings, terminal implementations or scheduler states. Version 0.1 implements single batch-job submission, templates, cloning, dependency requests, monitoring, history, output viewing, resource discovery, and optional utilization viewing. It is not yet a full Slurm workflow engine: job arrays/parameter sweeps, detailed per-attempt accounting, interactive allocations, Git provenance, account-specific quota enforcement, automatic resource recommendations and multiple cluster routing are deferred. Array jobs submitted elsewhere may be displayed in the live queue but are not imported into history. The tool assumes a single cluster and that numeric IDs are not reused while a record is unresolved; it is not designed for federated Slurm accounting. Final records are treated as final, except a PREEMPTED job with requeue enabled remains eligible for reconciliation. An externally requeued terminal job may require manual investigation. `jobstats` availability varies with node and job. The v0.5.1 project submission, controller fallback and execution receipts have been exercised on Engaging. Newer releases still need cluster acceptance testing; run `doctor`, then a quick test job before production use.

## Source tree

- `bin/slurm-tui`: entry point
- `lib/core.sh`: configuration, record storage, submission, scheduler synchronization
- `lib/ui.sh`: ANSI TUI and command-line routing
- `lib/paths.sh`: contextual path completion, filesystem browser and workload hints
- `lib/project/`: TOML model, scheduler bridge, recovery, registry and curses workspace
- `tests/test.sh`: mock integration tests
- `tests/tui-test.py`: optional pseudo-terminal performance regression checks (no runtime Python dependency)
- `tests/ui-actions.py`: optional interactive action and failure-path matrix
- `tests/paths-test.sh`, `tests/path-ui-test.py`: path and keyboard-driven browser regression checks

The application uses Bash and optional standard-library Python. Copy or clone the directory to a new location and run the entry point directly. The state lives separately, so source upgrades do not overwrite historical records.

## Environment tests

Run `bash tests/environment-test.sh` in addition to `bash tests/test.sh`. Both use mock Slurm; the environment test also mocks module, Conda, Python and Apptainer behavior. Neither submits real jobs. Live Engaging verification remains necessary.

### Project development tests

Run `python3 tests/project-test.py` and `python3 tests/project-ui-test.py` with Python 3.11+ and curses on a development machine. Both use disposable mock schedulers. These are additional to the six legacy suites. Run `python3 tests/reliability-test.py` for missing-accounting, controller, receipt and retry-safety checks. Run `python3 tests/recovery-test.py` for recovery safeguards, `python3 tests/registry-test.py` for registry isolation and migration, and `python3 tests/workspace-ui-test.py` for multi-project terminal navigation and exact historical run actions. Live Engaging verification of the workspace remains outstanding.

### Alpha 2: virtual run artifacts

In a run list, press `l` to enter the run's virtual directory. Browse Overview, stdout, stderr, Batch script, Configuration, Execution receipt and Run history with `j/k`; `l` opens the selected artifact, `h` returns. Previews are read asynchronously from the exact saved record and bounded to a local log window. No scheduler query or job mutation is triggered by navigation. Resource analysis is intentionally deferred.

### Alpha 3: interaction layer

The default project keymap follows the explorer convention. `s` opens scheduler commands; `ss` reviews selected submissions, `sa` reviews all, `sp` previews, `sr` edits a saved run, `sc` reviews cancellation of a blocked job, and `st` shows wall time. `a` creates an experiment, `ee` edits it, `ex` opens the TOML file in the external editor. `v/V` begin visual selection/deselection; Escape ends the mode; `Ctrl-a` marks visible definitions. `tn/tl/th/tc` open, cycle and close project tabs; `gm/gb` save/jump bookmarks, `z` finds projects and experiments, and `:` searches registered commands. Tab filters and marks are isolated within a session; only navigation is persisted, not submission or reuse authorizations. The project list is still accessible with `h` or `P`. Set `SLURM_TUI_KEYMAP=legacy` for the previous shortcuts.

Customize the modern keymap using `[keys]` in `~/.config/slurm-tui/keymap.toml` (one- or two-character quoted key sequences mapped to action names). A custom table replaces the defaults; reserved navigation keys and ambiguous prefixes are rejected. `?` lists active bindings. All submission actions still require explicit review and confirmation.

### Beta 1: typed editing, preferences, and job time

In the modern keymap, `ee` or `i` opens a typed editor (`a` creates). Values do not need TOML quotes. `b` opens a bounded path browser or a picker for environments, resource profiles, or visible partitions. `m` opens a multiline command/setup editor; Backspace removes an override. Dependencies have a multi-select list. Save (`S` or Ctrl-S) shows the configuration diff, validates the definition and requires confirmation. Partition discovery explicitly contacts Slurm; other editor controls do not submit workloads.

`config.toml` is initialized from existing JSON display settings, leaving the old JSON intact. `[manager]` controls ratios, columns, color and borders; `[preview] max_bytes` (4096–1048576) bounds the log window; `[scheduler] refresh_interval` (15–3600 seconds) controls polling; `[ui]` controls whether to remember tabs and selection. Optional `theme.toml` `[status]` maps `success`, `failure`, `waiting`, and `running` to terminal color names (`default`, `black`, `red`, `green`, `yellow`, `blue`, `magenta`, `cyan`, `white`).

`st` shows requested, elapsed and scheduler-reported remaining time. Confirm live inspection, enter additional minutes, and review the precise total before requesting a change. Time increases require a matching live job, verified owner, finite current limit, partition maximum and an unchanged reviewed state. Slurm may reject an increase (especially for running/suspended jobs); there is no retry. Each attempted mutation has a separate `time_requests/*.json` audit entry in its immutable run record. The original requested time stays unchanged. There is no atomic compare-and-set in the controller, so concurrent external time-limit changes remain a possible race; only the scheduler can authorize the request. No checkpointing or automatic resume is implemented.

### Performance and acceptance

The explorer renders only visible list rows and caches run indexes between navigation events. Ctrl-D/Ctrl-U move by half a page. Large history previews show up to 100 runs; enter the history list to browse all of them. `tests/viewport-test.py` measures the local viewport renderer against 100,000 synthetic entries; this is not a network-latency or end-to-end SSH benchmark.

The release candidate passed 23 local mock test suites and was approved for promotion. Live Engaging acceptance remains unverified; the user approved promotion. Use a separate Git worktree and preferably disposable state/config directories for testing. Verify terminal resize and navigation over SSH, tab/selection isolation, actual stdout/stderr preview and follow, successful and failing quicktest jobs and blocked dependencies, live elapsed/remaining time, and a pending-job time-limit modification within policy. Do not attempt running-job changes unless cluster privileges permit them. Confirm denied requests preserve the original submission record. Never automatically retry an uncertain mutation. Keep checkpointing, automatic resume, and experiment comparison out of this release.

Local acceptance: run each executable test suite listed in `TEST-RESULTS.txt` (shell scripts with `bash`, Python scripts with `python3`); `tests/pty_terminal.py` is a helper, not a standalone suite. Tests use mock scheduler commands. A locally passing test matrix does not certify cluster permissions or shared-filesystem latency.

## v0.7.1 — UI polish and CI
Search/filter prompts show matching local objects as you type; Enter applies the query, Esc leaves the list unchanged. `g[`/`g]` revisit locations within the current tab (100-entry session history). `yy` offers an OSC 52 copy picker when `SLURM_TUI_OSC52=1`; your SSH terminal must allow OSC 52. Otherwise it displays the selected values. Existing incremental log following remains bounded. CI runs the mock regression suite serially on Python 3.11 and 3.13; no Slurm credentials are needed. Run `bash tests/run-all.sh` locally.

## v0.8.0 — Saved run comparison
Select a saved run, then `dc` (Data / Compare saved runs) and choose another run in the same project. Compare immutable resource and command specifications, Git revision/dirty flag, scheduler state, elapsed time and exit code. Only two confirmed successful nonzero-duration runs get a runtime ratio; it is observational, not a causal speedup claim. Unknown values remain unknown. CLI: `slurm-tui project compare JOB_A JOB_B --format markdown --changed-only` (also `table`, `json`, `csv`). Redirect output to a file for export. CSV neutralizes formula-like values. No scheduler calls.

## v0.9.0 — Resource evidence
Use `du` on a run to inspect cached resource evidence and explicitly request a refresh. CLI: `slurm-tui project usage JOB [--refresh] [--json]`. Without `--refresh`, no scheduler request occurs. Refresh uses `sacct` (allocation plus job steps) or `sstat` for a running job, with a 15-second timeout. CPU efficiency is TotalCPU/(allocated CPUs × elapsed) for a completed accounting record; missing or inconsistent measurements are unavailable. MaxRSS is the largest reported step/task peak, not total job memory. Raw GPU TRES are displayed when available, not misrepresented as mean utilization. Wall-time utilization uses the accounting limit. Observations are timestamped and cached, not continuously polled. Suggestions never modify specifications.

## v0.10.0 — Research bookkeeping
Select a run and use `dn` for the research notebook or `de` to preview its Markdown report. Notes are append-only, tags and paper-result flags are user-controlled, and artifact references point to existing files inside the project (not copied or frozen). Removing a reference never deletes the file. Annotations are versioned JSON, atomically saved under the project's local state directory; the submission specification, scheduler evidence and logs are never rewritten. Examples:

```sh
slurm-tui project notebook JOB --note 'Baseline for Figure 3; convergence verified.'
slurm-tui project notebook JOB --add-tag paper
slurm-tui project notebook JOB --paper-result yes
slurm-tui project notebook JOB --artifact results/figure.dat
slurm-tui project notebook JOB --json
slurm-tui project report --paper-only > research-results.md
slurm-tui project report JOB_A JOB_B > experiment-report.md
```

Reports include saved resource specifications, observed states, Git provenance and cached resource evidence when available. A Git commit and dirty flag are not a source snapshot. No annotations, comparisons, reports or resource refreshes submit or retry jobs. Live accounting availability remains site-dependent.
