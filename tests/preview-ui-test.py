#!/usr/bin/env python3
"""Wall-clock display using a cached scheduler snapshot, without real RPCs."""
import os
from pathlib import Path
import tempfile
from pty_terminal import Terminal,check

with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp); state=root/'state'; cache=state/'cache'; cache.mkdir(parents=True); mocks=root/'mocks';mocks.mkdir()
    (root/'experiments.toml').write_text('schema_version=1\n[project]\nname="Time Preview"\n[experiments.alpha]\ncommand="true"\n[experiments.beta]\ncommand="true"\n')
    env=dict(os.environ,TERM='xterm-256color',PATH=str(mocks)+':'+os.environ['PATH'],SLURM_TUI_STATE_DIR=str(state),SLURM_TUI_CONFIG_DIR=str(root/'config'),SLURM_TUI_REFRESH='9999',MOCK=tmp)
    env.pop('SLURM_TUI_PROJECT_PYTHON',None)
    for cmd in ('squeue','sacct','scontrol','sbatch','scancel'):
        f=mocks/cmd;f.write_text('#!/bin/bash\necho called >> "$MOCK/calls"\nexit 1\n');f.chmod(0o755)
    for name,jid,command in [('alpha','101','ALPHA_COMMAND'),('beta','102','BETA_COMMAND')]:
        d=state/'jobs'/('run-'+name);(d/'spec').mkdir(parents=True)
        for k,v in {'project_root':str(root),'project_experiment':name,'job_id':jid,'status.tsv':'RUNNING\t-\t-\t00:55:00\t-','status_source':'squeue','submitted':'2026-12-07T05:00:00'}.items(): (d/k).write_text(v+'\n')
        (d/'spec/command').write_text(command+'\n');(d/'spec/time').write_text('01:00:00\n')
    (cache/'queue').write_text('101|alpha|RUNNING|00:55:00|test|node|start|02:00:00|01:05:00\n102|beta|RUNNING|00:55:00|test|node|start|01:00:00|00:05:00\n')
    (cache/'queue.time').write_text('2026-12-07T05:55:00-0500\n')
    with Terminal(env,root,rows=28,cols=150) as t:
        initial=t.read(6);check(b'Time Preview' in initial and b'01:05:00' in initial,'Preview shows scheduler-reported remaining time instead of request estimate')
        out=t.key(b'j',.8);check(b'00:05:00' in out and b'WARNING' in out,'Near-timeout warning follows the selected job')
        out=t.key(b'k',.8);out+=t.key(b'\x0c',.3);check(b'ALPHA_COMMAND' in out and b'01:05:00' in out and b'BETA_COMMAND' not in out,'Returning to another job renders its own preview')
        check(t.read(.6)==b'','Idle preview does not redraw')
        t.key(b'q');t.wait()
    check(not (root/'calls').exists(),'Time display and navigation do not contact Slurm')
