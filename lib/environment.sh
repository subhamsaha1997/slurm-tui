# shellcheck shell=bash
ENV_FIELDS=(env_type env_module env_target env_diagnostics)
# Project files are parsed as data, never sourced. Nearest file wins.
project_file() {
  local d=$1
  while [[ $d == /* && $d != / && $d != "$HOME" ]]; do
    if [[ -f $d/.slurm-tui.conf ]]; then printf '%s\n' "$d/.slurm-tui.conf"; return; fi
    [[ ! -e $d/.git ]] || break
    d=${d%/*}; [[ -n $d ]] || d=/
  done
  return 1
}
project_defaults() {
  local f k v l
  f=$(project_file "${JOB[directory]}") || return 0
  while IFS= read -r l || [[ -n $l ]]; do
    [[ $l =~ ^[[:space:]]*(#|$) ]] && continue
    [[ $l == *=* ]] || { fail "Invalid project setting in $f"; return 1; }
    k=${l%%=*}; v=${l#*=}
    case $k in
      name|command|partition|nodes|tasks|cpus|memory|time|gpus|account|qos|constraint|dependency|requeue|env_type|env_module|env_target|env_diagnostics) JOB[$k]=$v;;
      *) fail "Unknown project setting: $k in $f"; return 1;;
    esac
  done < "$f"
  msg "Project defaults: $f"
}
new_job() {
  job_defaults
  JOB[env_diagnostics]=basic
  # Determine the explicitly requested workdir before reading project defaults.
  # Skip values of other options, including command strings that look like flags.
  local flag
  while (($#)); do
    flag=$1; shift
    case $flag in
      --yes|--test) ;;
      --*) (($#)) || break; if [[ $flag == --directory ]]; then JOB[directory]=$1; fi; shift;;
      *) break;;
    esac
  done
  project_defaults
}
# Only load modules in a subprocess for discovery. Batch scripts initialize them independently.
module_init() {
  type module >/dev/null 2>&1 && return 0
  local f
  for f in /etc/profile.d/modules.sh /etc/profile.d/lmod.sh /usr/share/lmod/lmod/init/bash /usr/share/Modules/init/bash; do
    [[ -r $f ]] || continue
    source "$f" >/dev/null 2>&1 || continue
    type module >/dev/null 2>&1 && return 0
  done
  return 1
}
# Discover project-local venvs, then active environments. No recursive scan.
local_envs() {
  local d=$1 p
  while [[ $d == /* && $d != / ]]; do
    for p in "$d/.venv" "$d/venv"; do
      [[ -f $p/pyvenv.cfg && -r $p/bin/activate && -x $p/bin/python ]] && printf 'venv\t%s\n' "$p"
    done
    [[ $d != "$HOME" && ! -e $d/.git && ! -f $d/.slurm-tui.conf ]] || break
    d=${d%/*}; [[ -n $d ]] || d=/
  done
}
active_envs() {
  if [[ -n ${VIRTUAL_ENV:-} && -r $VIRTUAL_ENV/bin/activate && -x $VIRTUAL_ENV/bin/python ]]; then printf 'venv\t%s\n' "$VIRTUAL_ENV"; fi
  if [[ -n ${CONDA_PREFIX:-} && -d $CONDA_PREFIX/conda-meta ]]; then printf 'conda\t%s\n' "$CONDA_PREFIX"; fi
  return 0
}
# Full discovery is on demand. Conda's human-readable list has absolute paths;
# keep the whole path (including spaces), and validate it on disk.
conda_envs() (
  local row p
  if ! command -v conda >/dev/null 2>&1; then
    module_init && module load "${JOB[env_module]:-miniforge}" >/dev/null 2>&1 || return 0
  fi
  while IFS= read -r row; do
    [[ $row =~ ^[^#]*/ ]] || continue
    p=/${row#*/}; p=${p%$'\r'}
    [[ -d $p/conda-meta ]] && printf 'conda\t%s\n' "$p"
  done < <(conda env list 2>/dev/null)
  return 0
)
discover_envs() { { local_envs "${JOB[directory]}"; active_envs; conda_envs; } | awk '!seen[$0]++'; }
list_modules() ( module_init || { fail 'Environment Modules unavailable'; return 1; }; module avail miniforge 2>&1; )
set_candidate() {
  local type=$1 target=$2
  JOB[env_type]=$type; JOB[env_target]=$target
  if [[ $type == conda && -z ${JOB[env_module]} ]]; then JOB[env_module]=miniforge; fi
  if [[ $type == venv ]]; then JOB[env_module]=''; fi
}
# Auto is explicit opt-in. Do not select an arbitrary environment from a list.
resolve_auto() {
  [[ ${JOB[env_type]} == auto ]] || return 0
  local -a candidates=()
  local row type target
  mapfile -t candidates < <(local_envs "${JOB[directory]}" | awk '!seen[$0]++')
  if (( ${#candidates[@]} == 0 )); then mapfile -t candidates < <(active_envs | awk '!seen[$0]++'); fi
  if (( ${#candidates[@]} != 1 )); then fail 'Auto needs exactly one project-local or active environment. Use environments / D to choose explicitly.'; return 1; fi
  row=${candidates[0]}; IFS=$'\t' read -r type target <<< "$row"; set_candidate "$type" "$target"
  msg "Selected environment: $type $target"
}
validate_env() {
  local t=${JOB[env_type]} m=${JOB[env_module]} p=${JOB[env_target]}
  [[ -z $m || $m =~ ^[A-Za-z0-9][A-Za-z0-9_./+-]*$ ]] || { fail 'Invalid module name (one module; use setup for additional modules).'; return 1; }
  case ${JOB[env_diagnostics]} in off|basic|packages) ;; *) fail 'Diagnostics: off, basic, or packages.'; return 1;; esac
  case $t in
    inherit|custom) [[ -z $p && -z $m ]] || { fail 'Clear env_target and env_module for inherit/custom; use setup.'; return 1; };;
    module) [[ -n $m && -z $p ]] || { fail 'Module type needs env_module and no env_target.'; return 1; };;
    conda) [[ -n $m ]] || { fail 'Conda needs env_module (e.g. miniforge).'; return 1; }
      if [[ $p == /* ]]; then valid_path "$p" && [[ -d $p/conda-meta ]] || { fail 'Conda prefix does not exist or is invalid.'; return 1; }; else [[ $p =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]*$ ]] || { fail 'Conda target must be a name or absolute prefix.'; return 1; }; fi;;
    venv) valid_path "$p" && [[ -r $p/bin/activate && -x $p/bin/python ]] || { fail 'Venv needs an absolute existing environment path with bin/activate and bin/python.'; return 1; };;
    interpreter) valid_path "$p" && [[ -f $p && -x $p ]] || { fail 'Interpreter needs an absolute executable path.'; return 1; };;
    apptainer) valid_path "$p" && [[ -f $p && -r $p ]] || { fail 'Apptainer needs an absolute readable local image path.'; return 1; };;
    *) fail 'Environment type: inherit, custom, module, conda, venv, interpreter, apptainer, auto.'; return 1;;
  esac
}
env_setup_script() {
  local t=${JOB[env_type]} m=${JOB[env_module]} p=${JOB[env_target]}
  printf '# Managed environment: %s\n' "$t"
  if [[ -n $m ]]; then declare -f module_init; printf 'module_init || { echo "Environment Modules unavailable" >&2; exit 1; }\nmodule load %q\n' "$m"; fi
  case $t in
    conda) printf 'source activate %q\n' "$p";;
    venv) printf 'source %q\n' "$p/bin/activate";;
    interpreter) printf 'export SLURM_TUI_PYTHON=%q\nexport PATH=%q:"$PATH"\n' "$p" "${p%/*}";;
  esac
}
# Diagnostics run on the allocated node, never as a workload on the login node.
# Write separate files for requeues, without collecting environment secrets.
env_diagnostics_script() {
  local d=$1 mode=${JOB[env_diagnostics]}
  [[ $mode != off ]] || return 0
  if [[ -n $d ]]; then printf 'diagnostic_file=%q/environment-runtime-"${SLURM_RESTART_COUNT:-0}".txt\n' "$d"; else printf 'diagnostic_file=/dev/stdout # preview / validation only\n'; fi
  printf '%s\n' '(' '  set +e' '  printf "Host: %s\n" "$(hostname)"' '  printf "CONDA_PREFIX=%s\nVIRTUAL_ENV=%s\n" "${CONDA_PREFIX:-}" "${VIRTUAL_ENV:-}"' '  type module >/dev/null 2>&1 && module list' '  py=${SLURM_TUI_PYTHON:-}' '  [[ -n $py ]] || py=$(command -v python || command -v python3 || :)' '  if [[ -n $py ]]; then printf "Python: %s\n" "$py"; "$py" --version; fi'
  if [[ ${JOB[env_type]} == apptainer ]]; then
    printf '  printf "Container: %%s\\n" %q\n  apptainer exec %q python --version\n' "${JOB[env_target]}" "${JOB[env_target]}"
    if [[ $mode == packages ]]; then printf '  apptainer exec %q python -m pip freeze\n' "${JOB[env_target]}"; fi
  elif [[ $mode == packages ]]; then printf '%s\n' '  if [[ -n $py ]]; then "$py" -m pip freeze; fi'; fi
  printf '%s\n' ') > "$diagnostic_file" 2>&1 || :'
}
list_env_profiles() { local d; for d in "$CONF/environments/"*; do [[ -d $d ]] && printf '%s\n' "${d##*/}"; done; return 0; }
load_env_profile() {
  local n=$1 k d
  valid_name "$n" || { fail 'Invalid environment profile name.'; return 1; }
  d=$CONF/environments/$n; [[ -d $d ]] || { fail "No environment profile: $n"; return 1; }
  for k in "${ENV_FIELDS[@]}"; do [[ -f $d/$k ]] || { fail "Incomplete environment profile: $n"; return 1; }; done
  for k in "${ENV_FIELDS[@]}"; do JOB[$k]=$(readval "$d/$k"); done
}
save_env_profile() {
  local n=$1 d k
  valid_name "$n" && [[ $n != auto ]] || { fail 'Invalid or reserved environment profile name.'; return 1; }
  resolve_auto && validate_env || return 1
  [[ ! -e $CONF/environments/$n ]] || { fail 'Environment profile exists; choose a new name.'; return 1; }
  d=$(mktemp -d "$CONF/environments/.draft.XXXXXX") || return
  for k in "${ENV_FIELDS[@]}"; do printf '%s\n' "${JOB[$k]}" > "$d/$k" || { rm -rf -- "$d"; return 1; }; done
  if mv -T -n -- "$d" "$CONF/environments/$n" && [[ ! -d $d ]]; then return 0; fi
  rm -rf -- "$d"; fail 'Could not save environment profile.'
}
