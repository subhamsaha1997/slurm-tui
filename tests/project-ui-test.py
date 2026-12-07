#!/usr/bin/env python3
"""PTY smoke and safety tests for the optional curses frontend."""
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
        env=dict(env);env.setdefault('SLURM_TUI_KEYMAP','legacy')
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
    with Terminal(env,root) as t:
        start=t.read(3)
        assert b'Curses project' in start and b'Selected experiment' in start,repr(start)
        check(True,'Project auto-discovery opens split-pane curses interface')
        check(t.read(.6)==b'' and calls()=='','Idle screen emits no bytes and performs no scheduler calls')
        t.expect(b'j',b'beta');t.expect(b'v',b'Review submission plan',1);check(t.read(.4)==b'' and 'submit' not in calls(),'Plan modal stays idle without submitting')
        t.expect(b'q',b'Curses project');t.expect(b's',b'Scope: selected/marked',1);t.expect(b'q',b'Curses project');t.expect(b'a',b'Scope: ALL experiments',1);t.expect(b'q',b'Curses project');check('submit' not in calls(),'Selected and all scopes are explicit; cancelling submits nothing')
        t.expect(b'?',b'Project help');t.expect(b'q',b'Curses project');t.expect(b'e',b'Project definition reloaded',1);check('editor' in calls(),'Help and external editor return to project')
        t.key(b'\x1b[200~syq\x1b[201~',.7);check('submit' not in calls(),'Bracketed paste cannot trigger submission')
        t.expect(b'r',b'Slurm synchronized.',1);check('queue' in calls(),'Manual scheduler refresh uses existing backend')
        check(b'Terminal too small' in t.resize(6,30),'Tiny terminal guard');t.key(b'sy');check('submit' not in calls(),'Tiny terminal blocks hidden submit action')
        check(b'Curses project' in t.resize(26,130),'Resize restores split interface');out=t.key(b'q',.5);t.wait();check(b'\x1b[?2004l' in out,'Exit restores terminal paste mode')
    with Terminal(env,root,('project','tui')) as t:
        assert b'Curses project' in t.read(3);os.kill(t.pid,signal.SIGTERM);out=t.read(.5);t.wait(143);check(b'\x1b[?2004l' in out,'SIGTERM restores curses terminal')
    check('submit' not in calls(),'No real or mock submissions from cancelled UI plans')

    with Terminal(env,root,('project','tui')) as t:
        assert b'Curses project' in t.read(3)
        t.expect(b's',b'Review submission plan',1)
        t.expect(b'y',b'Submission result',2)
        t.expect(b'q',b'Curses project')
        check(calls().count('submit')==1,'Confirmed project submission invokes the mock scheduler exactly once')
        ds=list((root/'state/jobs').glob('run-*'))
        check(len(ds)==1 and (ds[0]/'project_experiment').read_text().strip()=='alpha','Curses submit records selected experiment and job ID')
        t.expect(b'J',b'Recent submission journals');t.expect(b'q',b'Curses project');check(calls().count('submit')==1,'Journal view does not submit additional jobs')
        before=calls();t.expect(b'I',b'Synchronization diagnostics');t.expect(b'q',b'Curses project');check(calls()==before,'Diagnostics do not contact scheduler')
        t.expect(b'c',b'Cancel blocked job?');t.expect(b'q',b'Curses project');check(calls()==before,'Declining cancellation does not contact scheduler')
        t.expect(b'c',b'Cancel blocked job?');t.expect(b'y',b'not currently pending',1);t.expect(b'q',b'Curses project');check(calls().count('submit')==1,'Confirmed cancellation refuses job absent from live queue')
        t.key(b'q');t.wait()
