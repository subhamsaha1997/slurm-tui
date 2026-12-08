# shellcheck shell=bash
VERSION=0.11.0
PROJECT_ROOT=''
PROJECT_EXPERIMENT=''
PROJECT_CAMPAIGN=''
PROJECT_HASH=''
PROJECT_PROGRESS=no
PROJECT_CONFIG_HASH=''
PROJECT_GIT=''
PROJECT_DIRTY=''
PROJECT_DEPENDENCIES=''
PARENT_RECORD=''
PARENT_JOB_ID=''
STATE=${SLURM_TUI_STATE_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/slurm-tui}
CONF=${SLURM_TUI_CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/slurm-tui}
CACHE=$STATE/cache
REFRESH=${SLURM_TUI_REFRESH:-30}
[[ $REFRESH =~ ^[0-9]{1,4}$ ]] && (( 10#$REFRESH >= 15 )) || REFRESH=30
REFRESH=$((10#$REFRESH))
FIELDS=(name directory command partition nodes tasks cpus memory time gpus account qos constraint dependency requeue setup output env_type env_module env_target env_diagnostics)
declare -A JOB=()
msg() { printf '%s\n' "$*" >&2; }
fail() { msg "Error: $*"; return 1; }
now() { date '+%Y-%m-%dT%H:%M:%S%z'; }
atomic() { local f=$1 tmp; shift; tmp=$(mktemp "${f}.tmp.XXXXXX") || return; printf '%s\n' "$*" > "$tmp" && mv -f -- "$tmp" "$f" || { rm -f -- "$tmp"; return 1; }; }
readval() { [[ -f $1 ]] && cat -- "$1"; return 0; }
init() {
  valid_path "$STATE" && valid_path "$CONF" || { fail "State/config paths must be absolute (no %, tabs, or newlines)."; return 1; }
  mkdir -p -- "$STATE/jobs" "$CACHE" "$CONF/templates" "$CONF/environments" || return
  [[ -d $STATE && -d $CONF ]] || return 1
}
# Short-lived locks on shared storage. A stale lock is never broken automatically.
lock() { mkdir -- "$STATE/.lock" 2>/dev/null || { fail "State busy (or stale lock): $STATE/.lock. See README."; return 1; }; }
unlock() { rmdir -- "$STATE/.lock" 2>/dev/null || :; }
with_lock() { local rc; lock || return; ( trap 'unlock' EXIT; trap 'exit 130' INT; trap 'exit 143' TERM; trap 'exit 129' HUP; "$@" ); rc=$?; return "$rc"; }
# Each value lives in its own plain text file: never source saved user data.
job_defaults() {
  PARENT_RECORD=''; PARENT_JOB_ID=''
  PROJECT_ROOT=''; PROJECT_EXPERIMENT=''; PROJECT_CAMPAIGN=''; PROJECT_HASH=''; PROJECT_PROGRESS=no; PROJECT_CONFIG_HASH=''; PROJECT_GIT=''; PROJECT_DIRTY=''; PROJECT_DEPENDENCIES=''
  JOB=([name]="$(basename -- "$PWD" | tr -c 'a-zA-Z0-9_.\n-' '_')" [directory]="$PWD" [command]="" [partition]=mit_normal [nodes]=1 [tasks]=1 [cpus]=1 [memory]=4G [time]=01:00:00 [gpus]="" [account]="" [qos]="" [constraint]="" [dependency]="" [requeue]=no [setup]="" [output]="" [env_type]=inherit [env_module]="" [env_target]="" [env_diagnostics]=off)
  valid_name "${JOB[name]}" || JOB[name]=job
}
profile() {
  case $1 in
    cpu) JOB[partition]=mit_normal; JOB[time]=01:00:00; JOB[gpus]=""; JOB[requeue]=no ;;
    gpu) JOB[partition]=mit_normal_gpu; JOB[time]=01:00:00; JOB[gpus]=1; JOB[requeue]=no ;;
    quick) JOB[partition]=mit_quicktest; JOB[time]=00:10:00; JOB[gpus]=""; JOB[requeue]=no ;;
    preemptable) JOB[partition]=mit_preemptable; JOB[time]=12:00:00; JOB[gpus]=""; JOB[requeue]=no ;;
    *) fail "Unknown profile: $1 (cpu, gpu, quick, preemptable)"; return 1 ;;
  esac
}
valid_name() { [[ $1 =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}$ ]]; }
valid_path() { [[ $1 == /* && $1 != *$'\n'* && $1 != *$'\r'* && $1 != *%* && $1 != *$'\t'* ]]; }
validate() {
  local k mode=${1:-submit}
  valid_name "${JOB[name]}" || { fail 'Name must be 1-80 letters, digits, dots, underscores or hyphens.'; return 1; }
  valid_path "${JOB[directory]}" && [[ -d ${JOB[directory]} ]] || { fail 'Working directory must be an existing absolute path (no %, tabs, or newlines).'; return 1; }
  [[ $mode == template || ${JOB[command]} =~ [^[:space:]] ]] || { fail 'Command is required.'; return 1; }
  for k in nodes tasks cpus; do [[ ${JOB[$k]} =~ ^[1-9][0-9]{0,6}$ ]] || { fail "$k must be a positive integer."; return 1; }; done
  [[ ${JOB[memory]} =~ ^[1-9][0-9]*[KkMmGgTt]?$ ]] || { fail 'Memory per node: e.g. 4096, 4G, 32G.'; return 1; }
  [[ ${JOB[time]} =~ ^([0-9]+-)?[0-9]+:[0-5][0-9]:[0-5][0-9]$ && ${JOB[time]} =~ [1-9] ]] || { fail 'Time must be HH:MM:SS or D-HH:MM:SS.'; return 1; }
  [[ ${JOB[partition]} =~ ^[A-Za-z0-9_.-]+$ ]] || { fail 'Specify one partition.'; return 1; }
  for k in account qos; do [[ -z ${JOB[$k]} || ${JOB[$k]} =~ ^[A-Za-z0-9_.-]+$ ]] || { fail "Invalid $k."; return 1; }; done
  [[ -z ${JOB[gpus]} || ${JOB[gpus]} =~ ^([a-zA-Z0-9_.-]+:)?[1-9][0-9]*$ ]] || { fail 'GPUs: blank, count, or type:count (total for job).'; return 1; }
  [[ ${JOB[requeue]} == yes || ${JOB[requeue]} == no ]] || { fail 'Requeue must be yes or no.'; return 1; }
  [[ -z ${JOB[output]} ]] || valid_path "${JOB[output]}" || { fail 'Output directory must be absolute (no %, tabs, or newlines).'; return 1; }
  for k in constraint dependency; do [[ ${JOB[$k]} != *$'\n'* && ${JOB[$k]} != *$'\r'* ]] || { fail "Invalid $k."; return 1; }; done
  resolve_auto && validate_env || return
  # Syntax only: no workload or setup is ever executed on the login node.
  if ! script_body | bash -n; then fail 'Invalid shell syntax in setup or command.'; return 1; fi
  if [[ ${JOB[env_type]} == apptainer ]] && ! printf '%s\n' "${JOB[command]}" | bash -n; then fail 'Invalid container command syntax.'; return 1; fi
  return 0
}
write_spec() { local d=$1 k; mkdir -p -- "$d" || return; for k in "${FIELDS[@]}"; do printf '%s\n' "${JOB[$k]}" > "$d/$k" || return; done; }
load_spec() {
  local d=$1 k modern=0
  [[ -d $d ]] || { fail "Missing specification: $d"; return 1; }
  # A legacy record may omit all environment fields, not just some.
  for k in env_type env_module env_target env_diagnostics; do [[ ! -f $d/$k ]] || modern=1; done
  for k in "${FIELDS[@]}"; do
    [[ -f $d/$k || ( $k == env_* && $modern == 0 ) ]] || { fail "Incomplete specification: missing $k"; return 1; }
  done
  job_defaults
  for k in "${FIELDS[@]}"; do [[ ! -f $d/$k ]] || JOB[$k]=$(cat -- "$d/$k") || return 1; done
  return 0
}
load_rerun() {
  local d=$1 st id
  st=$(readval "$d/status.tsv"); st=${st%%$'\t'*}; id=$(readval "$d/job_id")
  # Do not silently duplicate a potentially accepted job.
  if [[ $st == SUBMITTING || $st == SUBMISSION_UNCERTAIN || ! $id =~ ^[0-9]+$ ]]; then
    fail 'No confirmed job ID or uncertain submission: reconcile or recover before rerunning.'; return 1
  fi
  load_spec "$d/spec" || return
  PARENT_RECORD=${d##*/}; PARENT_JOB_ID=$id
  # Dependencies refer to a prior scheduling context; require explicit opt-in.
  JOB[dependency]=''
  # A historical edit retains project membership but is a standalone run.
  PROJECT_ROOT=$(readval "$d/project_root"); PROJECT_EXPERIMENT=$(readval "$d/project_experiment")
  PROJECT_PROGRESS=$(readval "$d/project_progress"); PROJECT_PROGRESS=${PROJECT_PROGRESS:-no}
  return 0
}
save_template() { local n=$1 tmp; validate template || return 1; valid_name "$n" || { fail 'Invalid template name.'; return 1; }; [[ ! -e $CONF/templates/$n ]] || { fail 'Template already exists; choose a new name.'; return 1; }; tmp=$(mktemp -d "$CONF/templates/.draft.XXXXXX") || return; if write_spec "$tmp" && mv -T -n -- "$tmp" "$CONF/templates/$n" && [[ ! -d $tmp ]]; then return 0; fi; rm -rf -- "$tmp"; fail 'Could not save template (possibly already exists).'; }
load_template() { valid_name "$1" || { fail 'Invalid template name.'; return 1; }; load_spec "$CONF/templates/$1"; }
list_templates() { local d; for d in "$CONF/templates/"*; do [[ -d $d ]] && printf '%s\n' "${d##*/}"; done; return 0; }
# Scheduler options are passed as an argument vector (not evaluated as shell code).
args_for() {
  local output=$1 k
  ARGS=(--parsable "--job-name=${JOB[name]}" "--chdir=${JOB[directory]}" "--partition=${JOB[partition]}" "--nodes=${JOB[nodes]}" "--ntasks=${JOB[tasks]}" "--cpus-per-task=${JOB[cpus]}" "--mem=${JOB[memory]}" "--time=${JOB[time]}" "--output=$output/slurm-%j.out" "--error=$output/slurm-%j.err" --open-mode=append)
  for k in gpus account qos constraint dependency; do [[ -z ${JOB[$k]} ]] || ARGS+=("--$k=${JOB[$k]}"); done
  if [[ -n $PROJECT_ROOT && -n ${JOB[dependency]} ]]; then ARGS+=(--kill-on-invalid-dep=yes); fi
  if [[ ${JOB[requeue]} == yes ]]; then ARGS+=(--requeue); else ARGS+=(--no-requeue); fi
}
script_body() {
  local d=${1:-}
  if [[ -n $d ]]; then
    printf '%s\n' '#!/usr/bin/env bash' '# Execution evidence is separate from authoritative Slurm state.' 'set +e'
    printf '_stui_receipt=%q\n' "$d/execution.tsv"
    cat <<'RECEIPT'
_stui_id=${SLURM_JOB_ID:-}
_stui_restart=${SLURM_RESTART_COUNT:-0}
_stui_start=$(date '+%Y-%m-%dT%H:%M:%S%z')
_stui_write() {
  local tmp
  [[ $_stui_id =~ ^[0-9]+$ && $_stui_restart =~ ^[0-9]+$ ]] || return 0
  tmp=$(mktemp "${_stui_receipt}.tmp.XXXXXX") || return 0
  if ! printf '1\t%s\t%s\t%s\t%s\t%s\t%s\n' "$_stui_id" "$_stui_restart" "$1" "$_stui_start" "$2" "$3" > "$tmp" || ! mv -f -- "$tmp" "$_stui_receipt"; then
    rm -f -- "$tmp"
  fi
  return 0
}
_stui_write STARTED - -
# Keep user shell options, traps, exit, and exec inside the workload subshell.
(
RECEIPT
  fi
  printf '%s\n' '#!/usr/bin/env bash' 'set -e' 'set -o pipefail'
  if [[ $PROJECT_PROGRESS == yes ]]; then
    if [[ -n $d ]]; then printf 'export SLURM_TUI_PROGRESS_FILE=%q\n' "$d/progress.txt"; else printf '%s\n' '# SLURM_TUI_PROGRESS_FILE is set to the per-run progress.txt at submission'; fi
  fi
  env_setup_script
  printf '%s\n' '# Additional setup (user supplied)' "${JOB[setup]}"
  env_diagnostics_script "$d"
  printf '%s\n' '# Workload (user supplied)'
  if [[ ${JOB[env_type]} == apptainer ]]; then
    printf 'apptainer exec %q bash -c %q\n' "${JOB[env_target]}" "${JOB[command]}"
  else printf '%s\n' "${JOB[command]}"; fi
  if [[ -n $d ]]; then
    cat <<'RECEIPT'
)
_stui_rc=$?
_stui_write EXITED "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$_stui_rc"
exit "$_stui_rc"
RECEIPT
  fi
}
preview() {
  validate || return
  local output=${JOB[output]:-$STATE/jobs/<run>/logs}
  args_for "$output"
  printf 'Submission command (illustrative path):\n'; printf '%q ' sbatch "${ARGS[@]}" '<generated-script>'; printf '\n\n'; script_body "$STATE/jobs/<run>"
}
# Event log records observed state transitions, not events that occurred offline.
event() { printf '%s\t%s\n' "$(now)" "$2" >> "$1/events.tsv"; }
status_set() {
  local d=$1 st=$2 start=${3:-} end=${4:-} elapsed=${5:-} code=${6:-} source=${7:-local} old
  old=$(readval "$d/status.tsv"); atomic "$d/status.tsv" "$(printf '%s\t%s\t%s\t%s\t%s' "$st" "${start:--}" "${end:--}" "${elapsed:--}" "${code:--}")" || return
  atomic "$d/status_source" "$source" && atomic "$d/status_observed" "$(now)" || return
  [[ ${old%%$'\t'*} == "$st" ]] || event "$d" "$st"
  return 0
}
terminal() { case $1 in COMPLETED|FAILED|CANCELLED|TIMEOUT|OUT_OF_MEMORY|NODE_FAIL|BOOT_FAIL|DEADLINE|REVOKED|SPECIAL_EXIT) return 0;; *) return 1;; esac; }
submit_inner() {
  local d out result id rc
  validate || return
  d=$(mktemp -d "$STATE/jobs/run-$(date +%Y%m%d-%H%M%S)-XXXXXX") || return
  write_spec "$d/spec" || return
  if [[ -n $PARENT_RECORD ]]; then
    atomic "$d/parent_record" "$PARENT_RECORD" && atomic "$d/parent_job_id" "$PARENT_JOB_ID" || return
  fi
  if [[ -n $PROJECT_ROOT ]]; then
    atomic "$d/project_root" "$PROJECT_ROOT" && atomic "$d/project_experiment" "$PROJECT_EXPERIMENT" &&
      atomic "$d/project_campaign" "$PROJECT_CAMPAIGN" && atomic "$d/project_spec_hash" "$PROJECT_HASH" &&
      atomic "$d/project_progress" "$PROJECT_PROGRESS" && atomic "$d/project_config_hash" "$PROJECT_CONFIG_HASH" &&
      atomic "$d/project_git_commit" "$PROJECT_GIT" && atomic "$d/project_git_dirty" "$PROJECT_DIRTY" &&
      atomic "$d/project_dependencies" "$PROJECT_DEPENDENCIES" || return
  fi
  out=${JOB[output]:-$d/logs}; mkdir -p -- "$out" || return
  atomic "$d/output_dir" "$out" || return
  script_body "$d" > "$d/job.sh" || return
  bash -n "$d/job.sh" || { status_set "$d" INVALID_SCRIPT; return 1; }
  args_for "$out"
  printf '%q ' sbatch "${ARGS[@]}" "$d/job.sh" > "$d/submit.sh"; printf '\n' >> "$d/submit.sh"
  atomic "$d/submitted" "$(now)" || return
  status_set "$d" SUBMITTING || return
  # If interrupted after acceptance, keep this draft for manual recovery; never retry automatically.
  result=$(sbatch "${ARGS[@]}" "$d/job.sh" 2> "$d/submit.stderr"); rc=$?
  atomic "$d/submit.stdout" "$result" || { fail "Cannot persist scheduler response: $d"; return 75; }
  if (( rc != 0 )); then
    status_set "$d" SUBMISSION_UNCERTAIN; cat -- "$d/submit.stderr" >&2; fail "Submission failed or acknowledgement lost. Inspect $d before retrying."; return 75
  fi
  if [[ ! $result =~ ^[0-9]+(\;[A-Za-z0-9_.-]+)?$ ]]; then status_set "$d" SUBMISSION_UNCERTAIN; fail "Unexpected sbatch response; inspect $d/submit.stdout"; return 75; fi
  id=${result%%;*}; atomic "$d/job_id" "$id" || { fail "Slurm returned $id but record write failed: $d"; return 75; }
  atomic "$d/cluster_response" "$result" || { fail "Job $id accepted; cannot persist response."; return 75; }
  status_set "$d" SUBMITTED || { fail "Job $id accepted; cannot persist status."; return 75; }
  printf 'Submitted job %s\nRecord: %s\n' "$id" "$d"
}
submit_job() { with_lock submit_inner; }
# A dry run tests scheduler validation without actually submitting. Uses existing workdir for paths.
test_job() {
  validate || return
  local tmp rc
  tmp=$(mktemp "$CACHE/test.XXXXXX") || return
  script_body > "$tmp"; args_for "${JOB[directory]}"
  bash -n "$tmp" && sbatch --test-only "${ARGS[@]}" "$tmp"; rc=$?
  rm -f -- "$tmp"; return "$rc"
}
queue_refresh() {
  local tmp
  tmp=$(mktemp "$CACHE/queue.XXXXXX") || return
  if squeue -h -u "$(id -un)" -o '%i|%j|%T|%M|%P|%R|%S|%l|%L' > "$tmp" 2> "$CACHE/queue.error"; then
    mv -f -- "$tmp" "$CACHE/queue"; atomic "$CACHE/queue.time" "$(now)"
  else rm -f -- "$tmp"; cat "$CACHE/queue.error" >&2; return 1; fi
}
# Query one retained controller record, never infer terminal state from its absence.
# The caller bounds and rate-limits these RPCs. No all-cluster ID guesses.
controller_status() {
  local id=$1 line token key value jid='' st='' start='' end='' elapsed='' code='' owner='' user
  user=$(id -un) || return 1
  line=$(timeout -k 1s 3s scontrol -o show job "$id" 2>/dev/null) || return 1
  [[ $line != *$'\n'* ]] || return 1
  local -a words
  read -ra words <<< "$line"
  for token in "${words[@]}"; do
    key=${token%%=*}; value=${token#*=}
    case $key in
      JobId) [[ -z $jid ]] || return 1; jid=$value;;
      UserId) [[ -z $owner ]] || return 1; owner=$value;;
      JobState) [[ -z $st ]] || return 1; st=$value;;
      StartTime) start=$value;; EndTime) end=$value;; RunTime) elapsed=$value;; ExitCode) code=$value;;
    esac
  done
  [[ $jid == "$id" && $owner == "$user("* && $st =~ ^[A-Z_]+$ ]] || return 1
  case $st in
    COMPLETED) [[ $code == 0:0 ]] || return 1;;
    FAILED|CANCELLED|TIMEOUT|OUT_OF_MEMORY|NODE_FAIL|BOOT_FAIL|DEADLINE|REVOKED|SPECIAL_EXIT|PREEMPTED) ;;
    PENDING|RUNNING|COMPLETING|CONFIGURING|SUSPENDED|REQUEUED|RESIZING|STOPPED) end=''; code='';;
    *) return 1;;
  esac
  printf '%s|%s|%s|%s|%s\n' "$st" "$start" "$end" "$elapsed" "$code"
}
# Query all current jobs once, then account only tracked jobs absent from queue.
# A missing accounting row is not a terminal state. Preserve previous timestamps.
sync_inner() {
  local d id row st start end elapsed code extra old qid qname qst qelapsed qp qr qstart qlimit qleft chunk file k
  local acct_failed=0 stamp clock probes=0 source result bg=${SLURM_TUI_BACKGROUND_SYNC:-0} historical=0 last_probe interval
  local -a pending=() deferred=()
  local -A dirs=() live=() seen=() deferred_dirs=()
  atomic "$CACHE/sync.attempt" "$(now)" || return
  queue_refresh || return
  clock=$(date +%s)
  while IFS='|' read -r qid qname qst qelapsed qp qr qstart qlimit qleft; do [[ $qid =~ ^[0-9]+$ ]] && live[$qid]="$qst|$qelapsed|$qstart"; done < "$CACHE/queue"
  for d in "$STATE/jobs/"*; do
    [[ -d $d ]] || continue
    # Fast path for immutable accounting-confirmed history: no subprocess per run.
    old=''; source=''; id=''
    if [[ -f $d/status.tsv ]]; then IFS=$'\t' read -r old start end elapsed code < "$d/status.tsv" || :; fi
    if [[ -f $d/status_source ]]; then IFS= read -r source < "$d/status_source" || :; fi
    if [[ $source != scontrol ]]; then
      terminal "$old" && continue
      if [[ $old == PREEMPTED && -f $d/spec/requeue ]]; then
        IFS= read -r result < "$d/spec/requeue" || :
        [[ $result == no ]] && continue
      fi
    fi
    if [[ -f $d/job_id ]]; then IFS= read -r id < "$d/job_id" || :; fi
    [[ $id =~ ^[0-9]+$ ]] || continue
    # Automatic UI sync bounds historical accounting work; explicit sync still
    # reconciles every eligible record. Always process jobs currently in squeue.
    if [[ $bg == 1 && -z ${live[$id]+x} ]]; then
      interval=0
      if [[ $source == scontrol ]] && terminal "$old"; then interval=300
      elif [[ $old == AWAITING_ACCOUNTING ]]; then interval=120; fi
      if (( interval )); then
        last_probe=0
        if [[ -f $d/accounting_probe ]]; then IFS= read -r last_probe < "$d/accounting_probe" || :; fi
        [[ $last_probe =~ ^(0|[1-9][0-9]{0,11})$ ]] || last_probe=0
        (( last_probe <= clock )) || last_probe=0
        (( clock - last_probe >= interval )) || continue
        deferred+=("$last_probe $id"); deferred_dirs[$id]=$d
        continue
      fi
    fi
    if [[ -n ${live[$id]+x} ]]; then
      IFS='|' read -r st elapsed qstart <<< "${live[$id]}"
      case $st in RUNNING|COMPLETING|SUSPENDED) start=$qstart;; *) start='';; esac
      status_set "$d" "$st" "$start" '' "$elapsed" '' squeue || return
    else pending+=("$id"); dirs[$id]=$d; fi
  done
  # Oldest eligible probe first, so large histories cannot starve later jobs.
  if ((${#deferred[@]})); then
    while read -r stamp id; do
      (( historical < 50 )) || break
      pending+=("$id"); d=${deferred_dirs[$id]}; dirs[$id]=$d
      # Non-authoritative rate limit hint; failed writes merely permit earlier retry.
      printf '%s\n' "$clock" > "$d/accounting_probe" || :
      ((historical+=1))
    done < <(printf '%s\n' "${deferred[@]}" | sort -n -k1,1 -k2,2)
  fi
  for ((k=0; k<${#pending[@]}; k+=50)); do
    chunk=$(IFS=,; printf '%s' "${pending[*]:k:50}")
    file=$(mktemp "$CACHE/acct.XXXXXX") || return
    if ! sacct -X -n -P -j "$chunk" --format=JobID%50,State%40,Start,End,Elapsed,ExitCode > "$file" 2> "$CACHE/accounting.error"; then
      rm -f -- "$file"; cat "$CACHE/accounting.error" >&2; acct_failed=1; continue
    fi
    while IFS='|' read -r id st start end elapsed code extra; do
      [[ $id =~ ^[0-9]+$ ]] && [[ -n ${dirs[$id]+x} && -n $st ]] || continue
      st=${st%% *}; st=${st%+}; d=${dirs[$id]}
      # An active accounting row for an absent job may be stale. Try the controller instead.
      case $st in PENDING|RUNNING|COMPLETING|CONFIGURING|SUSPENDED|REQUEUED|RESIZING|STOPPED) continue;; esac
      [[ $st =~ ^[A-Z_]+$ ]] || continue
      seen[$id]=1
      status_set "$d" "$st" "$start" "$end" "$elapsed" "$code" sacct || { rm -f -- "$file"; return 1; }
    done < "$file"
    rm -f -- "$file"
  done
  # Oldest probe first; max five controller requests per refresh, one per job per minute.
  clock=$(date +%s)
  if command -v timeout >/dev/null 2>&1; then
    while read -r stamp id; do
      [[ -n $id ]] || continue
      (( probes < 5 )) || break
      (( clock - stamp >= 60 )) || continue
      d=${dirs[$id]}; atomic "$d/controller_probe" "$clock" || return
      ((probes+=1))
      if result=$(controller_status "$id"); then
        IFS='|' read -r st start end elapsed code <<< "$result"
        status_set "$d" "$st" "$start" "$end" "$elapsed" "$code" scontrol || return
        seen[$id]=1
      fi
    done < <(for id in "${pending[@]}"; do
      [[ -n ${seen[$id]+x} ]] && continue
      d=${dirs[$id]}; old=$(readval "$d/status.tsv"); old=${old%%$'\t'*}
      terminal "$old" && continue
      [[ $old == PREEMPTED && $(readval "$d/spec/requeue") == no ]] && continue
      stamp=$(readval "$d/controller_probe"); [[ $stamp =~ ^(0|[1-9][0-9]{0,11})$ ]] || stamp=0
      printf '%s %s\n' "$stamp" "$id"
    done | sort -n -k1,1 -k2,2)
  fi
  for id in "${pending[@]}"; do
    [[ -n ${seen[$id]+x} ]] && continue
    d=${dirs[$id]}; IFS=$'\t' read -r old start end elapsed code < "$d/status.tsv" || :
    # Preserve scheduler-confirmed terminal evidence even after controller purging.
    terminal "$old" && continue
    [[ $old == PREEMPTED && $(readval "$d/spec/requeue") == no ]] && continue
    (( acct_failed )) && continue
    status_set "$d" AWAITING_ACCOUNTING "$start" "$end" "$elapsed" "$code" unconfirmed || return
  done
  if (( acct_failed )); then msg 'Accounting unavailable; controller evidence applied where available.'; return 1; fi
  atomic "$CACHE/sync.time" "$(now)"
}
sync_jobs() { with_lock sync_inner; }
# Unique local record keys keep incomplete submissions inspectable.
find_record() {
  local key=$1 d found='' id
  for d in "$STATE/jobs/"*; do [[ -d $d ]] || continue; id=$(readval "$d/job_id"); if [[ ${d##*/} == "$key" || ( -n $id && $id == "$key" ) ]]; then [[ -z $found ]] || { fail 'Ambiguous job ID; use local record key.'; return 1; }; found=$d; fi; done
  [[ -n $found ]] || { fail "No tracked record: $key"; return 1; }; printf '%s\n' "$found"
}
history_rows() {
  local d id name st start end elapsed code submitted
  # Tab-separated values are safe here: name is validated, other columns scheduler-generated.
  for d in "$STATE/jobs/"*; do
    [[ -d $d ]] || continue; id=$(readval "$d/job_id"); name=$(readval "$d/spec/name"); submitted=$(readval "$d/submitted")
    st=INCOMPLETE; start=-; end=-; elapsed=-; code=-
    [[ ! -f $d/status.tsv ]] || IFS=$'\t' read -r st start end elapsed code < "$d/status.tsv"
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "${d##*/}" "${id:--}" "${name:--}" "$st" "${submitted:--}" "${start:--}" "${end:--}" "${elapsed:--}" "${code:--}"
  done | sort -r
}
history() { printf 'record\tjob_id\tname\tstate\tsubmitted\tstart\tend\telapsed\texit_code\n'; history_rows; }
show_record() {
  local d k
  d=$(find_record "$1") || return
  printf 'Record: %s\nJob ID: %s\nSubmitted: %s\nStatus (state/start/end/elapsed/exit): %s\n' "$d" "$(readval "$d/job_id")" "$(readval "$d/submitted")" "$(readval "$d/status.tsv")"
  printf 'Status source: %s | Observed: %s\n' "$(readval "$d/status_source")" "$(readval "$d/status_observed")"
  [[ ! -f $d/execution.tsv ]] || printf 'Local execution receipt (not scheduler confirmation; version/id/restart/phase/start/end/exit): %s\n' "$(readval "$d/execution.tsv")"
  [[ ! -f $d/parent_record ]] || printf 'Rerun of: %s (Slurm job %s)\n' "$(readval "$d/parent_record")" "$(readval "$d/parent_job_id")"
  [[ ! -f $d/project_root ]] || printf 'Project: %s / %s\nCampaign: %s\nGit at submission: %s (dirty: %s)\n' "$(readval "$d/project_root")" "$(readval "$d/project_experiment")" "$(readval "$d/project_campaign")" "$(readval "$d/project_git_commit")" "$(readval "$d/project_git_dirty")"
  for k in "${FIELDS[@]}"; do printf '%-12s %s\n' "$k:" "$(readval "$d/spec/$k")"; done
  local meta
  for meta in "$d"/environment-runtime-*.txt; do [[ -f $meta ]] || continue; printf '\nRuntime environment (%s):\n' "${meta##*/}"; cat -- "$meta"; done
  printf 'Output path: %s\n\nObserved events:\n' "$(readval "$d/output_dir")"; readval "$d/events.tsv"; printf '\nGenerated script:\n'; readval "$d/job.sh"
}
log_path() { local d id out; d=$(find_record "$1") || return; id=$(readval "$d/job_id"); [[ $id =~ ^[0-9]+$ ]] || { fail 'No confirmed job ID.'; return 1; }; out=$(readval "$d/output_dir"); [[ -n $out ]] || return 1; case $2 in out|err) printf '%s/slurm-%s.%s\n' "$out" "$id" "$2";; *) fail 'Log type must be out or err';; esac; }
# Explicitly associate a known accepted job with an uncertain local record.
recover_inner() {
  local d=$1 id=$2 old
  [[ $id =~ ^[0-9]+$ ]] || { fail 'Numeric job ID required.'; return 1; }
  [[ ! -f $d/job_id ]] || { fail 'Record already has a job ID.'; return 1; }
  local other
  for other in "$STATE/jobs/"*; do [[ -d $other ]] || continue; [[ $(readval "$other/job_id") != "$id" ]] || { fail 'Job ID already belongs to a tracked record.'; return 1; }; done
  old=$(readval "$d/status.tsv"); case ${old%%$'\t'*} in SUBMITTING|SUBMISSION_UNCERTAIN) ;; *) fail 'Record is not an uncertain submission.'; return 1;; esac
  atomic "$d/job_id" "$id" && status_set "$d" SUBMITTED && event "$d" 'ID manually recovered'
}
resources() { sinfo -h -o '%P|%a|%l|%D|%c|%m|%G' ; }
doctor() {
  local c bad=0
  printf 'slurm-tui %s\nBash: %s\nState: %s\nConfig: %s\n' "$VERSION" "$BASH_VERSION" "$STATE" "$CONF"
  for c in sbatch squeue sacct sinfo scontrol scancel awk sed sort grep mktemp date id tr tput stty; do if command -v "$c" >/dev/null 2>&1; then printf 'OK      %s\n' "$c"; else printf 'MISSING %s\n' "$c"; bad=1; fi; done
  for c in less jobstats git; do if command -v "$c" >/dev/null 2>&1; then printf 'OPTIONAL %s available\n' "$c"; else printf 'OPTIONAL %s unavailable\n' "$c"; fi; done
  if command -v sbatch >/dev/null 2>&1; then sbatch --version || bad=1; fi
  printf '\nPartitions (visible to scheduler; not proof of account access):\n'; resources || bad=1
  printf '\nAccounting probe:\n'; sacct -X -n -P -S today --format=JobID,State >/dev/null && printf 'OK\n' || { printf 'Unavailable or restricted\n'; bad=1; }
  return "$bad"
}
