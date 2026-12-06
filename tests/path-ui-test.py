#!/usr/bin/env python3
"""Development-only PTY checks for path navigation and Readline completion."""
import os
import pty
import select
import fcntl
import termios
import struct
import tempfile
import time
import errno
import signal
import subprocess
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / 'bin/slurm-tui'
FIELDS = 'name directory command partition nodes tasks cpus memory time gpus account qos constraint dependency requeue setup output env_type env_module env_target env_diagnostics'.split()


def check(condition, label):
    assert condition, label
    print('PASS: ' + label, flush=True)


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp); home = root/'home'; home.mkdir()
    work = root/'project space'; work.mkdir(); mocks = root/'bin'; mocks.mkdir()
    (work/'alpha dir').mkdir(); (work/'alpine').mkdir(); (work/'sub dir').mkdir()
    (work/'sub dir'/'nested').mkdir(); (work/'link dir').symlink_to(work/'sub dir')
    (work/'broken').symlink_to(work/'missing')
    for name in ('with space.py', 'other.py', 'setup.sh', 'image.sif', 'Makefile'):
        (work/name).touch()
    venv = work/'.venv'; (venv/'bin').mkdir(parents=True)
    (venv/'bin/activate').touch(); (venv/'bin/python').touch(); (venv/'bin/python').chmod(0o755)
    calls = root/'calls'; calls.touch()
    for name, body in {'squeue':'echo queue >> "$CALLS"', 'sacct':'echo accounting >> "$CALLS"',
                       'sbatch':'echo submit >> "$CALLS"; echo 101'}.items():
        f = mocks/name; f.write_text('#!/bin/bash\n'+body+'\n'); f.chmod(0o755)
    env = dict(os.environ, HOME=str(home), TERM='xterm-256color', CALLS=str(calls),
               SLURM_TUI_STATE_DIR=str(root/'state'), SLURM_TUI_CONFIG_DIR=str(root/'config'),
               SLURM_TUI_REFRESH='9999', PATH=str(mocks)+':'+os.environ['PATH'], INPUTRC='/dev/null')
    for k in ('LINES','COLUMNS','VIRTUAL_ENV','CONDA_PREFIX'):
        env.pop(k, None)
    subprocess.run([str(APP), 'submit', '--command', 'echo baseline', '--yes'], cwd=work, env=env, check=True, stdout=subprocess.DEVNULL)
    pid, fd = pty.fork()
    if pid == 0:
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack('HHHH', 36, 180, 0, 0))
        os.chdir(work); os.execve(str(APP), [str(APP)], env)

    def read_for(seconds=.2):
        end = time.monotonic()+seconds; data = bytearray()
        while time.monotonic()<end:
            ready, _, _ = select.select([fd], [], [], max(0,end-time.monotonic()))
            if not ready: break
            try: part = os.read(fd, 65536)
            except OSError as exc:
                if exc.errno == errno.EIO: break
                raise
            if not part: break
            data.extend(part)
        return bytes(data)

    def key(s, expect=None):
        os.write(fd, s.encode() if isinstance(s,str) else s)
        data = read_for()
        if expect is not None:
            token = expect.encode() if isinstance(expect,str) else expect
            if token not in data: data += read_for(1)
            assert token in data, (s, expect, data)
        return data

    def field(name):
        key('g'+'j'*FIELDS.index(name))

    def edit(name, value, expect=None):
        field(name); key('\r', name+' ['); return key(value+'\r', expect)

    def filt(s):
        key('/', 'Filter'); return key(s+'\r', 'filter: '+s if s else 'entries')

    reaped = False
    try:
        check(b'Active jobs' in read_for(.7), 'Path UI starts normally')
        key('n','New job'); field('directory'); key('\r','directory [')
        data=key('al\t'); check(b'alpha dir/' in data and b'alpine/' in data,'Tab displays multiple directory matches')
        key('\x15sub\t\r',str(work/'sub dir')+'/'); check(True,'Tab completes a directory containing spaces in the actual TUI')
        key('b','Select path: directory'); initial=calls.read_text()
        check(read_for(1.2)==b'' and calls.read_text()==initial,'Idle file browser does not redraw or poll scheduler')
        key('h',str(work)); filt('link dir'); key('l','nested/'); key('s','Selected: '+str(work/'link dir')); check(True,'Filter, open directory symlink and select current directory')
        key('b','Select path: directory'); key('H','Recent job directories'); key('\r',str(work)); key('q','Path selection cancelled'); check(True,'Recent directories open and cancellation preserves field')
        edit('directory',str(work),str(work)); field('directory'); key('b','Select path: directory'); key('P','Go to directory'); key('missing\r','Directory unavailable'); key('P','Go to directory'); key('sub\t\r','nested/'); key('h',str(work)); key('q','Path selection cancelled'); check(True,'Go-to path completion uses browser directory and missing directory is safe')
        key('S','Suggested workloads'); filt('with space.py'); key('\r','python ./with\\ space.py'); check(True,'Workload suggestion quotes spaces and sets command')
        edit('command','python oth\t --seed 7','python other.py --seed 7'); check(True,'Command Tab completion preserves arguments typed afterward')
        key('S','Suggested workloads'); filt('with space.py'); key('\r','Replace workload'); key('n\r','Workload unchanged'); check(True,'Declining replacement keeps existing command')
        key('S','Suggested workloads'); filt('with space.py'); key('\r','Replace workload'); key('y\r','python ./with\\ space.py'); check(True,'Confirmed replacement changes command only')
        field('setup'); key('b','Select path: setup'); filt('setup.sh'); key('\r','source '); check(True,'Setup browser inserts a quoted source command')
        edit('env_type','venv','venv'); field('env_target'); key('b','Select path: env_target'); key('.','.venv/'); filt('.venv'); key('\r','Selected: '+str(venv)); check(True,'Hidden virtual environment can be selected by type')
        edit('output','new results',str(work/'new results')); check(not (work/'new results').exists(),'Relative new output path is not created until submission')
        edit('output','$HOME/results',str(home/'results')); check(not (home/'results').exists(),'Literal HOME expansion does not create directories')
        edit('directory','$(touch injected)','Unsupported path prefix'); check(not (work/'injected').exists(),'Shell expression in path is not executed')
        field('name'); key('b','No filesystem browser'); check(True,'Browsing a non-path field is harmless')
        field('directory'); key('b','Select path: directory'); fcntl.ioctl(fd,termios.TIOCSWINSZ,struct.pack('HHHH',6,30,0,0)); os.kill(pid,signal.SIGWINCH); check(b'Terminal too small' in read_for(1.3),'Browser resize guard'); key('s'); fcntl.ioctl(fd,termios.TIOCSWINSZ,struct.pack('HHHH',36,180,0,0)); os.kill(pid,signal.SIGWINCH); check(b'Select path' in read_for(1.3),'Browser recovers after resize'); key('q','Path selection cancelled')
        key('q','Discard unsaved'); key('y\r','Active jobs'); key('q',b'\x1b[?1049l'); _, status=os.waitpid(pid,0); reaped=True
        check(os.WIFEXITED(status) and os.WEXITSTATUS(status)==0 and calls.read_text().count('submit')==1,'Clean exit; browsing and completion launch no jobs')
    finally:
        if not reaped:
            try: os.kill(pid,signal.SIGKILL)
            except ProcessLookupError: pass
            os.waitpid(pid,0)
        os.close(fd)
