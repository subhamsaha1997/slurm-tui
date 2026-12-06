#!/usr/bin/env bash
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
APP=$ROOT/bin/slurm-tui
T=$(mktemp -d); trap 'rm -rf -- "$T"' EXIT
export HOME=$T/home SLURM_TUI_STATE_DIR=$T/state SLURM_TUI_CONFIG_DIR=$T/config
unset VIRTUAL_ENV CONDA_PREFIX SLURM_TUI_PYTHON || :
mkdir -p "$HOME" "$T/bin" "$T/project space/.venv/bin" "$T/project space/sim" "$T/conda space/conda-meta" "$T/other"
export PATH="$T/bin:$PATH" MOCK=$T
V="$T/project space/.venv"; export V
C="$T/conda space"; export C
: > "$V/pyvenv.cfg"
cat > "$V/bin/activate" <<'MOCK'
export VIRTUAL_ENV=$V
export PATH="$V/bin:$PATH"
MOCK
cat > "$V/bin/python" <<'MOCK'
#!/usr/bin/env bash
case ${1:-} in --version) echo 'Python 3.12.mock';; -m) echo 'mockpkg==1.2';; *) echo "venv workload: $*";; esac
MOCK
cat > "$T/bin/sbatch" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "$@" > "$MOCK/args"
echo 987
MOCK
cat > "$T/bin/conda" <<'MOCK'
#!/usr/bin/env bash
printf '# conda environments:\nresearch   %s\n' "$C"
MOCK
cat > "$T/bin/activate" <<'MOCK'
export CONDA_PREFIX="$C"
export CONDA_TEST_TARGET=$1
MOCK
cat > "$T/bin/apptainer" <<'MOCK'
#!/usr/bin/env bash
[[ $1 == exec ]]; shift; image=$1; shift; printf 'image=%s\n' "$image"; "$@"
MOCK
chmod +x "$T/bin/"* "$V/bin/python"
module() { case $1 in load) export MODULE_TEST=$2;; list) printf 'mock modules\n';; avail) printf 'miniforge/mock\n';; esac; }
export -f module
cd "$T/project space/sim"
check() { printf 'PASS: %s\n' "$*"; }
assert() { grep -Fq -- "$2" "$1" || { cat "$1" >&2; echo "FAIL: missing $2" >&2; exit 1; }; }
"$APP" environments > "$T/discovery"; assert "$T/discovery" "$V"; assert "$T/discovery" "$C"; check 'Discovery of project venv and Conda prefix containing spaces'
"$APP" submit --environment auto --command 'python run.py' > "$T/preview"; assert "$T/preview" '# Managed environment: venv'; [[ ! -f $T/args ]]; check 'Auto picks unique local venv without submission'
mkdir -p "$T/project space/venv/bin"; cp "$V/bin/"* "$T/project space/venv/bin/"; touch "$T/project space/venv/pyvenv.cfg"
if "$APP" submit --environment auto --command 'python run.py' >/dev/null 2>&1; then exit 1; fi
rm -rf "$T/project space/venv"; check 'Ambiguous auto rejected'
"$APP" environment-save scipy --env-type venv --env-target "$V" --env-diagnostics packages
"$APP" environment-profiles > "$T/profiles"; assert "$T/profiles" scipy
"$APP" submit --environment scipy --command 'python run.py' --yes > "$T/submission"
D=$(find "$SLURM_TUI_STATE_DIR/jobs" -name job_id -print); D=${D%/job_id}
SLURM_RESTART_COUNT=2 bash "$D/job.sh" > "$T/workload"; assert "$T/workload" 'venv workload: run.py'; assert "$D/environment-runtime-2.txt" 'Python 3.12.mock'; assert "$D/environment-runtime-2.txt" 'mockpkg==1.2'; check 'Saved environment, actual activation, package metadata and requeue filename'
"$APP" show 987 > "$T/details"; assert "$T/details" 'Runtime environment'; check 'Runtime metadata visible in history'
"$APP" clone 987 --command 'echo cloned' > "$T/clone"; assert "$T/clone" '# Managed environment: venv'; check 'Clone preserves resolved environment'
printf 'env_type=venv\nenv_target=%s\ncpus=7\ncommand=python run.py\n' "$V" > "$T/project space/.slurm-tui.conf"
cd "$T/other"; "$APP" submit --directory "$T/project space/sim" --cpus 9 > "$T/project-preview"; assert "$T/project-preview" '# Managed environment: venv'; assert "$T/project-preview" '--cpus-per-task=9'; check 'Project defaults from selected workdir; CLI override wins'
# Verify project data is never executed on login node.
printf 'command=touch %s\n' "$T/should-not-exist" > "$T/other/.slurm-tui.conf"; "$APP" submit > "$T/safe"; [[ ! -e $T/should-not-exist ]]; rm "$T/other/.slurm-tui.conf"; check 'Project config parsed as data, not sourced'
"$APP" submit --env-type conda --env-module miniforge/mock --env-target "$C" --command 'printf "%s\n" "$CONDA_TEST_TARGET $MODULE_TEST"' --env-diagnostics off > "$T/conda-preview"
sed -n '/^#!\/usr\/bin\/env bash/,$p' "$T/conda-preview" > "$T/conda-job"; bash "$T/conda-job" > "$T/conda-out"; assert "$T/conda-out" "$C miniforge/mock"; check 'Conda module and prefix activation with shell quoting'
"$APP" submit --env-type interpreter --env-target "$V/bin/python" --command '"$SLURM_TUI_PYTHON" run.py' --env-diagnostics off > "$T/python-preview"
sed -n '/^#!\/usr\/bin\/env bash/,$p' "$T/python-preview" | bash > "$T/python-out"; assert "$T/python-out" 'venv workload: run.py'; check 'Explicit interpreter execution'
touch "$T/image space.sif"; "$APP" submit --env-type apptainer --env-target "$T/image space.sif" --env-diagnostics off --command 'printf "%s\n" "hello container"' > "$T/container-preview"
sed -n '/^#!\/usr\/bin\/env bash/,$p' "$T/container-preview" | bash > "$T/container-out"; assert "$T/container-out" 'hello container'; assert "$T/container-out" 'image space.sif'; check 'Container workload and image quoting'
if "$APP" submit --env-type venv --env-target "$T/missing" --command 'echo x' --yes >/dev/null 2>&1; then exit 1; fi; check 'Missing venv rejected before submission'
# Simulate an old job specification without environment fields.
rm "$D/spec/"env_*
"$APP" clone 987 --command 'echo legacy' > "$T/legacy"; assert "$T/legacy" '# Managed environment: inherit'; check 'Legacy job records remain readable'
printf '\nAll environment tests passed. No real jobs were submitted.\n'
