#!/usr/bin/env python3
"""Development-only PTY regression test; no live Slurm or third-party packages."""
import errno
import fcntl
import os
from pathlib import Path
import pty
import select
import shutil
import signal
import struct
import tempfile
import termios
import time

APP = Path(__file__).resolve().parents[1] / 'bin/slurm-tui'

def check(condition, description):
    assert condition, description
    print('PASS: ' + description, flush=True)

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    bin_dir = root / 'bin'
    bin_dir.mkdir()
    calls = root / 'calls'
    calls.touch()
    for name, body in {
        'squeue': 'echo queue >> "$CALLS"\nprintf "101|one|RUNNING|0:01|mit_normal|node|Unknown\\n102|two|PENDING|0:00|mit_normal|Priority|Unknown\\n"',
        'sacct': 'echo accounting >> "$CALLS"',
        'conda': 'exit 0',
        'tput': 'echo dimensions >> "$CALLS"\nexec "$REAL_TPUT" "$@"',
        'tr': 'echo tr >> "$CALLS"\nexec "$REAL_TR" "$@"',
    }.items():
        path = bin_dir / name
        path.write_text('#!/usr/bin/env bash\n' + body + '\n')
        path.chmod(0o755)
    env = dict(os.environ, TERM='xterm-256color', HOME=tmp,
               SLURM_TUI_STATE_DIR=str(root / 'state'),
               SLURM_TUI_CONFIG_DIR=str(root / 'config'),
               SLURM_TUI_REFRESH='15', CALLS=str(calls),
               REAL_TPUT=shutil.which('tput'), REAL_TR=shutil.which('tr'),
               PATH=str(bin_dir) + ':' + os.environ['PATH'])
    env.pop('LINES', None)
    env.pop('COLUMNS', None)
    pid, fd = pty.fork()
    if pid == 0:
        fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack('HHHH', 24, 100, 0, 0))
        os.chdir(tmp)
        os.execve(str(APP), [str(APP)], env)

    def read_for(seconds):
        until = time.monotonic() + seconds
        data = bytearray()
        while time.monotonic() < until:
            ready, _, _ = select.select([fd], [], [], max(0, until - time.monotonic()))
            if not ready:
                break
            try:
                part = os.read(fd, 65536)
            except OSError as exc:
                if exc.errno == errno.EIO:
                    break
                raise
            if not part:
                break
            data.extend(part)
        return bytes(data)

    def key(value, seconds=0.25):
        os.write(fd, value)
        return read_for(seconds)

    def count(name):
        return calls.read_text().splitlines().count(name)

    reaped = False
    try:
        initial = read_for(0.8)
        check(b'Active jobs' in initial and count('queue') == 1, 'Initial active screen and single queue query')
        check(read_for(1.1) == b'', 'Active screen idle before polling deadline emits no output')
        nav = key(b'j')
        check(nav.count(b'\x1b[2K') == 2 and b'\x1b[2J' not in nav,
              'Active selection changes exactly two terminal rows')
        form = key(b'n')
        check(b'New job / edit specification' in form, 'Job editor opens')
        snapshot = calls.read_text()
        check(read_for(2.1) == b'' and calls.read_text() == snapshot,
              'Idle editor emits zero bytes and invokes no scheduler or rendering utilities')
        nav = key(b'j')
        check(nav.count(b'\x1b[2K') == 2 and b'\x1b[2J' not in nav and calls.read_text() == snapshot,
              'Editor selection changes exactly two rows without subprocesses')
        key(b'k')
        check(b'name [' in key(b'\r'), 'Field editor prompts correctly')
        check(b'renamed-job' in key(b'renamed-job\r'), 'Field edit restores updated form')
        check(read_for(1.1) == b'', 'Edited form remains idle without repaint')
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack('HHHH', 30, 110, 0, 0))
        os.kill(pid, signal.SIGWINCH)
        resize = read_for(1.2)
        check(b'\x1b[2J' in resize and b'New job / edit specification' in resize and count('dimensions') == 4,
              'Window resize performs one full repaint and dimension query')
        chooser = key(b'D', 0.5)
        check(b'Environment choices' in chooser, 'Environment chooser still opens')
        check(b'miniforge' in key(b'm\r', 0.5), 'Environment selection returns to form')
        snapshot = calls.read_text()
        check(read_for(15.5) == b'' and calls.read_text() == snapshot,
              'Editor stays silent and performs no polling across a full refresh interval')
        key(b'q')
        check(b'Active jobs' in key(b'y\r'), 'Returning to active screen works')
        read_for(1.5)
        check(count('queue') == 2, 'Active polling resumes after leaving editor')
        check(b'History' in key(b'h'), 'History screen opens')
        check(count('queue') == 2, 'History navigation does not query Slurm')
        key(b'r', 0.5)
        check(count('queue') == 3, 'Manual history refresh still queries Slurm')
        check(b'\x1b[?1049l' in key(b'q'), 'Exit restores original terminal')
        _, status = os.waitpid(pid, 0)
        reaped = True
        check(os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0, 'TUI exits successfully')
    finally:
        if not reaped:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.waitpid(pid, 0)
        os.close(fd)
