#!/usr/bin/env python3
"""PTY integration tests for project switching and historical run selection."""
import errno
import fcntl
import os
from pathlib import Path
import pty
import select
import signal
import struct
import tempfile
import termios
import time

APP=Path(__file__).resolve().parents[1]/'bin/slurm-tui'

def check(ok,label):
    assert ok,label
    print('PASS: '+label,flush=True)

class Terminal:
    def __init__(self, env, root, args=(), rows=26, cols=130):
        self.pid,self.fd=pty.fork();self.reaped=False
        if self.pid==0:
            signal.signal(signal.SIGINT,signal.SIG_DFL)
            signal.signal(signal.SIGTERM,signal.SIG_DFL)
            fcntl.ioctl(0,termios.TIOCSWINSZ,struct.pack('HHHH',rows,cols,0,0));os.chdir(root)
            os.execve(str(APP),[str(APP),*args],env)
    def read(self, seconds=.25):
        end=time.monotonic()+seconds; out=bytearray()
        while time.monotonic()<end:
            r,_,_=select.select([self.fd],[],[],max(0,end-time.monotonic()))
            if not r: break
            try: data=os.read(self.fd,65536)
            except OSError as exc:
                if exc.errno==errno.EIO:break
                raise
            if not data:break
            out.extend(data)
        return bytes(out)
    def key(self,value,seconds=.3):
        os.write(self.fd,value);return self.read(seconds)
    def expect(self,value,text,seconds=.5):
        out=self.key(value,seconds)
        if text not in out:out+=self.read(3)
        assert text in out,(value,text,out)
        return out
    def wait(self,expected=0):
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            pid,st=os.waitpid(self.pid,os.WNOHANG)
            if pid:
                self.reaped=True;assert os.WIFEXITED(st) and os.WEXITSTATUS(st)==expected,st;return
            self.read(.05)
        raise AssertionError('TUI did not exit')
    def resize(self,r,c):
        fcntl.ioctl(self.fd,termios.TIOCSWINSZ,struct.pack('HHHH',r,c,0,0));os.kill(self.pid,signal.SIGWINCH);return self.read(.5)
    def __enter__(self):return self
    def __exit__(self,*_):
        if not self.reaped:
            try:os.kill(self.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            os.waitpid(self.pid,0)
        os.close(self.fd)

with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp); mocks=root/'mocks';mocks.mkdir()
    (root/'experiments.toml').write_text('schema_version=1\n[project]\nname="Curses project"\n[experiments.alpha]\ncommand="echo alpha"\n[experiments.beta]\ncommand="echo beta"\ndepends_on=["alpha"]\n')
    for n,cmd in {'squeue':'echo queue >> "$MOCK/calls"', 'sacct':'echo acct >> "$MOCK/calls"', 'sbatch':'echo submit >> "$MOCK/calls"; echo 101', 'editor':'echo editor >> "$MOCK/calls"; exit 0'}.items():
        f=mocks/n;f.write_text('#!/bin/bash\n'+cmd+'\n');f.chmod(0o755)
    env=dict(os.environ,TERM='xterm-256color',MOCK=tmp,EDITOR='editor',PATH=str(mocks)+':'+os.environ['PATH'],SLURM_TUI_STATE_DIR=str(root/'state'),SLURM_TUI_CONFIG_DIR=str(root/'config'),SLURM_TUI_REFRESH='9999')
    env.pop('SLURM_TUI_PROJECT_PYTHON',None)
    def calls():return (root/'calls').read_text() if (root/'calls').exists() else ''
    import subprocess
    other=root/'other project'; other.mkdir()
    (other/'experiments.toml').write_text('schema_version=1\n[project]\nname="Zeta Project"\n[experiments.alpha]\ncommand="echo other"\n')
    subprocess.run([str(APP),'project','register',str(other)],env=env,cwd=root,check=True,capture_output=True)
    def fake_run(key,jid,stamp,project,content):
        d=root/'state/jobs'/key; d.mkdir(); (d/'spec').mkdir(); (d/'logs').mkdir()
        for name,value in {'project_root':str(project),'project_experiment':'alpha','job_id':jid,'submitted':stamp,'status.tsv':'COMPLETED\t-\t-\t00:00:01\t0:0','output_dir':str(d/'logs')}.items():
            (d/name).write_text(value+'\n')
        (d/'spec/command').write_text(content+'\n'); (d/'logs'/f'slurm-{jid}.out').write_text(content+'\n')
        (d/'logs'/f'slurm-{jid}.err').write_text('ERR '+content+'\n')
    (root/'state/jobs').mkdir(parents=True,exist_ok=True)
    subprocess.run([str(APP),'project','register',str(root)],env=env,cwd=root,check=True,capture_output=True)
    fake_run('run-new','101','2026-01-01',root,'NEW_LOG_UNIQUE')
    fake_run('run-old','90','2000-01-01',root,'OLD_LOG_UNIQUE')
    fake_run('run-other','99','2000-01-01',other,'OTHER_LOG_UNIQUE')
    before=calls()
    with Terminal(env,root,('workspace',)) as t:
        start=t.read(3);check(b'Projects' in start and b'Zeta Project' in start,'Global workspace lists both registered projects')
        t.expect(b'l',b'Run history');t.expect(b'l',b'[focus]');t.expect(b'j',b'90');t.expect(b'o',b'OLD_LOG_UNIQUE');t.expect(b'q',b'Curses project');t.expect(b'x',b'ERR OLD_LOG_UNIQUE');t.expect(b'h',b'Curses project');check(calls()==before,'Selected historical stdout and stderr belong to the exact older record')
        t.expect(b'l',b'Run 90');t.expect(b'h',b'Experiments | l Details');t.expect(b'h',b'Projects | l Runs');t.key(b'j');t.key(b'k');t.expect(b'l',b'Experiments | l Details');t.expect(b'o',b'OLD_LOG_UNIQUE');t.expect(b'h',b'Curses project');check(calls()==before,'Hierarchy remembers older run across experiment selection and parent/child navigation')
        t.expect(b'h',b'Projects | l Runs');t.expect(b'h',b'Zeta Project');t.expect(b'l',b'Curses project');t.expect(b'l',b'Experiments | l Details');t.expect(b'o',b'OLD_LOG_UNIQUE');t.expect(b'h',b'Curses project');check(calls()==before,'h returns to projects and l reopens the selected project without resetting the run')
        t.expect(b'H',b'OLD_LOG_UNIQUE');t.expect(b'q',b'Curses project');t.expect(b'c',b'Job 90');t.expect(b'q',b'Curses project');check(calls()==before,'Historical inspection and cancelled recovery target the exact old run')
        t.key(b'1 ');t.expect(b'h',b'Zeta Project');t.key(b'j');t.expect(b'l',b'Switch project?');t.expect(b'q',b'Curses project');check(calls()==before,'Declined project switch preserves selection without scheduler calls')
        t.expect(b'h',b'Zeta Project');t.key(b'j');t.expect(b'l',b'Switch project?');t.expect(b'y',b'Project switched: Zeta Project');t.expect(b'o',b'OTHER_LOG_UNIQUE');t.expect(b'q',b'Zeta Project');check(calls()==before,'Project switch isolates same-named experiments and their log actions')
        t.expect(b'h',b'Curses project');t.key(b'k');t.expect(b'l',b'Curses project');t.expect(b'l',b'Experiments | l Details');t.expect(b'o',b'OLD_LOG_UNIQUE');t.expect(b'h',b'Curses project');check(calls()==before,'Switching back to a project restores its own run cursor')
        t.expect(b'h',b'Projects | l Runs');t.expect(b'h',b'Zeta Project');t.key(b'j');t.expect(b'l',b'Zeta Project')
        t.key(b'q');t.wait()
    with Terminal(env,root,('workspace',)) as t:
        assert b'Zeta Project' in t.read(3);t.expect(b'\r',b'OTHER_LOG_UNIQUE');t.key(b'q');t.wait();check(calls()==before,'Workspace remembers last project across sessions without submission')

    with Terminal(env,root,('workspace',),rows=18,cols=76) as t:
        assert b'Zeta Project' in t.read(2)
        t.key(b'k');t.expect(b'l',b'Curses project');t.expect(b'j',b'beta');t.expect(b'l',b'No recorded runs');t.expect(b'l',b'No recorded runs to inspect.');t.expect(b'h',b'Projects | l Runs');t.expect(b'h',b'Zeta Project');t.expect(b'l',b'Curses project');t.key(b'q');t.wait();check(calls()==before,'Narrow terminal traverses hierarchy and handles empty run list without submission')
