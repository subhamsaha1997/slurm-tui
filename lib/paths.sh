# shellcheck shell=bash
# All discovery is explicit, bounded to one directory, and never executes files.
PATH_LIMIT=500
path_base() { [[ -d ${JOB[directory]} ]] && printf '%s\n' "${JOB[directory]}" || printf '%s\n' "$PWD"; }
path_expand() {
  local p=$1 base=$2 var val rest
  case $p in
    '~'|'~/'*) p=$HOME${p:1};;
    '$'*)
      for var in HOME PWD SCRATCH WORK TMPDIR; do
        if [[ $p == "\$$var" || $p == "\$$var/"* ]]; then rest=${p#"\$$var"}
        elif [[ $p == "\${$var}" || $p == "\${$var}/"* ]]; then rest=${p#"\${$var}"}
        else continue; fi
        if [[ $var == PWD ]]; then val=$base; else val=${!var:-}; fi
        [[ $val == /* ]] || return 1
        p=$val$rest; break
      done
      [[ $p != '$'* ]] || return 1;;
    '~'*) return 1;;
  esac
  [[ $p == /* ]] || p=${base%/}/$p
  [[ $p != *[[:cntrl:]]* ]] || return 1
  printf '%s\n' "$p"
}
path_kind() {
  case $1 in
    directory|output|command|setup) printf '%s\n' "$1";;
    env_target) case ${JOB[env_type]} in venv|conda|interpreter|apptainer) printf '%s\n' "${JOB[env_type]}";; *) return 1;; esac;;
    *) return 1;;
  esac
}
path_selectable() {
  local kind=$1 p=$2
  [[ $p != *[[:cntrl:]]* ]] || return 1
  case $kind in
    directory|output) valid_path "$p" && [[ -d $p && -x $p ]];;
    venv) valid_path "$p" && [[ -d $p && -r $p/bin/activate && -x $p/bin/python ]];;
    conda) valid_path "$p" && [[ -d $p/conda-meta ]];;
    interpreter) valid_path "$p" && [[ -f $p && -x $p ]];;
    apptainer) valid_path "$p" && [[ -f $p && -r $p && $p == *.sif ]];;
    setup) [[ -f $p && -r $p && ( $p == *.sh || $p == */bin/activate ) ]];;
    command) [[ -f $p && -r $p ]] && { [[ -x $p ]] || [[ $p == *.py || $p == *.sh || $p == *.jl || $p == *.R || $p == *.r || $p == *.m || ${p##*/} == Makefile || ${p##*/} == makefile || ${p##*/} == GNUmakefile ]]; };;
    *) return 1;;
  esac
}
# Return a safely quoted command; never use eval. Relative paths start with ./.
path_workload() {
  local p=$1 base=$2 arg quoted matlab hint
  if [[ $p == "${base%/}/"* ]]; then arg=./${p#"${base%/}/"}; else arg=$p; fi
  printf -v quoted '%q' "$arg"
  case $p in
    *.py) printf -v hint 'python %s' "$quoted";;
    *.sh) printf -v hint 'bash %s' "$quoted";;
    *.jl) printf -v hint 'julia %s' "$quoted";;
    *.R|*.r) printf -v hint 'Rscript %s' "$quoted";;
    *.m) matlab=${p//\'/\'\'}; printf -v hint 'matlab -batch %q' "run('$matlab')";;
    */Makefile|*/makefile|*/GNUmakefile) printf -v hint 'make -C %q -f %q' "${p%/*}" "${p##*/}";;
    *) hint=$quoted;;
  esac
  if [[ ${3:-} == quiet ]]; then WORKLOAD_HINT=$hint; else printf '%s\n' "$hint"; fi
}
# Path fields accept literal spaces. Unknown variables are not expanded.
path_edit_value() {
  local k=$1 value=$2 kind base p
  kind=$(path_kind "$k") || { JOB[$k]=$value; return; }
  case $kind in command|setup) JOB[$k]=$value; return;; esac
  if [[ $kind == conda && $value =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]*$ ]]; then JOB[$k]=$value; return; fi
  base=$(path_base); p=$(path_expand "$value" "$base") || { NOTICE='Unsupported path prefix; previous value kept.'; return; }
  if ! valid_path "$p"; then NOTICE='Invalid path; previous value kept.'; return; fi
  JOB[$k]=$p
  if [[ $kind == output && ! -e $p ]]; then NOTICE='New output directory will be created on submission.'
  elif ! path_selectable "$kind" "$p"; then NOTICE='Path is not currently a matching accessible file/directory; review before submission.'; fi
}
# Readline callback: complete a raw path field or a simple shell word. Complex
# quoted shell words are left alone; use the browser or the external editor.
path_complete() {
  local before after token stem='' base abs dir prefix p name match common='' suffix='' i raw=0
  local -a matches=()
  before=${READLINE_LINE:0:READLINE_POINT}; after=${READLINE_LINE:READLINE_POINT}
  case $COMPLETE_KIND in
    command|setup)
      [[ -z $after || $after == [[:space:]]* ]] || return 0
      token=${before##*[[:space:]]}; stem=${before:0:${#before}-${#token}}
      [[ $token != *[\"\'\\\;\|\&\(\)\<\>]* && $stem != *[\"\'\\]* ]] || return 0;;
    *) raw=1; token=$before; [[ -z $after ]] || return 0;;
  esac
  base=${COMPLETE_BASE:-}; [[ -n $base ]] || base=$(path_base); abs=$(path_expand "$token" "$base") || return 0
  if [[ $token == '~' || $token == '$HOME' || $token == '${HOME}' || $token == '$PWD' || $token == '${PWD}' ]]; then
    READLINE_LINE=$stem$token/$after; READLINE_POINT=$((${#stem}+${#token}+1)); return 0
  fi
  dir=${abs%/*}; [[ -n $dir ]] || dir=/; prefix=${abs##*/}
  [[ -d $dir && -r $dir && -x $dir ]] || return 0
  for p in "$dir"/"$prefix"*; do
    [[ -e $p && $p != *[[:cntrl:]]* ]] || continue
    [[ -d $p || $COMPLETE_KIND == command || $COMPLETE_KIND == setup ]] || path_selectable "$COMPLETE_KIND" "$p" || continue
    if [[ $COMPLETE_KIND == directory || $COMPLETE_KIND == output || $COMPLETE_KIND == venv || $COMPLETE_KIND == conda ]]; then [[ -d $p ]] || continue; fi
    name=${p##*/}; [[ -d $p ]] && name+=/
    matches+=("$name"); ((${#matches[@]}<PATH_LIMIT)) || break
  done
  ((${#matches[@]})) || { printf '\n(no matching paths)\n' >&2; return 0; }
  common=${matches[0]}
  for match in "${matches[@]}"; do while [[ $match != "$common"* && -n $common ]]; do common=${common%?}; done; done
  if ((${#matches[@]}==PATH_LIMIT)); then common=$prefix; fi
  if [[ $token == */* ]]; then suffix=${token%/*}/; fi
  match=$suffix$common
  if (( ! raw )); then
    # Keep existing arguments; replace only the simple word before the cursor.
    # Use the absolute path if an expanded variable/tilde needs shell quoting.
    if [[ $match == '~'* || $match == '$'* ]]; then match=$(path_expand "$match" "$base") || return 0; fi
    [[ $match != -* ]] || match=./$match
    if ((${#matches[@]}>1)) && [[ $match =~ [^a-zA-Z0-9_./+-] ]]; then match=$token
    elif [[ $match =~ [^a-zA-Z0-9_./+-] ]]; then printf -v match '%q' "$match"; fi
  fi
  READLINE_LINE=$stem$match$after; READLINE_POINT=$((${#stem}+${#match}))
  if ((${#matches[@]}>1)); then
    printf '\n' >&2
    for ((i=0;i<${#matches[@]} && i<30;i++)); do printf '%s\n' "${matches[i]}" >&2; done
    ((${#matches[@]}<=30)) || printf '(more matches; type a narrower prefix)\n' >&2
  fi
}
path_prompt() {
  local COMPLETE_KIND=$1
  shift
  # Readline's default filename completion is restored after this field.
  bind -x '"\C-i":path_complete' 2>/dev/null || :
  local rc=0
  prompt "$@" || rc=$?
  bind '"\C-i": complete' 2>/dev/null || :
  return "$rc"
}
# Browse only one directory; preserve selection/draft until explicit acceptance.
path_browser() {
  local k=$1 suggested=${2:-0} kind base dir old p filter='' hidden=0 recent=0 dirty=1 reload=1 idx=0 off=0 i n picked='' label notice='' limit=0 q
  local -a entries=() candidates=() records=() labels=()
  local COMPLETE_BASE='' title WORKLOAD_HINT='' scanned
  kind=$(path_kind "$k") || { NOTICE='No filesystem browser for this field; select a path field or use D for environments.'; return; }
  base=$(path_base); dir=$base; old=${JOB[$k]}
  if [[ $kind != command && $kind != setup && -n $old && $old == /* ]]; then
    if [[ -d $old ]]; then dir=$old; elif [[ -d ${old%/*} ]]; then dir=${old%/*}; fi
  fi
  if [[ -d $dir && -x $dir ]]; then dir=$(cd -L -- "$dir" && printf '%s\n' "$PWD") || dir=$base; fi
  dir=${dir%/}; dir=${dir:-/}
  if ((suggested)); then title="Suggested workloads"; else title="Select path: $k"; fi
  while :; do
    if (( UI_RESIZED )); then dirty=1; fi
    if (( reload )); then
      entries=(); candidates=(); limit=0
      if ((recent)); then
        records=("$STATE/jobs/"run-*)
        scanned=0
        for ((i=${#records[@]}-1;i>=0;i--)); do
          ((scanned++)); if ((scanned>PATH_LIMIT)); then limit=1; break; fi
          [[ -r ${records[i]}/spec/directory ]] || continue
          IFS= read -r p < "${records[i]}/spec/directory" || continue
          [[ $p == /* && -d $p && -x $p && $p != *[[:cntrl:]]* ]] || continue
          [[ $p == *"$filter"* ]] || continue
          for q in "${entries[@]}"; do [[ $q != "$p" ]] || continue 2; done
          entries+=("$p"); ((${#entries[@]}<20)) || break
        done
      elif [[ ! -d $dir || ! -r $dir || ! -x $dir ]]; then notice='Directory unavailable; go to parent/home or choose a path.'
      else
        candidates=("$dir"/*); if ((hidden)); then candidates+=("$dir"/.[!.]* "$dir"/..?*); fi
        # Directories first, then relevant files; no recursive walk.
        for n in 0 1; do
          for p in "${candidates[@]}"; do
            [[ -e $p && $p != *[[:cntrl:]]* && ${p##*/} == *"$filter"* ]] || continue
            if ((n==0)); then [[ -d $p ]] || continue; else [[ ! -d $p ]] && path_selectable "$kind" "$p" || continue; fi
            entries+=("$p"); if ((${#entries[@]}>=PATH_LIMIT)); then limit=1; break 2; fi
          done
        done
      fi
      labels=()
      for p in "${entries[@]}"; do
        if ((recent)); then label=$p; else label=${p##*/}; fi
        if [[ -d $p ]]; then label="[D] $label/"; elif ((suggested)); then path_workload "$p" "$base" quiet; label=$WORKLOAD_HINT; else label="[F] $label"; fi
        labels+=("$label")
      done
      idx=0; off=0; reload=0; dirty=1
    fi
    if (( dirty )); then
      ui_size; PAGE=$((ROWS-10)); ((PAGE<1)) && PAGE=1; frame_begin
      if ((SMALL)); then line 'Terminal too small (40x10 minimum).'; line 'Resize or q to go back.'
      else
        line "slurm-tui  $VERSION  |  $title" '1;36'
        line 'Filesystem browser (draft only; no jobs submitted)'
        line '--------------------------------------------------------------------------------------------------------------------------------'
        if ((recent)); then line 'Recent job directories (Enter opens)'; else line "$dir"; fi
        ((idx<0)) && idx=0; ((idx>=${#entries[@]})) && idx=$((${#entries[@]}-1)); ((idx<0)) && idx=0
        ((idx<off)) && off=$idx; ((idx>=off+PAGE)) && off=$((idx-PAGE+1))
        ((${#entries[@]})) || line '(No matching entries)'
        for ((i=off;i<off+PAGE && i<${#entries[@]};i++)); do
          label=${labels[i]}
          if ((i==idx)); then line "$label" 7; else line "$label"; fi
        done
        line 'j/k Move  l Open  h Parent  Enter Select  s This dir  / Filter'
        line '. Hidden  ~ Home  H Recent  g/G Ends  r Refresh  P Go to path  q Back'
        label="${#entries[@]} entries${filter:+ | filter: $filter}"; if ((limit)); then if ((recent)); then label+=" | scanned latest $PATH_LIMIT records"; else label+=" | first $PATH_LIMIT; narrow filter"; fi; fi; line "$label"
        [[ -z $notice ]] || line "$notice" 33
      fi
      frame_commit; dirty=0
    fi
    if ! getkey; then ((EOF_INPUT)) && break; continue; fi
    dirty=1; p=${entries[idx]:-}; notice=''
    if ((SMALL)) && [[ $KEY != q && $KEY != escape ]]; then continue; fi
    case $KEY in
      q|escape) break;; j) ((idx++));; k) ((idx--));; g) idx=0;; G) idx=$((${#entries[@]}-1));; pageup) idx=$((idx-PAGE));; pagedown) idx=$((idx+PAGE));;
      h) if ((recent)); then recent=0; else dir=${dir%/*}; dir=${dir:-/}; fi; filter=''; reload=1;;
      '~') dir=$HOME; recent=0; filter=''; reload=1;; H) recent=1; filter=''; reload=1;;
      '.') hidden=$((1-hidden)); reload=1;; r) reload=1;;
      /) if prompt 'Filter (blank clears): '; then filter=$ANSWER; reload=1; fi;;
      P) COMPLETE_BASE=$dir; if path_prompt directory 'Go to directory: '; then
           if q=$(path_expand "$ANSWER" "$dir") && [[ -n $ANSWER && -d $q && -r $q && -x $q ]]; then dir=$(cd -L -- "$q" && printf '%s\n' "$PWD") || dir=$q; dir=${dir%/}; dir=${dir:-/}; recent=0; filter=''; reload=1; else notice='Directory unavailable.'; fi
         fi;;
      l|enter)
        [[ -n $p ]] || continue
        if [[ $KEY == enter && $recent == 0 ]] && path_selectable "$kind" "$p"; then picked=$p; break
        elif [[ -d $p && -r $p && -x $p ]]; then dir=$p; recent=0; filter=''; reload=1
        else notice='Not a selectable or accessible path.'; fi;;
      s) if (( ! recent )) && path_selectable "$kind" "$dir"; then picked=$dir; break; else notice='Current directory does not match this field.'; fi;;
    esac
  done
  FRAME_INVALID=1
  [[ -n $picked ]] || { NOTICE='Path selection cancelled.'; return; }
  case $kind in
    command) q=$(path_workload "$picked" "$base"); if [[ -n $old ]] && ! confirm "Replace workload with $(clean "$q")?"; then NOTICE='Workload unchanged.'; return; fi; JOB[$k]=$q;;
    setup) printf -v q 'source %q' "$picked"; if [[ -n $old ]]; then JOB[$k]=$old$'\n'$q; else JOB[$k]=$q; fi;;
    *) JOB[$k]=$picked;;
  esac
  NOTICE="Selected: $picked"
}
