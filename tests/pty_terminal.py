#!/usr/bin/env python3
"""Shared PTY harness for workspace and explorer integration tests."""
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
        if text not in out:out+=self.read(.5)
        if text not in out and text in (b'[focus]',b'Experiments | l Details',b'Projects | l Runs',b'90',b'Curses project',b'Zeta Project'):
            out+=self.key(b'\x0c',.5)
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
