# shellcheck shell=bash
# Optional standard-library frontend and a narrow internal backend bridge.
project_discover() {
  local p=$PWD
  while :; do
    [[ ! -f $p/experiments.toml ]] || return 0
    [[ $p != / ]] || return 1
    p=${p%/*}; p=${p:-/}
  done
}
project_capable() {
  PROJECT_PYTHON=${SLURM_TUI_PROJECT_PYTHON:-python3}
  "$PROJECT_PYTHON" -I -c 'import sys, tomllib; sys.exit(sys.version_info < (3, 11))' >/dev/null 2>&1
}
project_python() {
  project_capable || { fail 'Project commands need existing Python 3.11+ with tomllib. Load a suitable cluster module or use the Bash TUI.'; return 1; }
  exec "$PROJECT_PYTHON" -I "$ROOT/lib/project/main.py" "$@"
}
# Resolve defaults/profiles exactly once; emit NUL-delimited key/value pairs.
# The Python planner passes full resolved options back for actual submission.
project_job() {
  local action=${1:-} k
  [[ $# -ge 1 ]] || return 1; shift
  job_defaults
  case $action in
    resolve)
      parse_opts "$@" && [[ $MODE == preview ]] && validate || return 1
      for k in "${FIELDS[@]}"; do printf '%s\0%s\0' "$k" "${JOB[$k]}"; done;;
    submit)
      [[ $# -ge 9 ]] || { fail 'Missing project submission metadata'; return 1; }
      local root=$1 experiment=$2 campaign=$3 hash=$4 progress=$5 config_hash=$6 revision=$7 dirty=$8 prerequisites=$9
      shift 9
      parse_opts "$@" && [[ $MODE == preview ]] || return 1
      valid_path "$root" && valid_name "$experiment" && valid_name "$campaign" &&
        [[ $hash =~ ^[0-9a-f]{64}$ && $config_hash =~ ^[0-9a-f]{64}$ && $progress =~ ^(yes|no)$ && $revision =~ ^([0-9a-f]{40,64}|unknown)$ && $dirty =~ ^(yes|no|unknown)$ && ( -z $prerequisites || $prerequisites =~ ^[0-9]+(:[0-9]+)*$ ) ]] || { fail 'Invalid project metadata'; return 1; }
      PROJECT_ROOT=$root; PROJECT_EXPERIMENT=$experiment; PROJECT_CAMPAIGN=$campaign; PROJECT_HASH=$hash
      PROJECT_PROGRESS=$progress; PROJECT_CONFIG_HASH=$config_hash; PROJECT_GIT=$revision; PROJECT_DIRTY=$dirty; PROJECT_DEPENDENCIES=$prerequisites
      submit_job;;
    *) fail 'Invalid internal project operation'; return 1;;
  esac
}
