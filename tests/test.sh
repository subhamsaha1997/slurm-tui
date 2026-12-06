#!/usr/bin/env bash
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
APP=$ROOT/bin/slurm-tui
T=$(mktemp -d); trap 'rm -rf -- "$T"' EXIT
export SLURM_TUI_STATE_DIR=$T/state SLURM_TUI_CONFIG_DIR=$T/config MOCK=$T/mock
mkdir -p "$MOCK" "$T/bin" "$T/work dir"
export PATH="$T/bin:$PATH"
cat > "$T/bin/sbatch" <<'MOCK'
#!/usr/bin/env bash
if [[ $1 == --version ]]; then echo 'slurm 23.11.mock'; exit; fi
printf '%s\n' "$@" > "$MOCK/args"
if [[ $1 == --test-only ]]; then echo 'mock validation'; exit; fi
printf 'submit\n' >> "$MOCK/submits"
if [[ -f $MOCK/fail_submit ]]; then echo 'mock submission failure' >&2; exit 1; fi
n=$(wc -l < "$MOCK/submits"); echo "$((100+n));engaging"
MOCK
cat > "$T/bin/squeue" <<'MOCK'
#!/usr/bin/env bash
if [[ -f $MOCK/fail_queue ]]; then echo 'mock queue offline' >&2; exit 1; fi
cat "$MOCK/queue"
MOCK
cat > "$T/bin/sacct" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$MOCK/acct_calls"
if [[ -f $MOCK/fail_acct ]]; then echo 'mock accounting unavailable' >&2; exit 1; fi
cat "$MOCK/acct"
MOCK
cat > "$T/bin/sinfo" <<'MOCK'
#!/usr/bin/env bash
echo 'mit_normal|up|12:00:00|10|96|376000|(null)'
MOCK
cat > "$T/bin/scontrol" <<'MOCK'
#!/usr/bin/env bash
echo 'mock details'
MOCK
cat > "$T/bin/scancel" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "$@" > "$MOCK/cancel"
MOCK
chmod +x "$T/bin/"*
: > "$MOCK/queue"; : > "$MOCK/acct"
cd "$T/work dir"
assert() { if ! grep -Fq -- "$2" "$1"; then printf 'FAIL: %s missing %s\n' "$1" "$2" >&2; cat "$1" >&2; exit 1; fi; }
check() { printf 'PASS: %s\n' "$*"; }
"$APP" submit --name demo --command 'printf "%s\n" "hello world"' > "$T/preview"
assert "$T/preview" 'mit_normal'; [[ ! -f $MOCK/submits ]]; check 'Preview does not submit'
if "$APP" submit --command 'echo x' --cpus 0 --yes >/dev/null 2>&1; then exit 1; fi
if "$APP" submit --command 'echo x' --test --yes >/dev/null 2>&1; then exit 1; fi
[[ ! -f $MOCK/submits ]]; check 'Invalid and ambiguous submission rejected'
"$APP" submit --profile quick --name validate --command 'echo hello' --test > "$T/test"
assert "$T/test" 'mock validation'; [[ ! -f $MOCK/submits ]]; check 'Scheduler test does not submit'
"$APP" template-save cpu-demo --name demo --command 'printf "%s\n" "hello world"' --cpus 4 --setup 'export DEMO=yes'
"$APP" templates > "$T/templates"; assert "$T/templates" cpu-demo
"$APP" submit --template cpu-demo --yes > "$T/submission"; assert "$T/submission" 'Submitted job 101'; assert "$MOCK/args" '--cpus-per-task=4'; assert "$MOCK/args" "--chdir=$T/work dir"
D=$(find "$SLURM_TUI_STATE_DIR/jobs" -name job_id -print | head -n1); D=${D%/job_id}
assert "$D/job.sh" 'export DEMO=yes'; bash "$D/job.sh" > "$T/workload"; assert "$T/workload" 'hello world'; check 'Template, submission, argument quoting, saved runnable script'
printf '101|demo|PENDING|0:00|mit_normal|(Priority)|2026-12-06T12:00:00\n' > "$MOCK/queue"
"$APP" sync; "$APP" history > "$T/history"; assert "$T/history" PENDING; [[ ! -f $MOCK/acct_calls ]]; check 'Pending queue state; no accounting request for live jobs'
printf '101|demo|RUNNING|0:12|mit_normal|node1|2026-12-06T12:00:00\n' > "$MOCK/queue"
"$APP" sync; assert "$D/status.tsv" RUNNING; assert "$D/status.tsv" '2026-12-06T12:00:00'; check 'Running state and start time'
touch "$MOCK/fail_queue"; if "$APP" sync >/dev/null 2>&1; then exit 1; fi; rm "$MOCK/fail_queue"; assert "$D/status.tsv" RUNNING; check 'Queue outage preserves last state'
: > "$MOCK/queue"; touch "$MOCK/fail_acct"; if "$APP" sync >/dev/null 2>&1; then exit 1; fi; rm "$MOCK/fail_acct"; assert "$D/status.tsv" RUNNING; check 'Accounting outage preserves last state'
"$APP" sync; assert "$D/status.tsv" AWAITING_ACCOUNTING
printf '101|RUNNING|2026-12-06T12:00:00|Unknown|00:00:12|0:0\n' > "$MOCK/acct"
"$APP" sync; assert "$D/status.tsv" AWAITING_ACCOUNTING; check 'Missing and stale accounting are not completion'
printf '101|COMPLETED|2026-12-06T12:00:00|2026-12-06T12:02:00|00:02:00|0:0\n' > "$MOCK/acct"
"$APP" sync; "$APP" history > "$T/history"; assert "$T/history" COMPLETED; assert "$T/history" '2026-12-06T12:02:00'; assert "$D/events.tsv" COMPLETED
before=$(wc -l < "$MOCK/acct_calls"); "$APP" sync; after=$(wc -l < "$MOCK/acct_calls"); [[ $before == "$after" ]]; check 'Completion archived across sessions; no repeated accounting query'
"$APP" show 101 > "$T/details"; assert "$T/details" 'hello world'; path=$("$APP" log 101 out); [[ $path == "$D/logs/slurm-101.out" ]]; check 'Inspect and locate log'
"$APP" clone 101 --name rerun --yes > "$T/clone"; assert "$T/clone" 'Submitted job 102'; assert "$MOCK/args" '--job-name=rerun'; check 'Clone with overrides'
printf '102|FAILED|2026-12-06T12:03:00|2026-12-06T12:04:00|00:01:00|1:0\n' > "$MOCK/acct"
"$APP" sync; "$APP" history > "$T/history"; assert "$T/history" FAILED; assert "$T/history" '1:0'; check 'Nonzero exit and failure history'
touch "$MOCK/fail_submit"; if "$APP" submit --name uncertain --command 'echo x' --yes >/dev/null 2>&1; then exit 1; fi; rm "$MOCK/fail_submit"
"$APP" history > "$T/history"; assert "$T/history" SUBMISSION_UNCERTAIN
key=$(awk -F '\t' '$4=="SUBMISSION_UNCERTAIN"{print $1}' "$T/history")
"$APP" recover "$key" 103; "$APP" history > "$T/history"; assert "$T/history" 103; check 'Ambiguous submission retained; manual recovery'
"$APP" submit --profile preemptable --name restart --command 'echo x' --requeue yes --yes > "$T/requeue"
printf '104|PREEMPTED|2026-12-06T12:00:00|2026-12-06T12:02:00|00:02:00|0:0\n' > "$MOCK/acct"; "$APP" sync; "$APP" history > "$T/history"; assert "$T/history" PREEMPTED
printf '104|restart|PENDING|0:00|mit_preemptable|(Priority)|Unknown\n' > "$MOCK/queue"; "$APP" sync; "$APP" history > "$T/history"; assert "$T/history" $'104\trestart\tPENDING'; check 'Observed preemption and requeue transition'
mkdir "$SLURM_TUI_STATE_DIR/.lock"; if "$APP" sync >/dev/null 2>&1; then exit 1; fi; rmdir "$SLURM_TUI_STATE_DIR/.lock"; check 'Concurrent writer lock'
"$APP" doctor > "$T/doctor"; assert "$T/doctor" 'slurm 23.11.mock'; check 'Doctor against mock backend'
# Representative invalid values for each backend-validated field.
reject() { if "$APP" submit --name valid --command 'echo safe' "$@" --yes >/dev/null 2>&1; then printf 'FAIL: accepted invalid options %s\n' "$*" >&2; exit 1; fi; }
before=$(wc -l < "$MOCK/submits")
reject --name 'bad name'; reject --directory relative; reject --directory "$T/missing"
reject --command ''; reject --nodes 0; reject --tasks -1; reject --cpus 1.2
reject --memory 0G; reject --memory 4Z; reject --time 00:00:00; reject --time 0-0:00:00; reject --time 01:60:00
reject --partition 'a,b'; reject --gpus 0; reject --account 'bad account'; reject --qos 'bad/qos'
reject --constraint $'abc\nxyz'; reject --dependency $'abc\rxyz'; reject --requeue maybe
reject --output relative; reject --output "$T/bad%path"; reject --env-type other; reject --env-diagnostics excessive
reject --env-type module --env-module ''; reject --env-type inherit --env-target forbidden
reject --env-type interpreter --env-target /not-an-interpreter; reject --env-type apptainer --env-target /missing.sif
reject --env-type conda --env-module miniforge --env-target /missing-prefix
reject --env-type conda --env-module 'bad module' --env-target research
reject --profile invalid; reject --template missing; reject --environment missing
reject --unknown x; reject --command 'if'; reject --setup 'for'
[[ $(wc -l < "$MOCK/submits") == "$before" ]]; check 'Invalid resource, path, environment, shell syntax, profile, and flag matrix never submits'
# An incomplete saved spec must not silently adopt new defaults.
mv "$D/spec/cpus" "$D/spec/cpus.saved"
if "$APP" rerun 101 --yes >/dev/null 2>&1; then exit 1; fi
mv "$D/spec/cpus.saved" "$D/spec/cpus"; check 'Incomplete historical record rejected'
# Preview must neither submit nor run workload/setup on login node.
"$APP" rerun 101 --setup "touch '$T/setup-executed'" --command "touch '$T/workload-executed'" > "$T/rerun-preview"
[[ ! -e $T/setup-executed && ! -e $T/workload-executed && $(wc -l < "$MOCK/submits") == "$before" ]]
check 'Rerun preview is non-executing and non-submitting'
# Recovering an uncertain record to an already recorded job ID is rejected.
touch "$MOCK/fail_submit"; if "$APP" submit --name uncertain2 --command 'echo x' --yes >/dev/null 2>&1; then exit 1; fi; rm "$MOCK/fail_submit"
key=$("$APP" history | awk -F '\t' '$4=="SUBMISSION_UNCERTAIN"{print $1; exit}')
if "$APP" recover "$key" 101 >/dev/null 2>&1; then exit 1; fi
if "$APP" rerun "$key" --yes >/dev/null 2>&1; then exit 1; fi
check 'Uncertain record cannot be rerun or assigned a duplicate ID'
printf '\nAll mock integration tests passed. No real jobs were submitted.\n'
