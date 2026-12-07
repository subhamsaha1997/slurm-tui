# shellcheck shell=bash
# Terminal rendering: use alternate screen, restore on normal exit/signals.
UI_ACTIVE=0
SCREEN=active
SELECTED=0
OFFSET=0
FILTER=''
NOTICE=''
LAST_REFRESH=0
ROWS=24
COLS=80
PAGE=12
KEY=''
declare -a ITEMS=() KEYS=() FRAME=() OLD_FRAME=()
UI_RESIZED=1
FRAME_INVALID=1
LIST_STALE=1
LIST_TIME=''
LIST_ANCHOR=''
EOF_INPUT=0
SMALL=0
ui_enter() { [[ -t 0 && -t 1 && ${TERM:-dumb} != dumb ]] || { fail 'Interactive TUI requires a terminal. Try --help.'; return 1; }; UI_ACTIVE=1; UI_RESIZED=1; FRAME_INVALID=1; printf '\033[?1049h\033[?25l\033[?2004h'; }
ui_leave() { if (( UI_ACTIVE )); then printf '\033[0m\033[?25h\033[?2004l\033[?1049l'; UI_ACTIVE=0; fi; FRAME_INVALID=1; }
ui_size() {
  if (( UI_RESIZED )); then
    UI_RESIZED=0
    COLS=$(tput cols 2>/dev/null || echo 80); ROWS=$(tput lines 2>/dev/null || echo 24)
    [[ $COLS =~ ^[1-9][0-9]*$ ]] || COLS=80; [[ $ROWS =~ ^[1-9][0-9]*$ ]] || ROWS=24
    FRAME_INVALID=1
  fi
  SMALL=0; (( ROWS<10 || COLS<40 )) && SMALL=1
  PAGE=$((ROWS-8)); (( PAGE<1 )) && PAGE=1; return 0
}
# Bash builtins only: no subprocess per row. LC_ALL=C is set by the launcher.
clean() { printf '%s' "${1//[[:cntrl:]]/}"; }
frame_begin() { FRAME=(); }
line() {
  local s=${1//[[:cntrl:]]/} width=$((COLS-1))
  ((width<0)) && width=0
  FRAME+=("${2:-0}|${s:0:width}")
}
header() { line "slurm-tui  $VERSION  |  $1" '1;36'; line 'a Active  h History  n New  t Templates  p Partitions  ? Help  q Quit'; line '--------------------------------------------------------------------------------------------------------------------------------'; }
footer() { line '--------------------------------------------------------------------------------------------------------------------------------'; line "$1"; [[ -z $NOTICE ]] || line "$NOTICE" 33; }
# Render only changed rows, in one terminal write. No newlines/scrolling.
frame_commit() {
  local i n row old style text chunk buffer=''
  if (( FRAME_INVALID )); then buffer=$'\e[0m\e[H\e[2J'; OLD_FRAME=(); FRAME_INVALID=0; fi
  n=${#FRAME[@]}; (( ${#OLD_FRAME[@]}>n )) && n=${#OLD_FRAME[@]}
  ((n>ROWS)) && n=$ROWS
  for ((i=0;i<n;i++)); do
    row=${FRAME[i]:-}; old=${OLD_FRAME[i]:-}
    [[ $row != "$old" ]] || continue
    style=${row%%|*}; text=${row#*|}; [[ -n $style ]] || style=0
    printf -v chunk '\033[%d;1H\033[0m\033[2K\033[%sm%s\033[0m' "$((i+1))" "$style" "$text"
    buffer+=$chunk
  done
  OLD_FRAME=("${FRAME[@]}")
  [[ -z $buffer ]] || printf '%s' "$buffer"
  return 0
}
getkey() {
  local first='' rest=''
  KEY=''
  local rc
  IFS= read -rsn1 -t 1 first; rc=$?
  if (( rc != 0 )); then
    if (( rc==1 && ! UI_RESIZED )); then EOF_INPUT=1; fi
    return 1
  fi
  if [[ $first == $'\e' ]]; then
    IFS= read -rsn1 -t 0.08 rest || :
    if [[ $rest == '[' || $rest == O ]]; then
      # Consume complete CSI/SS3 sequences; unsupported keys are harmless.
      local seq='' ch count=0
      while ((count<24)); do
        IFS= read -rsn1 -t 0.08 ch || break
        seq+=$ch; ((count++))
        [[ $ch == [@-~] ]] && break
      done
      if [[ $seq == '200~' ]]; then
        local tail='' pastechar
        while IFS= read -rsn1 -t 1 pastechar; do
          tail+=$pastechar; if ((${#tail}>6)); then tail=${tail: -6}; fi
          [[ $tail == $'\e[201~' ]] && break
        done
      fi
      case $seq in A) KEY=k;; B) KEY=j;; H|1~|7~) KEY=g;; F|4~|8~) KEY=G;; 5~) KEY=pageup;; 6~) KEY=pagedown;; esac
    elif [[ -z $rest ]]; then KEY=escape; fi
  elif [[ -z $first ]]; then KEY=enter; else KEY=$first; fi
  return 0
}
prompt() { FRAME_INVALID=1; printf '\033[%d;1H\033[0m\033[2K\033[?25h%s' "$ROWS" "${1//[[:cntrl:]]/}"; IFS= read -er ANSWER || { ANSWER=''; printf '\033[?25l\033[?2004h'; return 1; }; printf '\033[?25l\033[?2004h'; }
confirm() { prompt "$1 [y/N] " && [[ $ANSWER == y || $ANSWER == Y ]]; }
pause_view() { printf '\nPress Enter to return...'; IFS= read -r _ || :; }
view_file() {
  local path=$1
  [[ -f $path ]] || { NOTICE="File not available yet: $path"; return; }
  ui_leave
  if command -v less >/dev/null 2>&1; then LESSSECURE=1 LESS= less -- "$path"; else cat -v -- "$path"; pause_view; fi
  ui_enter
}
view_command() {
  local tmp
  tmp=$(mktemp "$CACHE/view.XXXXXX") || return
  local rc=0
  "$@" > "$tmp" 2>&1 || rc=$?
  view_file "$tmp"; rm -f -- "$tmp"
  if ((rc)); then NOTICE="Operation failed (exit $rc); see displayed details."; fi
}
refresh_ui() {
  local out
  if (( ! LIST_STALE )); then LIST_ANCHOR=${KEYS[$SELECTED]:-}; fi
  if out=$(sync_jobs 2>&1); then NOTICE="Updated $(readval "$CACHE/sync.time")"; else NOTICE="Refresh failed; cached data: ${out%%$'\n'*}"; fi
  LAST_REFRESH=$SECONDS; LIST_STALE=1
}
change_screen() { SCREEN=$1; SELECTED=0; OFFSET=0; FILTER=''; NOTICE=''; LIST_ANCHOR=''; LIST_STALE=1; }
collect_items() {
  local id name state elapsed part reason qstart qlimit qleft key submitted start end code d label
  ITEMS=(); KEYS=()
  case $SCREEN in
    active)
      [[ -f $CACHE/queue ]] || return 0
      while IFS='|' read -r id name state elapsed part reason qstart qlimit qleft; do
        [[ -n $id ]] || continue
        printf -v label '%-12s %-23.23s %-15.15s %-12.12s %s %s' "$id" "$name" "$state" "$elapsed" "$part" "$reason"
        [[ -z $FILTER || ${label,,} == *"${FILTER,,}"* ]] || continue
        ITEMS+=("$label"); KEYS+=("$id")
      done < "$CACHE/queue" ;;
    history)
      while IFS=$'\t' read -r key id name state submitted start end elapsed code; do
        printf -v label '%-12s %-22.22s %-21.21s %-19.19s %s' "$id" "$name" "$state" "$end" "$key"
        [[ -z $FILTER || ${label,,} == *"${FILTER,,}"* ]] || continue
        ITEMS+=("$label"); KEYS+=("$key")
      done < <(history_rows) ;;
    templates)
      while IFS= read -r name; do [[ -z $FILTER || ${name,,} == *"${FILTER,,}"* ]] || continue; ITEMS+=("$name"); KEYS+=("$name"); done < <(list_templates) ;;
  esac
  return 0
}
clamp() { local n=${#ITEMS[@]}; (( SELECTED<0 )) && SELECTED=0; (( SELECTED>=n )) && SELECTED=$((n-1)); (( SELECTED<0 )) && SELECTED=0; (( SELECTED<OFFSET )) && OFFSET=$SELECTED; (( SELECTED>=OFFSET+PAGE )) && OFFSET=$((SELECTED-PAGE+1)); return 0; }
draw_list() {
  local i title cols hint
  ui_size
  if (( LIST_STALE )); then
    collect_items; LIST_STALE=0
    if [[ -n $LIST_ANCHOR ]]; then
      local found=0
      for i in "${!KEYS[@]}"; do if [[ ${KEYS[$i]} == "$LIST_ANCHOR" ]]; then SELECTED=$i; found=1; break; fi; done
      if (( ! found )); then SELECTED=0; OFFSET=0; NOTICE="Selected job no longer listed; selection reset."; fi
      LIST_ANCHOR=''
    fi
    if [[ $SCREEN == active ]]; then LIST_TIME=$(readval "$CACHE/queue.time"); fi
  fi
  clamp; frame_begin
  if (( SMALL )); then line "Terminal too small (40x10 minimum)."; line "Resize or q to quit."; frame_commit; return; fi
  case $SCREEN in
    active) title="Active jobs (all your Slurm jobs) | $LIST_TIME"; cols='JOB ID       NAME                    STATE           ELAPSED      PARTITION / REASON'; hint='Enter Details  o Output  e Error  c Cancel  R Edit/rerun  u Utilization  r Refresh  / Filter';;
    history) title='History (submitted through this tool)'; cols='JOB ID       NAME                   STATE                 END                 RECORD'; hint='Enter Record  o Output  e Error  R Edit/rerun  u Utilization  r Sync  / Filter';;
    templates) title='Templates'; cols='NAME'; hint='Enter Load template  n New job  / Filter';;
  esac
  header "$title"; line "$cols"
  if (( ${#ITEMS[@]} == 0 )); then line '(No matching records)'; fi
  for ((i=OFFSET; i<OFFSET+PAGE && i<${#ITEMS[@]}; i++)); do
    if (( i==SELECTED )); then line "${ITEMS[$i]}" 7; else line "${ITEMS[$i]}"; fi
  done
  footer "$hint | ${#ITEMS[@]} rows${FILTER:+ | filter: $FILTER}"
  frame_commit
}
edit_value() {
  local k=$1 cur=${JOB[$1]} kind
  if kind=$(path_kind "$k"); then
    path_prompt "$kind" "$k [$(clean "$cur")] (blank keeps, ! clears): " || return
  else prompt "$k [$(clean "$cur")] (blank keeps, ! clears): " || return; fi
  if [[ $ANSWER == '!' ]]; then JOB[$k]=''; elif [[ -n $ANSWER ]]; then path_edit_value "$k" "$ANSWER"; fi
}
edit_external() {
  local k=$1 temp editor
  editor=${EDITOR:-vi}
  # EDITOR is an executable path/name, not a shell expression.
  command -v "$editor" >/dev/null 2>&1 || { NOTICE="Editor unavailable: $editor"; return; }
  temp=$(mktemp "$CACHE/edit.XXXXXX") || return
  printf '%s\n' "${JOB[$k]}" > "$temp"
  ui_leave; if "$editor" "$temp"; then JOB[$k]=$(cat -- "$temp"); else NOTICE="Editor exited unsuccessfully; previous value kept."; fi; ui_enter; rm -f -- "$temp"
}
choose_environment() {
  local -a choices=() profiles=()
  local n row t target old_type=${JOB[env_type]} old_module=${JOB[env_module]} old_target=${JOB[env_target]}
  mapfile -t choices < <(discover_envs)
  mapfile -t profiles < <(list_env_profiles)
  ui_leave
  printf '\nEnvironment choices (existing environments only):\n'
  for ((n=0;n<${#choices[@]};n++)); do printf '%3d  %s\n' "$((n+1))" "$(clean "${choices[$n]}")"; done
  printf '\nSaved profiles:\n'
  for ((n=0;n<${#profiles[@]};n++)); do printf 'p%-3d %s\n' "$((n+1))" "${profiles[$n]}"; done
  printf '\nNumber, pNUMBER, i (inherit), m (miniforge), a (auto), or blank (cancel): '
  IFS= read -r row || row=''
  ui_enter
  case $row in
    i) JOB[env_type]=inherit; JOB[env_module]=''; JOB[env_target]='';;
    m) JOB[env_type]=module; JOB[env_module]=miniforge; JOB[env_target]='';;
    a) JOB[env_type]=auto; JOB[env_module]=''; JOB[env_target]=''; if ! resolve_auto 2>/dev/null; then JOB[env_type]=$old_type; JOB[env_module]=$old_module; JOB[env_target]=$old_target; NOTICE='Auto ambiguous or unavailable; previous environment kept.'; return; fi;;
    p*) n=${row#p}; if [[ $n =~ ^[1-9][0-9]{0,5}$ ]] && (( n<=${#profiles[@]} )); then if ! load_env_profile "${profiles[n-1]}" 2>/dev/null; then NOTICE="Cannot load environment profile."; return; fi; else NOTICE="Invalid environment profile selection."; return; fi;;
    '') return;;
    *) n=$row; if [[ $n =~ ^[1-9][0-9]{0,5}$ ]] && (( n<=${#choices[@]} )); then IFS=$'\t' read -r t target <<< "${choices[n-1]}"; JOB[env_module]=''; set_candidate "$t" "$target"; else NOTICE='Invalid environment selection.'; return; fi;;
  esac
  [[ ${JOB[env_type]} == inherit || ${JOB[env_diagnostics]} != off ]] || JOB[env_diagnostics]=basic
  NOTICE="Environment: ${JOB[env_type]} ${JOB[env_target]}"
}
job_form() {
  local ix=0 off=0 i k value out p form_dirty=1 rc title='New job / edit specification' changed=0
  local -A original=()
  for k in "${FIELDS[@]}"; do original[$k]=${JOB[$k]}; done
  NOTICE='Edit fields; command and setup may contain shell code.'
  if [[ -n $PARENT_RECORD ]]; then
    title="Edit / rerun job ${PARENT_JOB_ID:-$PARENT_RECORD}"
    NOTICE='Original kept; dependency cleared. Submit creates a new job.'
  fi
  while :; do
    if (( UI_RESIZED )); then form_dirty=1; fi
    if (( form_dirty )); then
      ui_size; PAGE=$((ROWS-9)); ((PAGE<1)) && PAGE=1
      frame_begin
      ((ix<off)) && off=$ix; ((ix>=off+PAGE)) && off=$((ix-PAGE+1))
      if (( SMALL )); then line "Terminal too small (40x10 minimum)."; line "Resize or q to go back."; frame_commit; form_dirty=0
      else
      header "$title"
      line 'D: environment | W: save env | p: resources | E: editor | b: browse | S: workloads'
      for ((i=off;i<off+PAGE && i<${#FIELDS[@]};i++)); do
        k=${FIELDS[$i]}; value=${JOB[$k]}; value=${value//$'\n'/'; '}; [[ -n $value ]] || value='(default / empty)'
        printf -v value '%-13s %s' "$k" "$value"
        if ((i==ix)); then line "$value" 7; else line "$value"; fi
      done
      footer 'j/k Move  Enter Edit  v Preview  T Test  s Submit  w Template  q Back'
      frame_commit; form_dirty=0
      fi
    fi
    if ! getkey; then (( EOF_INPUT )) && return 0; continue; fi
    form_dirty=1
    k=${FIELDS[$ix]}
    if (( SMALL )) && [[ $KEY != q && $KEY != escape ]]; then continue; fi
    case $KEY in
      j) ((ix<${#FIELDS[@]}-1)) && ((ix++));;
      k) ((ix>0)) && ((ix--));;
      g) ix=0;; G) ix=$((${#FIELDS[@]}-1));;
      pageup) ix=$((ix-PAGE)); ((ix<0)) && ix=0;;
      pagedown) ix=$((ix+PAGE)); ((ix>=${#FIELDS[@]})) && ix=$((${#FIELDS[@]}-1));;
      enter) edit_value "$k";; E) edit_external "$k";;
      b) path_browser "$k";; S) path_browser command 1;;
      p) if prompt 'Profile (cpu/gpu/quick/preemptable): '; then case $ANSWER in cpu|gpu|quick|preemptable) profile "$ANSWER"; NOTICE="Profile: $ANSWER";; *) NOTICE="Unknown profile";; esac; fi;;
      D) choose_environment;;
      W) if prompt 'New environment profile name: ' && [[ -n $ANSWER ]]; then if out=$(save_env_profile "$ANSWER" 2>&1); then NOTICE="Saved environment $ANSWER"; else NOTICE=$out; fi; fi;;
      v) view_command preview;; T) if confirm 'Run scheduler validation (no submission)?'; then view_command test_job; fi;;
      w) if prompt 'New template name: ' && [[ -n $ANSWER ]]; then if out=$(save_template "$ANSWER" 2>&1); then NOTICE="Saved template $ANSWER"; else NOTICE=$out; fi; fi;;
      s) if confirm 'Submit this job to Slurm?'; then
          if out=$(submit_job 2>&1); then change_screen active; refresh_ui; NOTICE=${out%%$'\n'*}; return 0; else
            rc=$?; NOTICE=${out//$'\n'/'; '}
            if ((rc==75)); then change_screen history; NOTICE='Submission uncertain. Inspect history; do not retry until reconciled.'; return 0; fi
          fi
        fi;;
      q|escape)
        changed=0
        for k in "${FIELDS[@]}"; do [[ ${JOB[$k]} == "${original[$k]}" ]] || changed=1; done
        if (( changed )) && ! confirm 'Discard unsaved job edits?'; then continue; fi
        LIST_ANCHOR=${KEYS[$SELECTED]:-}; LIST_STALE=1; return 0;;
      *) form_dirty=0;;
    esac
  done
}
show_help() { cat <<'HELP'
slurm-tui — keyboard help

 a/h/t     active jobs / history / templates
 n         new job (defaults to current directory)
 p         live partition list (on demand)
 j/k       move selection; arrow keys also work
 g/G       first/last item
 /         filter current list (blank clears)
 Enter     inspect selected job or load template
 o/e       view stdout/stderr for tracked job
 c         cancel selected active job (confirmation)
 R/C       edit and rerun tracked job (C is an alias)
 u         jobstats, if installed on cluster
 r         refresh queue and reconcile accounting
 q         quit / back

 In the form: Enter edits a value, ! clears it, E opens $EDITOR.
 Tab completes paths in relevant fields; b browses; S suggests workloads.
 v previews, T validates with sbatch --test-only, w saves template,
 s submits after confirmation. p chooses a built-in profile.
 D discovers/selects an environment; W saves the environment profile.
 Edit env_type, env_module, env_target, env_diagnostics directly for
 custom choices. Auto selects only an unambiguous local/active environment.

 Active jobs refresh every 30 seconds by default (r forces refresh).
 Editing, history and templates never poll automatically. No daemon.
 Only jobs submitted using this tool are kept in the local history.
HELP
}
inspect_active() { local id=$1 d; if d=$(find_record "$id" 2>/dev/null); then show_record "$id"; printf '\nLive Slurm details:\n'; fi; scontrol show job "$id"; }
run_tui() {
  local key out id path d dirty=1 initial_record=${1:-}
  ui_enter || return
  trap 'ui_leave' EXIT; trap 'exit 130' INT; trap 'exit 143' TERM; trap 'exit 129' HUP; trap 'UI_RESIZED=1' WINCH
  refresh_ui
  if [[ -n $initial_record ]]; then change_screen history; job_form; fi
  while :; do
    if (( UI_RESIZED )); then dirty=1; fi
    if (( dirty )); then draw_list; dirty=0; fi
    if ! getkey; then
      (( EOF_INPUT )) && break
      if [[ $SCREEN == active ]] && (( SECONDS-LAST_REFRESH>=REFRESH )); then refresh_ui; dirty=1; fi
      continue
    fi
    dirty=1
    key=${KEYS[$SELECTED]:-}
    if (( SMALL )) && [[ $KEY != q && $KEY != escape ]]; then continue; fi
    case $KEY in
      q|escape) break;; a) change_screen active;; h) change_screen history;; t) change_screen templates;;
      j) ((SELECTED++));; k) ((SELECTED--));; g) SELECTED=0;; G) SELECTED=$((${#ITEMS[@]}-1));; pageup) SELECTED=$((SELECTED-PAGE));; pagedown) SELECTED=$((SELECTED+PAGE));;
      r) if [[ $SCREEN == templates ]]; then LIST_STALE=1; NOTICE="Templates reloaded."; else refresh_ui; fi;; /) if prompt 'Filter (blank clears): '; then FILTER=$ANSWER; SELECTED=0; OFFSET=0; LIST_ANCHOR=''; LIST_STALE=1; fi;;
      '?') view_command show_help;; p) view_command resources;;
      n) FRAME_INVALID=1; if new_job; then job_form; else NOTICE="Invalid project configuration"; fi;;
      enter) [[ -n $key ]] || continue; case $SCREEN in active) view_command inspect_active "$key";; history) view_command show_record "$key";; templates) if load_template "$key"; then job_form; else NOTICE="Cannot load template: $key"; fi;; esac;;
      R|C) [[ -n $key && $SCREEN != templates ]] || continue
        if d=$(find_record "$key" 2>&1); then
          if load_rerun "$d" 2>/dev/null; then job_form; else NOTICE='Cannot rerun: incomplete or uncertain record. Inspect history.'; fi
        else NOTICE=$d; fi;;
      o|e) [[ -n $key && $SCREEN != templates ]] || continue; if [[ $KEY == o ]]; then out=out; else out=err; fi; if path=$(log_path "$key" "$out" 2>&1); then view_file "$path"; else NOTICE=$path; fi;;
      c) [[ -n $key && $SCREEN == active ]] || continue
        if [[ ! $key =~ ^[0-9]+(_[0-9]+|[+][0-9]+)?$ ]]; then NOTICE='Grouped or invalid job ID; cancel individual tasks using Slurm CLI.'; continue; fi
        if confirm "Cancel Slurm job $key?"; then if out=$(scancel -- "$key" 2>&1); then refresh_ui; NOTICE="Cancellation requested for $key"; else NOTICE=$out; fi; fi;;
      u) [[ -n $key && $SCREEN != templates ]] || continue; id=$key; if [[ $SCREEN == history ]]; then d=$(find_record "$key") && id=$(readval "$d/job_id"); fi; if command -v jobstats >/dev/null 2>&1 && [[ $id =~ ^[0-9]+$ ]]; then view_command jobstats "$id"; else NOTICE='jobstats unavailable or job ID not supported.'; fi;;
    esac
    # Automatic refresh runs only during idle waits on the active screen.
  done
  ui_leave
}
usage() { cat <<'HELP'
slurm-tui [command] — lightweight Slurm experiment manager

  (no args)               project TUI in a configured project; otherwise legacy TUI
  bash                    force the original Bash TUI
  workspace               browse registered projects (Python 3.11+ curses)
  project ...             TOML projects (Python 3.11+ standard library)
  doctor                  inspect local prerequisites and Slurm availability
  submit [options]        preview by default; --yes submits, --test validates
  jobs                    live queue (all your jobs)
  sync                    reconcile tracked records with Slurm
  history                 TSV history (cached; run sync first for freshness)
  show RECORD_OR_JOB_ID   saved job specification and events
  log RECORD_OR_JOB_ID [out|err]   print path to saved job output
  edit RECORD_OR_JOB_ID    open historical job in editor (interactive)
  rerun RECORD_OR_JOB_ID [options] preview modified job; --yes submits
  clone                   alias for rerun
  templates               list saved templates
  template-save NAME [options]   save a new template
  environments            discover existing local/active/Conda environments
  modules                 list visible Miniforge modules
  environment-profiles    list saved environment profiles
  environment-save NAME [options]  save a reusable environment profile
  resources               list visible partitions and resources
  recover RECORD JOB_ID   manually attach a known accepted job to uncertain record
  --help / --version

Options for submit, clone, template-save (value follows each flag):
  --profile cpu|gpu|quick|preemptable  --template NAME
  --name NAME --directory ABS_PATH --command 'shell command'
  --partition NAME --nodes N --tasks N --cpus N --memory 4G
  --time 01:00:00 --gpus N|TYPE:N --account NAME --qos NAME
  --constraint EXPR --dependency EXPR --requeue yes|no
  --setup 'module load ...' --setup-file PATH --command-file PATH
  --environment NAME|auto  (profile or opt-in auto detection)
  --env-type inherit|custom|module|conda|venv|interpreter|apptainer|auto
  --env-module MODULE --env-target NAME_OR_ABS_PATH
  --env-diagnostics off|basic|packages
  --output ABS_PATH --yes --test

Flags are processed left-to-right; apply profiles/templates first.
No jobs are submitted without --yes (or explicit TUI confirmation).
HELP
}
parse_opts() {
  local key v
  MODE=preview
  while (($#)); do
    case $1 in
      --yes) [[ $MODE != test ]] || { fail "Use either --yes or --test, not both."; return 1; }; MODE=submit; shift;; --test) [[ $MODE != submit ]] || { fail "Use either --yes or --test, not both."; return 1; }; MODE=test; shift;;
      --*) key=${1#--}; [[ $# -ge 2 ]] || { fail "Missing value for $1"; return 1; }; v=$2; shift 2
        case $key in
          profile) profile "$v" || return;; template) load_template "$v" || return;;
          environment) if [[ $v == auto ]]; then JOB[env_type]=auto; JOB[env_target]=''; JOB[env_module]=''; else load_env_profile "$v" || return; fi;;
          env-type|env-module|env-target|env-diagnostics) JOB[${key//-/_}]=$v;;
          setup-file|command-file) [[ -r $v && -f $v ]] || { fail "Cannot read $v"; return 1; }; JOB[${key%-file}]=$(cat -- "$v") || return;;
          name|directory|command|partition|nodes|tasks|cpus|memory|time|gpus|account|qos|constraint|dependency|requeue|setup|output) JOB[$key]=$v;;
          *) fail "Unknown option: --$key"; return 1;;
        esac;;
      *) fail "Unexpected argument: $1"; return 1;;
    esac
  done
}
execute_mode() { case $MODE in preview) preview;; submit) submit_job;; test) test_job;; esac; }
main() {
  local cmd=${1:-tui} key d
  if (( BASH_VERSINFO[0]<4 || (BASH_VERSINFO[0]==4 && BASH_VERSINFO[1]<2) )); then fail 'Bash 4.2 or newer required'; return 1; fi
  [[ $cmd == --help || $cmd == help ]] && { usage; return 0; }
  [[ $cmd == --version ]] && { printf '%s\n' "$VERSION"; return 0; }
  init || return
  (($#)) && shift
  case $cmd in
    tui|bash) run_tui;; doctor) doctor;;
    project-job) project_job "$@";;
    submit) new_job "$@" && parse_opts "$@" && execute_mode;;
    edit) [[ $# == 1 ]] || { fail 'One record required'; return 1; }; d=$(find_record "$1") && load_rerun "$d" && run_tui "$1";;
    clone|rerun) [[ $# -ge 1 ]] || { fail 'Record required'; return 1; }; d=$(find_record "$1") || return; shift; load_rerun "$d" && parse_opts "$@" && { PARENT_RECORD=${d##*/}; PARENT_JOB_ID=$(readval "$d/job_id"); execute_mode; };;
    jobs) with_lock queue_refresh && cut -d'|' -f1-7 "$CACHE/queue";; sync) sync_jobs;; history) history;;
    show) [[ $# == 1 ]] && show_record "$1" || return 1;;
    log) [[ $# -ge 1 ]] && log_path "$1" "${2:-out}" || return 1;;
    templates) list_templates;;
    template-save) [[ $# -ge 1 ]] || { fail 'Name required'; return 1; }; key=$1; shift; new_job "$@" && parse_opts "$@" && [[ $MODE == preview ]] && save_template "$key";;
    environments) job_defaults; if (($#)); then parse_opts "$@" || return; fi; discover_envs;;
    modules) list_modules;;
    environment-profiles) list_env_profiles;;
    environment-save) [[ $# -ge 1 ]] || { fail 'Name required'; return 1; }; key=$1; shift; new_job "$@" && parse_opts "$@" && [[ $MODE == preview ]] && save_env_profile "$key";;
    resources) resources;;
    recover) [[ $# == 2 ]] || { fail 'Record and known Slurm job ID required'; return 1; }; d=$(find_record "$1") && with_lock recover_inner "$d" "$2";;
    *) fail "Unknown command: $cmd"; usage >&2; return 1;;
  esac
}
