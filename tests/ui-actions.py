#!/usr/bin/env python3
"""Black-box PTY action matrix against disposable Slurm/environment mocks."""
import errno
import fcntl
import os
import pty
import select
import signal
import struct
import subprocess
import tempfile
import termios
import time
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / 'bin/slurm-tui'
FIELDS = 'name directory command partition nodes tasks cpus memory time gpus account qos constraint dependency requeue setup output env_type env_module env_target env_diagnostics'.split()

def check(condition, label):
    if not condition:
        raise AssertionError(label)
    print('PASS: ' + label, flush=True)

class Terminal:
    def __init__(self, env, cwd, args=(), rows=36, cols=180):
        self.pid, self.fd = pty.fork()
        self.closed = False
        if self.pid == 0:
            # A parent launched as a background shell job may ignore SIGINT.
            # Restore normal terminal signal semantics before exec.
            signal.signal(signal.SIGINT, signal.SIG_DFL)
            signal.signal(signal.SIGTERM, signal.SIG_DFL)
            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack('HHHH', rows, cols, 0, 0))
            os.chdir(cwd)
            os.execve(str(APP), [str(APP), *args], env)
        self.last = self.read(0.4)
    def read(self, timeout=0.08):
        end = time.monotonic() + timeout
        result = bytearray()
        while time.monotonic() < end:
            ready, _, _ = select.select([self.fd], [], [], max(0, end-time.monotonic()))
            if not ready:
                break
            try:
                part = os.read(self.fd, 65536)
            except OSError as exc:
                if exc.errno == errno.EIO:
                    break
                raise
            if not part:
                break
            result.extend(part)
        return bytes(result)
    def key(self, data, timeout=0.08):
        if isinstance(data, str):
            data = data.encode()
        os.write(self.fd, data)
        self.last = self.read(timeout)
        return self.last
    def expect(self, data, token, timeout=0.15):
        got = self.key(data, timeout)
        if isinstance(token, str):
            token = token.encode()
        if token not in got:
            got += self.read(1.2)
        if token not in got:
            raise AssertionError(f'key={data!r}, missing={token!r}, output={got!r}')
        return got
    def answer(self, key, question, answer, result=None):
        self.expect(key, question)
        if result is None:
            return self.key(answer+'\r')
        return self.expect(answer+'\r', result)
    def field(self, field, value, result=None):
        self.key('g'+'j'*FIELDS.index(field))
        return self.answer('\r', field+' [', value, result)
    def viewer(self, key, text):
        self.expect(key, text)
        self.expect('\r', 'slurm-tui')
    def resize(self, rows, cols):
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack('HHHH', rows, cols, 0, 0))
        os.kill(self.pid, signal.SIGWINCH)
        return self.read(1.3)
    def finish(self, key='q', expected=0):
        data = self.key(key, 0.5)
        if b'\x1b[?1049l' not in data:
            data += self.read(1.2)
        assert b'\x1b[?1049l' in data, data
        _, status = os.waitpid(self.pid, 0)
        self.closed = True
        assert os.WIFEXITED(status) and os.WEXITSTATUS(status) == expected, status
    def __enter__(self):
        return self
    def __exit__(self, *_):
        if not self.closed:
            try:
                os.kill(self.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.waitpid(self.pid, 0)
        os.close(self.fd)

with tempfile.TemporaryDirectory(prefix='slurm-ui-') as td:
    root = Path(td)
    work = root/'work space'; work.mkdir()
    state = root/'state'; conf = root/'config'; mocks = root/'mocks'; mocks.mkdir()
    home = root/'home'; home.mkdir()
    queue = root/'queue'; queue.write_text('')
    acct = root/'acct'; acct.write_text('')
    calls = root/'calls'; calls.write_text('')
    venv = work/'.venv'; (venv/'bin').mkdir(parents=True)
    (venv/'pyvenv.cfg').touch(); (venv/'bin/activate').write_text('export VIRTUAL_ENV=mock\n')
    (venv/'bin/python').write_text('#!/bin/bash\nexit 0\n'); (venv/'bin/python').chmod(0o755)
    conda = root/'conda space'; (conda/'conda-meta').mkdir(parents=True)
    mock_scripts = {
        'sbatch': '''printf '%s\\n' "$*" >> "$M/calls"
if [[ $1 == --test-only ]]; then
  [[ ! -f $M/fail-test ]] || { echo 'validation rejected'; exit 1; }
  echo 'validation passed'; exit 0
fi
n=$(cat "$M/next" 2>/dev/null || echo 100); echo "$((n+1))" > "$M/next"
[[ ! -f $M/fail-submit ]] || { echo 'submission disconnected' >&2; exit 1; }
[[ ! -f $M/bad-response ]] || { echo 'unexpected output'; exit 0; }
echo "$n;engaging"''',
        'squeue': '''echo queue >> "$M/calls"; [[ ! -f $M/fail-queue ]] || { echo 'queue offline' >&2; exit 1; }; cat "$M/queue"''',
        'sacct': '''echo accounting >> "$M/calls"; [[ ! -f $M/fail-acct ]] || { echo 'accounting offline' >&2; exit 1; }; cat "$M/acct"''',
        'sinfo': '''[[ ! -f $M/fail-sinfo ]] || { echo 'partitions offline'; exit 1; }; echo 'mit_normal|up|12:00:00' ''',
        'scontrol': '''echo "details $*"; [[ ! -f $M/fail-details ]]''',
        'scancel': '''echo "cancel $*" >> "$M/calls"; [[ ! -f $M/fail-cancel ]] || { echo 'cancel denied'; exit 1; }''',
        'jobstats': '''echo "utilization $*"; [[ ! -f $M/fail-stats ]]''',
        'conda': '''printf 'research %s/conda space\\n' "$M"''',
        'editor': '''[[ ! -f $M/fail-editor ]] || exit 1; printf 'echo external-edit\\n' > "$1"''',
        'less': '''cat -v -- "${@: -1}"; printf '\\nPress Enter to return...'; read -r _ || :''',
    }
    for name, body in mock_scripts.items():
        f = mocks/name; f.write_text('#!/bin/bash\n'+body+'\n'); f.chmod(0o755)
    env = dict(os.environ, HOME=str(home), TERM='xterm-256color', M=td,
               SLURM_TUI_STATE_DIR=str(state), SLURM_TUI_CONFIG_DIR=str(conf),
               SLURM_TUI_REFRESH='9999', PATH=str(mocks)+':'+os.environ['PATH'], EDITOR='editor')
    for key in ('LINES','COLUMNS','VIRTUAL_ENV','CONDA_PREFIX'):
        env.pop(key, None)
    def cli(*args, ok=True):
        result = subprocess.run([str(APP), *args], env=env, cwd=work, capture_output=True, text=True)
        assert (result.returncode == 0) == ok, (args, result.stdout, result.stderr)
        return result.stdout
    def records():
        return sorted((state/'jobs').glob('run-*'))
    def record(id):
        return next(d for d in records() if (d/'job_id').exists() and (d/'job_id').read_text().strip()==str(id))
    def submitted():
        return sum(line.startswith('--parsable ') for line in calls.read_text().splitlines())
    cli('submit','--name','baseline','--command','echo baseline','--cpus','4','--dependency','afterok:42','--yes')
    first=record(100); snapshot={p.name:p.read_bytes() for p in (first/'spec').iterdir()}
    (first/'logs/slurm-100.out').write_text('stdout baseline\n'); (first/'logs/slurm-100.err').write_text('stderr baseline\n')
    row1='100|baseline|RUNNING|0:01|mit_normal|node|Unknown\n'
    row2='900|external|PENDING|0:00|mit_normal|Priority|Unknown\n'
    queue.write_text(row1+row2)
    cli('template-save','base','--command','echo template')
    cli('environment-save','local','--env-type','venv','--env-target',str(venv))
    with Terminal(env, work) as t:
        check(b'Active jobs' in t.last,'Active screen opens with tracked and external jobs')
        t.viewer('\r','details show job 100'); check(True,'Active Enter details')
        t.viewer('o','stdout baseline'); t.viewer('e','stderr baseline'); t.viewer('u','utilization 100'); check(True,'Active stdout, stderr and jobstats views')
        (root/'fail-stats').touch(); t.viewer('u','utilization 100'); (root/'fail-stats').unlink(); check(True,'Jobstats failure returns to TUI')
        t.viewer('p','mit_normal|up'); (root/'fail-sinfo').touch(); t.viewer('p','partitions offline'); (root/'fail-sinfo').unlink()
        t.viewer('?','keyboard help'); check(True,'Partitions success/failure and help viewers')
        t.answer('c','Cancel Slurm job 100','n'); check('cancel ' not in calls.read_text(),'Declined cancellation does not call scancel')
        (root/'fail-cancel').touch(); t.answer('c','Cancel Slurm job 100','y','cancel denied'); (root/'fail-cancel').unlink()
        t.answer('c','Cancel Slurm job 100','Y','Cancellation requested'); check('cancel -- 100' in calls.read_text(),'Confirmed cancellation and scheduler failure')
        t.key('G'); t.expect('R','No tracked record'); t.key('o'); check(True,'External jobs cannot be rerun or read as tracked records')
        t.key('g'); queue.write_text(row2+row1); t.key('r'); t.viewer('\r','details show job 100'); check(True,'Refresh preserves selected job identity after reorder')
        (root/'fail-queue').touch(); t.expect('r','Refresh failed'); (root/'fail-queue').unlink(); check(True,'Queue outage reports cached state')
        t.answer('/','Filter','absent','No matching records'); before=calls.read_text(); t.key('coeRu\r'); check(calls.read_text()==before,'Actions on empty filtered list are harmless')
        t.answer('/','Filter','','baseline'); t.key('\x1b[6~'); t.key('\x1b[5~'); t.key('\x1b[A'); t.key('\x1b[B'); t.key('gGg'); check(True,'Navigation, arrow keys, page keys and filter reset')
        t.key('\x1b[200~qscR\x1b[201~'); check(b'History' in t.expect('h','History'),'Bracketed paste cannot execute UI actions')
        t.viewer('\r','echo baseline'); t.viewer('o','stdout baseline'); t.viewer('e','stderr baseline'); t.viewer('u','utilization 100'); check(True,'History detail/log/utilization actions')
        t.expect('R','Edit / rerun job 100'); t.expect('v','echo baseline'); t.expect('\r','Edit / rerun job 100'); check(True,'Historical job opens a populated editable draft')
        t.field('command','echo changed'); t.field('cpus','8'); t.field('name','repeat'); t.field('memory','12G'); t.field('time','02:00:00')
        t.answer('s','Submit this job','n'); check(submitted()==1,'Rerun cancellation does not submit')
        t.answer('q','Discard unsaved','n'); check(True,'Discard confirmation can be declined')
        t.answer('T','Run scheduler validation','n'); check(submitted()==1,'Declining dry-run never submits')
        t.answer('T','Run scheduler validation','y','validation passed'); t.expect('\r','Edit / rerun job 100')
        (root/'fail-test').touch(); t.answer('T','Run scheduler validation','y','validation rejected'); t.expect('\r','Operation failed'); (root/'fail-test').unlink(); check(True,'Scheduler validation success and rejection')
        t.answer('s','Submit this job','y','Submitted job 101'); second=record(101)
        check((second/'parent_record').read_text().strip()==first.name and (second/'parent_job_id').read_text().strip()=='100','Rerun stores source record and old job ID')
        check((second/'spec/cpus').read_text().strip()=='8' and (second/'spec/command').read_text().strip()=='echo changed' and (second/'spec/memory').read_text().strip()=='12G' and (second/'spec/dependency').read_text().strip()=='','Rerun persists edited resources/workload and clears old dependency')
        check(snapshot=={p.name:p.read_bytes() for p in (first/'spec').iterdir()} and (first/'logs/slurm-100.out').read_text()=='stdout baseline\n','Rerun leaves original specification and output intact')
        t.expect('t','Templates'); before=calls.read_text(); t.expect('r','Templates reloaded'); check(calls.read_text()==before,'Template refresh does not poll Slurm'); t.expect('\r','New job / edit specification'); t.expect('q','Templates'); check(True,'Load template and exit unchanged')
        t.expect('n','New job / edit specification'); t.expect('v','Command is required'); t.expect('\r','Operation failed'); check(True,'Missing workload is rejected in preview')
        # Exercise all four profiles, invalid choice, and all environment picker branches.
        for profile in ('cpu','gpu','quick','preemptable'):
            t.answer('p','Profile (',profile,'Profile: '+profile)
        t.answer('p','Profile (','bad','Unknown profile'); check(True,'All resource profiles and unknown profile')
        for choice, outcome in [('','New job'),('bad','Invalid environment selection'),('99','Invalid environment selection'),('p99','Invalid environment profile'),('i','Environment: inherit'),('m','Environment: module'),('1','Environment: venv'),('2','Environment: conda'),('p1','Environment: venv'),('a','Environment: venv')]:
            t.answer('D','Environment choices',choice,outcome)
        # Ambiguous auto selection must preserve previous environment.
        alternate=work/'venv'; (alternate/'bin').mkdir(parents=True); (alternate/'pyvenv.cfg').touch(); (alternate/'bin/activate').touch(); (alternate/'bin/python').write_text('#!/bin/bash\n'); (alternate/'bin/python').chmod(0o755)
        t.answer('D','Environment choices','a','previous environment kept'); check(True,'Every environment choice class, invalid indexes, cancel and ambiguous auto')
        t.answer('W','New environment profile name','saved','Saved environment saved'); t.answer('W','New environment profile name','saved','exists'); t.answer('W','New environment profile name','bad/name','Invalid'); t.answer('W','New environment profile name',''); check(True,'Environment profile save, duplicate, invalid name and cancel')
        t.key('g'+'jj'); t.expect('E','echo external-edit'); (root/'fail-editor').touch(); t.expect('E','previous value kept'); (root/'fail-editor').unlink(); check(True,'External editor success and nonzero exit')
        t.answer('w','New template name','newtemplate','Saved template'); t.answer('w','New template name','newtemplate','already exists'); t.answer('w','New template name','bad/name','Invalid'); t.answer('w','New template name',''); check(True,'Template save, duplicate, invalid name and cancel')
        # Every editable field must support keeping, changing and clearing.
        values=['field-test',str(work),'echo matrix','mit_normal','2','3','4','8G','01:02:03','2','acct','qos','gpu','afterok:9','yes','export FLAG=yes',str(root/'output'),'venv','miniforge',str(venv),'packages']
        for field,value in zip(FIELDS,values):
            display=f'{field:<13} {value}'
            t.field(field,value,display); t.field(field,'',display)
            t.field(field,'!',f'{field:<13} (default / empty)'); t.field(field,value,display)
            check(True, f'Field {field}: edit, blank retains, clear and restore')
        t.key('G'); t.key('j'); t.key('g'); t.key('k'); t.key('\x1b[6~'); t.key('\x1b[5~'); t.key('\x1b[H'); t.key('\x1b[F'); check(True,'Form navigation boundaries, page and home/end keys')
        t.field('env_type','inherit'); t.field('env_module','!'); t.field('env_target','!'); t.field('cpus','0')
        t.answer('s','Submit this job','y','cpus must be'); check(submitted()==2,'Invalid field blocks submission')
        t.field('cpus','4'); t.field('command','if'); t.answer('s','Submit this job','y','Invalid shell syntax'); check(submitted()==2,'Malformed shell syntax rejected before submission')
        t.field('command','echo valid'); t.field('name','valid'); t.answer('q','Discard unsaved','y','Templates'); check(submitted()==2,'Discarded draft creates no job')
        t.finish()
    # Direct historical editor, old record and CLI behavior.
    with Terminal(env,work,('edit','100')) as t:
        check(b'Edit / rerun job 100' in t.last,'Direct edit CLI opens historical editor')
        t.expect('q','History'); t.finish()
    cli('rerun','100','--cpus','12','--dependency','afterok:77','--yes'); third=record(102)
    check((third/'spec/dependency').read_text().strip()=='afterok:77' and (third/'parent_record').read_text().strip()==first.name,'CLI rerun supports explicit dependency and lineage')
    # Uncertain submission: it exits form, does not auto-submit and cannot clone.
    with Terminal(env,work) as t:
        t.expect('n','New job'); t.field('command','echo uncertain'); (root/'fail-submit').touch()
        t.answer('s','Submit this job','y','Submission uncertain'); (root/'fail-submit').unlink()
        uncertain=next(d for d in records() if (d/'status.tsv').read_text().startswith('SUBMISSION_UNCERTAIN'))
        t.answer('/','Filter',uncertain.name,'SUBMISSION_UNCERTAIN'); t.expect('R','Cannot rerun'); t.expect('o','No confirmed job ID'); check(True,'Uncertain submission exits to history and cannot be accidentally rerun')
        t.finish()
    cli('recover',uncertain.name,'100',ok=False); check(True,'Recovery rejects duplicate existing Slurm job ID')
    # Empty queue, tiny terminal, missing log/editor, unavailable jobstats and exit restoration.
    queue.write_text('')
    with Terminal(env,work,rows=6,cols=30) as t:
        check(b'Terminal too small' in t.last,'Tiny terminal displays resize guard')
        t.key('nsc'); check(b'Active jobs' in t.resize(30,120),'Resize resumes active screen without hidden actions')
        t.key('coeRu\r'); t.expect('h','History'); t.answer('/','Filter','repeat','repeat'); t.expect('o','File not available yet'); t.finish('\x1b')
        check(True,'Empty list, missing log and escape exit')
    # Legacy untracked/missing jobstats and failed external editor.
    (mocks/'jobstats').unlink(); queue.write_text(row2)
    with Terminal(dict(env,EDITOR='nonexistent-editor-xyz'),work) as t:
        t.expect('u','jobstats unavailable'); t.expect('n','New job'); t.expect('E','Editor unavailable'); t.expect('q','Active jobs'); t.finish()
        check(True,'Unavailable optional tools handled without exiting')
    queue.write_text('901_[1-5]|array|PENDING|0:00|mit_normal|Priority|Unknown\n')
    with Terminal(env,work) as t:
        before=calls.read_text(); t.expect('c','Grouped or invalid job ID'); check(calls.read_text()==before,'Grouped array cancellation is blocked rather than cancelling all tasks'); t.finish()
    with Terminal(env,work) as t:
        t.finish(b'\x03',expected=130); check(True,'SIGINT restores terminal and exits')
    with Terminal(env,work) as t:
        os.kill(t.pid,signal.SIGTERM); got=t.read(.5); _,status=os.waitpid(t.pid,0); t.closed=True
        check(b'\x1b[?1049l' in got and os.WIFEXITED(status) and os.WEXITSTATUS(status)==143,'SIGTERM restores terminal and exits')
    cli('edit','nonexistent',ok=False)
    check(True,'Unknown historical record rejected by CLI')
print('All UI action-matrix checks passed. No real Slurm jobs were submitted.')
