"""Modern typed editor, picker, config migration and cancelled time request."""
from pathlib import Path
import os,tempfile,subprocess
from pty_terminal import Terminal,check
with tempfile.TemporaryDirectory() as tmp:
 root=Path(tmp);state=root/'state';mocks=root/'mocks';mocks.mkdir();d=state/'jobs/run-test';(d/'spec').mkdir(parents=True)
 p=root/'experiments.toml';p.write_text('schema_version=1\n[defaults]\ncpus=2\n[experiments.alpha]\ncommand="echo alpha"\n[experiments.beta]\ncommand="echo beta"\n');(root/'sim folder').mkdir();(root/'test.py').write_text('print(1)')
 for k,v in {'project_root':str(root),'project_experiment':'alpha','job_id':'123','status.tsv':'RUNNING\t-\t-\t00:10:00\t-','submitted':'2026-12-07'}.items():(d/k).write_text(v+'\n')
 (d/'spec/time').write_text('01:00:00\n')
 for cmd in ('squeue','sacct','scontrol','sbatch','scancel'):
  f=mocks/cmd;f.write_text('#!/bin/bash\necho called >> "$MOCK/calls"\nexit 1\n');f.chmod(0o755)
 env=dict(os.environ,TERM='xterm-256color',MOCK=tmp,PATH=str(mocks)+':'+os.environ['PATH'],SLURM_TUI_STATE_DIR=str(state),SLURM_TUI_CONFIG_DIR=str(root/'config'),SLURM_TUI_REFRESH='9999',SLURM_TUI_KEYMAP='modern')
 def show(t,k,text):
  out=t.key(k,.7)
  if text not in out:out+=t.key(b'\x0c',.5)
  assert text in out,(k,text,out)
 with Terminal(env,root,rows=30,cols=150) as t:
  t.read(5);show(t,b's',b'Which-key: s');show(t,b't',b'Job time management');t.key(b'q');check(not (root/'calls').exists(),'Cancelling wall-time inspection makes no RPCs')
  show(t,b'i',b'Experiment editor: alpha');show(t,b'l',b'Edit command (plain value)');t.key(b'\x15echo typed\r');t.key(b'jj');show(t,b'b',b'File picker:');show(t,b'/',b'Filter paths');t.key(b'sim folder\r');t.key(b'l');t.key(b'\r');show(t,b'S',b'Save experiment definition?');show(t,b'y',b'Experiment definition saved');check('echo typed' in p.read_text() and 'sim folder' in p.read_text(),'Plain command and directory picker save exact typed values')
  check((root/'config/config.toml').exists(),'New configuration migrated to TOML');t.key(b'q');t.wait()
 check(not (root/'calls').exists(),'Editing and browsing make no scheduler calls')
