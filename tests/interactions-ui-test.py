"""New keymap, tabs, bookmarks and visual marks under a mock scheduler."""
from pathlib import Path
import os,tempfile,subprocess,json
from pty_terminal import Terminal,APP,check
with tempfile.TemporaryDirectory() as tmp:
 root=Path(tmp);other=root/'other';other.mkdir();mocks=root/'mocks';mocks.mkdir();state=root/'state'
 (root/'experiments.toml').write_text('schema_version=1\n[project]\nname="Alpha Project"\n[experiments.alpha]\ncommand="echo alpha"\n[experiments.beta]\ncommand="echo beta"\n')
 (other/'experiments.toml').write_text('schema_version=1\n[project]\nname="Zeta Project"\n[experiments.alpha]\ncommand="echo other"\n')
 for cmd in ('squeue','sacct','scontrol','sbatch','scancel'):
  p=mocks/cmd;p.write_text('#!/bin/bash\necho called >> "$MOCK/calls"\nexit 1\n');p.chmod(0o755)
 env=dict(os.environ,TERM='xterm-256color',MOCK=tmp,PATH=str(mocks)+':'+os.environ['PATH'],SLURM_TUI_STATE_DIR=str(state),SLURM_TUI_CONFIG_DIR=str(root/'config'),SLURM_TUI_REFRESH='9999',SLURM_TUI_KEYMAP='modern')
 for folder in (root,other):subprocess.run([str(APP),'project','register',str(folder)],cwd=root,env=env,check=True,capture_output=True)
 def show(t,k,text):
  out=t.key(k,.7)
  if text not in out:out+=t.key(b'\x0c',.5)
  assert text in out,(k,text,out)
 with Terminal(env,root,rows=27,cols=155) as t:
  assert b'Alpha Project' in t.read(5)
  show(t,b's',b'Which-key: s');show(t,b'\x1b',b'Alpha Project');check(not (root/'calls').exists(),'Opening scheduler menu and cancelling performs no RPCs')
  show(t,b'v',b'VISUAL');show(t,b'j',b'marked 2');t.key(b'\x1b');show(t,b's',b'Which-key: s');show(t,b'p',b'2 experiments');t.key(b'h');check(not (root/'calls').exists(),'Visual range feeds a read-only plan, not a submission')
  show(t,b't',b'Which-key: t');show(t,b'n',b'Zeta Project');t.key(b'j');show(t,b'l',b'Tab: Zeta Project');show(t,b't',b'Which-key: t');show(t,b'h',b'Tab: Alpha Project');show(t,b'\x0c',b'marked 2');check(True,'Tab switching preserves isolated selections')
  show(t,b'g',b'Which-key: g');show(t,b'm',b'Bookmark name');t.key(b'\x15favorite\r');show(t,b'z',b'Find project or experiment');show(t,b'Zeta Project alpha\r',b'Global finder');show(t,b'l',b'Tab: Zeta Project');show(t,b'g',b'Which-key: g');show(t,b'b',b'favorite');show(t,b'l',b'Tab: Alpha Project');check(True,'Finder and bookmark navigate to exact project')
  show(t,b':',b'Command palette');show(t,b'diagnostics\r',b'Commands');show(t,b'l',b'Synchronization diagnostics');t.key(b'h');t.key(b'q');t.wait()
 nav=json.loads((state/'workspace-navigation.json').read_text());check(len(nav['tabs'])==2 and 'marked' not in str(nav),'Tabs persisted without marks or reuse authorizations');check(not (root/'calls').exists(),'New navigation and discovery operations make no scheduler calls')
