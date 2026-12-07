#!/usr/bin/env python3
"""PTY tests for reversible project removal, with no scheduler mutations."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
from pty_terminal import Terminal, APP, check

with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp);state=root/'state';mocks=root/'mock';mocks.mkdir()
    env=dict(os.environ,TERM='xterm-256color',SLURM_TUI_KEYMAP='modern',
             SLURM_TUI_STATE_DIR=str(state),SLURM_TUI_CONFIG_DIR=str(root/'config'),
             SLURM_TUI_REFRESH='9999',PATH=str(mocks)+':'+os.environ['PATH'],CALLS=str(root/'calls'))
    env.pop('SLURM_TUI_PROJECT_PYTHON',None)
    for name in ('squeue','sacct','scontrol','sinfo','sbatch','scancel','sstat'):
        f=mocks/name;f.write_text('#!/bin/bash\nprintf "%s\\n" "$0" >> "$CALLS"\nexit 1\n');f.chmod(0o755)
    a,b,c=(root/n for n in ('A','B','C'))
    def cli(*args):
        return subprocess.run([str(APP),'project',*args],env=env,cwd=root,check=True,capture_output=True,text=True).stdout
    for p in (a,b,c):
        p.mkdir();(p/'experiments.toml').write_text('schema_version=1\n[project]\nname="'+p.name+' Project"\n[experiments.alpha]\ncommand="echo hello"\n')
        cli('register',str(p))
    (c/'experiments.toml').unlink()
    d=state/'jobs/run-test';d.mkdir(parents=True);(d/'spec').mkdir();(d/'logs').mkdir()
    for name,value in {'project_root':str(a),'project_experiment':'alpha','job_id':'101','submitted':'2026-01-01','status.tsv':'RUNNING\t-\t-\t00:00:01\t-','output_dir':str(d/'logs'),'spec/command':'echo preserved','logs/slurm-101.out':'preserved output'}.items():
        (d/name).write_text(value+'\n')
    (a/'result.txt').write_text('scientific output')
    preserved={p:p.read_bytes() for p in [a/'experiments.toml',a/'result.txt',*filter(Path.is_file,d.rglob('*'))]}
    def registered(p):return str(p) in cli('projects')
    def unchanged():return all(p.read_bytes()==v for p,v in preserved.items())
    with Terminal(env,root,('workspace',)) as t:
        assert b'A Project' in t.read(2)
        t.expect(b'd',b'Remove project?');t.expect(b'q',b'Projects');check(registered(a),'Cancelling removal preserves registry')
        t.key(b'l',.5);t.key(b'h',.5);t.key(b'j',.3);t.key(b'l',.5) # A and B tabs
        t.key(b'h',.5);t.key(b'k',.3)
        out=t.expect(b'd',b'Remove project?');assert str(a).encode() in out and b'Cached active experiments: 1' in out
        t.key(b'y',.5);check(not registered(a) and registered(b) and unchanged(),'Remove another open tab, preserve active run, source and results')
        t.key(b'l',.5);t.key(b'tl',.5);t.key(b'q');t.wait()
    nav=json.loads((state/'workspace-navigation.json').read_text());check(str(a) not in nav['tabs'] and str(a) not in nav['cursors'] and str(b) in nav['tabs'],'Removed tab is not restored by navigation persistence')
    with Terminal(env,root,('workspace',),rows=18,cols=70) as t:
        assert b'B Project' in t.read(2)
        t.key(b'j');t.expect(b'd',b'Remove project?');t.key(b'y',.5);check(not registered(c),'Remove unavailable project in narrow terminal')
        t.key(b'l',.5);t.key(b'h',.5);t.expect(b'd',b'Remove project?');t.key(b'y',.5);t.expect(b'\x0c',b'No registered projects');t.key(b'q');t.wait()
    check(not registered(b) and unchanged(),'Remove current and last project without reopening it')
    cli('register',str(a));check(registered(a) and '101' in subprocess.run([str(APP),'project','runs'],env=env,cwd=a,check=True,capture_output=True,text=True).stdout,'Explicit registration restores access to saved history')
    check(not (root/'calls').exists(),'No scheduler calls during project removal or restoration')
