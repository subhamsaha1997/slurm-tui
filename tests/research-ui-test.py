"""End-to-end mock research workflows; only explicit usage refresh calls Slurm."""
from pathlib import Path
import os,tempfile,subprocess,json
from pty_terminal import Terminal,APP,check
with tempfile.TemporaryDirectory() as tmp:
 root=Path(tmp);state=root/'state';mocks=root/'mocks';mocks.mkdir()
 (root/'experiments.toml').write_text('schema_version=1\n[project]\nname="Research Integration"\n[experiments.alpha]\ncommand="echo alpha"\n')
 for key,jid,elapsed,cpus,cmd in [('run-a','100','00:02:00','1','echo old'),('run-b','101','00:01:00','2','echo new')]:
  d=state/'jobs'/key;(d/'spec').mkdir(parents=True)
  for k,v in {'project_root':str(root),'project_experiment':'alpha','job_id':jid,'status.tsv':f'COMPLETED\t-\t-\t{elapsed}\t0:0','status_source':'sacct','submitted':'2026-12-07','spec/cpus':cpus,'spec/command':cmd}.items():(d/k).write_text(v+'\n')
 for cmd in ('squeue','scontrol','sbatch','scancel','sstat'):
  f=mocks/cmd;f.write_text('#!/bin/bash\necho '+cmd+' >> "$MOCK/calls"\nexit 1\n');f.chmod(0o755)
 f=mocks/'sacct';f.write_text('#!/bin/bash\necho sacct >> "$MOCK/calls"\nprintf "101|COMPLETED|2|60|00:01:00||4Gn|10|\\n101.batch|COMPLETED|2|60|00:01:00|512M|||\\n"\n');f.chmod(0o755)
 env=dict(os.environ,TERM='xterm-256color',MOCK=tmp,PATH=str(mocks)+':'+os.environ['PATH'],SLURM_TUI_STATE_DIR=str(state),SLURM_TUI_CONFIG_DIR=str(root/'config'),SLURM_TUI_REFRESH='9999',SLURM_TUI_KEYMAP='modern')
 def cli(*args):return subprocess.run([str(APP),'project',*args],cwd=root,env=env,check=True,text=True,capture_output=True).stdout
 check(json.loads(cli('compare','100','101','--format','json'))['runtime']['speedup_a_over_b']==2,'CLI compares exact runs and computes observed speedup')
 check(json.loads(cli('usage','101','--json')) is None and not (root/'calls').exists(),'Cache-only resource view makes no RPC')
 usage=json.loads(cli('usage','101','--refresh','--json'));check(usage['cpu_efficiency_percent']==50 and (root/'calls').read_text().splitlines()==['sacct'],'Explicit accounting refresh makes exactly one read-only query')
 cli('notebook','101','--note','Unique CLI research observation');cli('notebook','101','--paper-result','yes');check('Unique CLI research observation' in cli('report','--paper-only'),'Notebook data exported in Markdown')
 def show(t,key,expected):
  out=t.key(key,.45)
  if expected not in out:out+=t.key(b'\x0c',.4)
  assert expected in out,(key,expected,out)
 with Terminal(env,root,rows=30,cols=155) as t:
  assert b'Research Integration' in t.read(5)
  show(t,b'/',b'Find in current list');show(t,b'al',b'alpha');t.key(b'\r');t.key(b'l');show(t,b'd',b'Which-key: d');show(t,b'c',b'Compare with saved run');show(t,b'l',b'Run comparison');t.key(b'h')
  show(t,b'd',b'Which-key: d');show(t,b'u',b'Resource usage');t.key(b'h');show(t,b'd',b'Which-key: d');show(t,b'n',b'Research notebook');t.key(b'h');show(t,b'\x0c',b'Notebook action');show(t,b'l',b'Append research note');t.key(b'Unique UI note\r');show(t,b'\x0c',b'Save research annotation?');show(t,b'y',b'Research annotation saved');t.key(b'q');t.wait()
 check('Unique UI note' in cli('report','101'),'Confirmed UI annotation targets selected run')
 check((root/'calls').read_text().splitlines()==['sacct'],'Comparison, notebook, and cached UI usage never call scheduler')
