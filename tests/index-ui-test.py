#!/usr/bin/env python3
"""Project switching must stay usable during slow scheduler synchronization."""
import os, subprocess, tempfile
from pathlib import Path
from pty_terminal import Terminal,APP,check

with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp);state=root/'state';mocks=root/'mock';mocks.mkdir();(state/'jobs').mkdir(parents=True)
    env=dict(os.environ,TERM='xterm-256color',SLURM_TUI_KEYMAP='modern',SLURM_TUI_STATE_DIR=str(state),SLURM_TUI_CONFIG_DIR=str(root/'config'),SLURM_TUI_REFRESH='9999',PATH=str(mocks)+':'+os.environ['PATH'],MOCK=tmp)
    env.pop('SLURM_TUI_PROJECT_PYTHON',None)
    for name,script in {'squeue':'touch "$MOCK/started"; for ((i=0;i<400;i++)); do [[ ! -e "$MOCK/release" ]] || break; sleep .05; done; printf "101|test|RUNNING|00:01|mit_normal|node|start|01:00:00|59:59\\n"','sacct':'exit 0','scontrol':'exit 1','sbatch':'touch "$MOCK/unexpected-submit"; exit 1','scancel':'touch "$MOCK/unexpected-cancel"; exit 1'}.items():
        f=mocks/name;f.write_text('#!/bin/bash\n'+script+'\n');f.chmod(0o755)
    for i,name in enumerate(('Alpha Project','Beta Project')):
        p=root/str(i);p.mkdir();(p/'experiments.toml').write_text('schema_version=1\n[project]\nname="'+name+'"\n[experiments.test]\ncommand="echo test"\n')
        subprocess.run([str(APP),'project','register',str(p)],env=env,cwd=root,check=True,capture_output=True)
        d=state/'jobs'/f'run-{i}';d.mkdir();(d/'spec').mkdir();(d/'logs').mkdir()
        jid=str(101+i)
        for k,v in {'project_root':str(p),'project_experiment':'test','job_id':jid,'submitted':'2026-01-01','status.tsv':('SUBMITTED' if i==0 else 'COMPLETED')+'\t-\t-\t00:00:01\t0:0','status_source':('local' if i==0 else 'sacct'),'spec/command':f'echo RUN_{i}','output_dir':str(d/'logs'),f'logs/slurm-{jid}.out':f'LOG_PROJECT_{i}'}.items():(d/k).write_text(v+'\n')
    try:
        with Terminal(env,root,('workspace',)) as t:
            start=t.read(2);assert b'Alpha Project' in start and b'Beta Project' in start,start
            t.key(b'l',.5);t.expect(b'r',b'Refreshing Slurm');assert (root/'started').exists()
            t.key(b'h',.5);t.key(b'j',.3);out=t.key(b'l',.5);assert b'Beta Project' in out,out
            t.expect(b'o',b'LOG_PROJECT_1');t.key(b'q',.5)
            check(not (root/'release').exists(),'Project switching and selected log remain responsive while scheduler is blocked')
            (root/'release').touch();t.read(1);out=t.key(b'\x0c',.5);assert b'Beta Project' in out and b'102' in out and b'COMPLETED' in out,out
            check(b'101' not in out,'Completed refresh cannot replace the newly selected project with stale rows')
            t.key(b'h',.4);t.key(b'k',.3);t.key(b'l',.4);out=t.key(b'\x0c',.4);assert b'101' in out and b'RUNNING' in out,out
            check(not (root/'unexpected-submit').exists() and not (root/'unexpected-cancel').exists(),'Refresh updates original project without implicit mutation');t.key(b'q');t.wait()
    finally:(root/'release').touch()
