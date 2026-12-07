"""Navigate from experiment to historical run to artifact with h/j/k/l."""
import os,tempfile
from pathlib import Path
from pty_terminal import Terminal,check
with tempfile.TemporaryDirectory() as tmp:
 root=Path(tmp);state=root/'state';d=state/'jobs/run-old';(d/'spec').mkdir(parents=True);(d/'logs').mkdir();mocks=root/'mock';mocks.mkdir()
 (root/'experiments.toml').write_text('schema_version=1\n[experiments.alpha]\ncommand="true"\n')
 for k,v in {'project_root':str(root),'project_experiment':'alpha','job_id':'101','submitted':'2026-01-01','status.tsv':'FAILED\t-\t-\t00:00:01\t42:0','output_dir':str(d/'logs')}.items(): (d/k).write_text(v+'\n')
 (d/'logs/slurm-101.out').write_text('ARTIFACT_STDOUT_UNIQUE\n');(d/'logs/slurm-101.err').write_text('ARTIFACT_STDERR_UNIQUE\n');(d/'job.sh').write_text('ARTIFACT_SCRIPT_UNIQUE\n');(d/'spec/command').write_text('ARTIFACT_COMMAND_UNIQUE\n')
 for cmd in ('squeue','sacct','scontrol','sbatch','scancel'):
  f=mocks/cmd;f.write_text('#!/bin/bash\necho called >> "$MOCK/calls"\nexit 1\n');f.chmod(0o755)
 env=dict(os.environ,TERM='xterm-256color',MOCK=tmp,PATH=str(mocks)+':'+os.environ['PATH'],SLURM_TUI_STATE_DIR=str(state),SLURM_TUI_CONFIG_DIR=str(root/'config'),SLURM_TUI_REFRESH='9999')
 with Terminal(env,root,rows=25,cols=130) as t:
  t.read(5);t.key(b'l');t.expect(b'l',b'artifacts [focus]');t.key(b'j');t.expect(b'l',b'ARTIFACT_STDOUT_UNIQUE');t.key(b'h');t.key(b'j');t.expect(b'l',b'ARTIFACT_STDERR_UNIQUE');t.key(b'h');t.key(b'j');t.expect(b'l',b'ARTIFACT_SCRIPT_UNIQUE');t.key(b'h');t.key(b'j');t.expect(b'l',b'ARTIFACT_COMMAND_UNIQUE');t.key(b'h');t.key(b'h');t.key(b'h');t.key(b'q');t.wait()
 check(not (root/'calls').exists(),'Navigating exact-run virtual artifacts never calls Slurm')
