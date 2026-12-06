#!/usr/bin/env bash
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
source "$ROOT/lib/core.sh"; source "$ROOT/lib/paths.sh"
T=$(mktemp -d); trap 'rm -rf -- "$T"' EXIT
export HOME="$T/home"; mkdir -p "$HOME" "$T/project space/sub dir" "$T/project space/.venv/bin" "$T/project space/conda/conda-meta"
base="$T/project space"; JOB[directory]=$base; JOB[env_type]=venv
: > "$base/.venv/bin/activate"; touch "$base/.venv/bin/python"; chmod +x "$base/.venv/bin/python"
touch "$base/first.py" "$base/second.py" "$base/with space.py" "$base/setup.sh" "$base/image.sif" "$base/Makefile" "$base/run.jl" "$base/a.R" "$base/test.m" "$base/binfile"; chmod +x "$base/binfile"
check(){ printf 'PASS: %s\n' "$*"; }
[[ $(path_expand '~/test' "$base") == "$HOME/test" && $(path_expand '$HOME/test' "$base") == "$HOME/test" && $(path_expand '${HOME}/test' "$base") == "$HOME/test" && $(path_expand '$PWD/sub dir' "$base") == "$base/sub dir" ]]; check 'Literal tilde and allowlisted variable expansion'
[[ $(path_expand 'sub dir' "$base") == "$base/sub dir" && $(path_expand '../x' "$base") == "$base/../x" ]]; check 'Relative paths resolve against selected job directory'
! path_expand '$(touch should-not-exist)' "$base"; ! path_expand '$UNSUPPORTED/a' "$base"; ! path_expand '~other/a' "$base"; ! path_expand $'bad\nname' "$base"; check 'Unsupported expansion/control characters rejected without execution'
path_selectable directory "$base/sub dir"; ! path_selectable directory "$base/first.py"; path_selectable venv "$base/.venv"; ! path_selectable venv "$base/sub dir"; path_selectable conda "$base/conda"; path_selectable interpreter "$base/binfile"; ! path_selectable interpreter "$base/first.py"; path_selectable apptainer "$base/image.sif"; ! path_selectable apptainer "$base/first.py"; path_selectable setup "$base/setup.sh"; check 'Field-specific file and directory types'
[[ $(path_workload "$base/with space.py" "$base") == 'python ./with\ space.py' && $(path_workload "$base/run.jl" "$base") == 'julia ./run.jl' && $(path_workload "$base/a.R" "$base") == 'Rscript ./a.R' && $(path_workload "$base/binfile" "$base") == './binfile' ]]; [[ $(path_workload "$base/Makefile" "$base") == *' -f Makefile' ]]; [[ $(path_workload "$base/test.m" "$base") == 'matlab -batch '* ]]; check 'Workload hints use safely quoted paths and appropriate launchers'
JOB[directory]=$base; path_edit_value output 'new output'; [[ ${JOB[output]} == "$base/new output" && ! -e ${JOB[output]} ]]; check 'New output directories are not created during editing'
JOB[env_type]=conda; path_edit_value env_target research; [[ ${JOB[env_target]} == research ]]; path_edit_value env_target './conda'; [[ ${JOB[env_target]} == "$base/./conda" ]]; check 'Conda names and relative prefixes stay distinct'
JOB[directory]=$base; path_edit_value directory '$(touch should-not-exist)'; [[ ${JOB[directory]} == "$base" ]]; check 'Invalid prefix preserves old field'
COMPLETE_KIND=directory; READLINE_LINE='sub'; READLINE_POINT=3; path_complete; [[ $READLINE_LINE == 'sub dir/' ]]; check 'Raw path completion preserves spaces and directory suffix'
COMPLETE_KIND=command; READLINE_LINE='python fir --seed 2'; READLINE_POINT=10; path_complete; [[ $READLINE_LINE == 'python first.py --seed 2' ]]; check 'Completion preserves arguments following cursor'
READLINE_LINE='python with'; READLINE_POINT=11; path_complete; [[ $READLINE_LINE == 'python with\ space.py' ]]; check 'Shell word completion quotes spaces'
COMPLETE_KIND=interpreter; READLINE_LINE='bin'; READLINE_POINT=3; path_complete; [[ $READLINE_LINE == binfile ]]; check 'Interpreter completion filters nonexecutables'
COMPLETE_KIND=apptainer; READLINE_LINE='im'; READLINE_POINT=2; path_complete; [[ $READLINE_LINE == image.sif ]]; check 'Container completion filters image paths'
COMPLETE_KIND=directory; READLINE_LINE='no-such-path'; READLINE_POINT=12; path_complete 2>"$T/no-match"; [[ $READLINE_LINE == no-such-path ]] && grep -q 'no matching paths' "$T/no-match"; check 'No-match completion preserves the input and reports the problem'
mkdir "$base/restricted"; chmod 000 "$base/restricted"
if ((EUID!=0)); then ! path_selectable directory "$base/restricted"; COMPLETE_KIND=directory; READLINE_LINE='restricted/'; READLINE_POINT=11; path_complete; [[ $READLINE_LINE == restricted/ ]]; check 'Unreadable directory cannot be selected or traversed by completion'; fi
chmod 700 "$base/restricted"
