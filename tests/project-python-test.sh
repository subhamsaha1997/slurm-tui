#!/usr/bin/env bash
# Test frontend interpreter discovery without a real cluster module system.
set -eu
cd "$(dirname "$0")/.."
ROOT=$PWD
real_python=$(command -v python3)
original_path=$PATH
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
mkdir -p "$scratch/old" "$scratch/miniforge" "$scratch/no-curses"
ln -s "$real_python" "$scratch/miniforge/python3"
printf '#!/bin/bash\nexit 1\n' > "$scratch/old/python3"
cat > "$scratch/no-curses/python3" <<'SH'
#!/bin/bash
[[ $* != *'import curses'* ]] || exit 1
exec "$TEST_REAL_PYTHON" "$@"
SH
chmod +x "$scratch/old/python3" "$scratch/no-curses/python3"
export TEST_REAL_PYTHON=$real_python TEST_MODULE_DIR=$scratch/miniforge TEST_MODULE_LOG=$scratch/loads
export TEST_MODULE_FAIL=0
module() {
  [[ $1 == load && $2 == miniforge ]] || return 1
  printf '%s\n' "$*" >> "$TEST_MODULE_LOG"
  [[ $TEST_MODULE_FAIL == 0 ]] || return 1
  export PATH="$TEST_MODULE_DIR:$PATH" TEST_MODULE_SIDE_EFFECT=loaded
}
export -f module
source lib/environment.sh
source lib/project.sh
unset SLURM_TUI_PROJECT_PYTHON TEST_MODULE_SIDE_EFFECT

PATH=$original_path
project_capable curses
[[ ! -e $TEST_MODULE_LOG ]]
echo 'PASS: usable current Python skips module loading'

PATH="$scratch/old:$original_path"
project_capable curses
[[ $PROJECT_PYTHON == "$TEST_MODULE_DIR/python3" ]]
[[ $PATH == "$scratch/old:$original_path" && ! -v TEST_MODULE_SIDE_EFFECT ]]
[[ $(cat "$TEST_MODULE_LOG") == 'load miniforge' ]]
echo 'PASS: Miniforge fallback selects Python without leaking module environment'

PATH="$scratch/no-curses:$original_path"
: > "$TEST_MODULE_LOG"
project_capable
[[ ! -s $TEST_MODULE_LOG ]]
project_capable curses
[[ $PROJECT_PYTHON == "$TEST_MODULE_DIR/python3" && -s $TEST_MODULE_LOG ]]
echo 'PASS: CLI accepts Python without curses; workspace discovers alternative'

PATH="$scratch/old:$original_path"
: > "$TEST_MODULE_LOG"
SLURM_TUI_PROJECT_PYTHON=$real_python
project_capable curses
[[ $PROJECT_PYTHON == "$real_python" && ! -s $TEST_MODULE_LOG ]]
SLURM_TUI_PROJECT_PYTHON=$scratch/old/python3
if project_capable; then echo 'Invalid explicit interpreter accepted' >&2; exit 1; fi
[[ ! -s $TEST_MODULE_LOG ]]
unset SLURM_TUI_PROJECT_PYTHON
echo 'PASS: explicit interpreter takes precedence, including failure'

TEST_MODULE_FAIL=1
if project_capable; then echo 'Unavailable module accepted' >&2; exit 1; fi
[[ $PATH == "$scratch/old:$original_path" && ! -v TEST_MODULE_SIDE_EFFECT ]]
echo 'PASS: unavailable module fails without changing the caller environment'

TEST_MODULE_FAIL=0
output=$(bin/slurm-tui project doctor)
[[ $output == *'TOML parser: available'* && $output == *'curses: available'* ]]
: > "$TEST_MODULE_LOG"
[[ $(bin/slurm-tui --version) == 0.10.1 && ! -s $TEST_MODULE_LOG ]]
echo 'PASS: launcher discovers Miniforge for doctor; Bash command does not load it'
