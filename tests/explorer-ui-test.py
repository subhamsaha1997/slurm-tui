#!/usr/bin/env python3
"""PTY checks for new explorer workflows using only local mock records."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from pty_terminal import Terminal, APP, check

with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp); mocks=root/'mocks'; mocks.mkdir(); state=root/'state'
    p=root/'experiments.toml'; p.write_text('schema_version=1\n[project]\nname="Explorer Test"\n[defaults]\npartition="test"\n[experiments.alpha]\ncommand="echo alpha"\n[experiments.beta]\ncommand="echo beta"\n')
    for cmd in ('squeue','sacct','sbatch','scancel','scontrol'):
        f=mocks/cmd; f.write_text('#!/bin/bash\necho called >> "$MOCK/calls"\nexit 1\n'); f.chmod(0o755)
    env=dict(os.environ,TERM='xterm-256color',MOCK=tmp,PATH=str(mocks)+':'+os.environ['PATH'],SLURM_TUI_STATE_DIR=str(state),SLURM_TUI_CONFIG_DIR=str(root/'config'),SLURM_TUI_REFRESH='9999')
    env.pop('SLURM_TUI_PROJECT_PYTHON',None)
    d=state/'jobs'/'run-alpha'; (d/'spec').mkdir(parents=True); (d/'logs').mkdir()
    for k,v in {'project_root':str(root),'project_experiment':'alpha','job_id':'101','submitted':'2026-01-01','status.tsv':'FAILED\t-\t-\t00:00:01\t42:0','output_dir':str(d/'logs')}.items(): (d/k).write_text(v+'\n')
    log=d/'logs/slurm-101.out';log.write_text('START_LOG\nSEARCH_TARGET\nEND_LOG\n');(d/'spec/command').write_text('echo old command\n')
    def assert_view(t,key,text):
        out=t.key(key,.4)
        if text not in out: out+=t.key(b'\x0c',.4)
        assert text in out,(key,text,out)
    with Terminal(env,root,rows=28,cols=140) as t:
        start=t.read(5); assert b'Explorer Test' in start,start
        assert_view(t,b'f',b'Filter current list');assert_view(t,b'state:failed\r',b'1/2 experiments visible');assert_view(t,b'l',b'Run history [focus]')
        assert_view(t,b'o',b'SEARCH_TARGET');assert_view(t,b'/',b'Find in current log window');assert_view(t,b'SEARCH_TARGET\r',b'find: SEARCH_TARGET');assert_view(t,b'F',b'FOLLOW');
        with log.open('a') as f: f.write('LIVE_APPEND_UNIQUE\n')
        assert b'LIVE_APPEND_UNIQUE' in t.read(2.5);assert_view(t,b'h',b'Explorer Test');check(True,'Log search and explicit follow display appended output for selected run')
        t.key(b'h');assert_view(t,b'f',b'Filter current list');assert_view(t,b'\x15nothingmatches\r',b'0/2 experiments visible');assert_view(t,b's',b'Select an experiment first');t.key(b'q');check(not (root/'calls').exists(),'Empty filter cannot submit the whole project')
        assert_view(t,b'f',b'Filter current list');t.key(b'\x15\r');assert_view(t,b'/',b'Find in current list');t.key(b'beta\r');assert_view(t,b'i',b'Experiment editor: beta');assert_view(t,b'l',b'Edit command');t.key(b'\x15"echo updated"\r');assert_view(t,b'S',b'Save experiment definition?');assert_view(t,b'y',b'Experiment definition saved');check('echo updated' in p.read_text(),'Field editor saves only selected definition after confirmation')
        assert_view(t,b'A',b'New experiment name');assert_view(t,b'gamma\r',b'Experiment editor: gamma');assert_view(t,b'l',b'Edit command');t.key(b'"echo gamma"\r');assert_view(t,b'S',b'Save experiment definition?');assert_view(t,b'q',b'Experiment editor: gamma');t.key(b'h');check('gamma' not in p.read_text(),'Cancelled creation leaves TOML untouched')
        assert_view(t,b'A',b'New experiment name');assert_view(t,b'gamma\r',b'Experiment editor: gamma');assert_view(t,b'l',b'Edit command');t.key(b'\x1b[200~"echo gamma"\x1b[201~\r');assert_view(t,b'S',b'Save experiment definition?');assert_view(t,b'y',b'Experiment definition saved');check('echo gamma' in p.read_text(),'Confirmed creation accepts bracketed paste as text only')
        assert_view(t,b'C',b'Workspace display settings');assert_view(t,b'l',b'Comma-separated columns');t.key(b'\x15state,job\r');assert_view(t,b'\x0c',b'Explorer Test');check((root/'config/workspace-ui.json').exists(),'Display column settings saved locally')
        assert_view(t,b',',b'Sort current list');t.key(b'j');t.key(b'l');t.key(b'q');t.wait()
    check(not (root/'calls').exists(),'Explorer search, filter, log, edit, settings and sort perform no scheduler calls')
