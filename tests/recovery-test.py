#!/usr/bin/env python3
"""Recovery tests with disposable local state and scheduler stubs."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

APP=Path(__file__).resolve().parents[1]/'bin/slurm-tui'

class RecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name); self.state=self.root/'state'; bin=self.root/'bin';bin.mkdir()
        self.env=dict(os.environ,MOCK=tmp.name,SLURM_TUI_STATE_DIR=str(self.state),SLURM_TUI_CONFIG_DIR=str(self.root/'config'),PATH=str(bin)+':'+os.environ['PATH'])
        self.env.pop('SLURM_TUI_PROJECT_PYTHON',None)
        (self.root/'experiments.toml').write_text('schema_version=1\n[experiments.a]\ncommand="echo a"\n[experiments.b]\ncommand="echo b"\ndepends_on=["a"]\n[experiments.c]\ncommand="echo c"\ndepends_on=["b"]\n')
        for n,s in {'squeue':'[[ ! -f "$MOCK/offline" ]] || exit 1; cat "$MOCK/queue"', 'sacct':'cat "$MOCK/acct"', 'scontrol':'exit 1', 'scancel':'printf "%s\\n" "$@" >> "$MOCK/cancel"; [[ ! -f "$MOCK/deny" ]]', 'sbatch':'n=$(cat "$MOCK/next" 2>/dev/null || echo 100); echo "$((n+1))" > "$MOCK/next"; echo "$n"'}.items():
            p=bin/n;p.write_text('#!/bin/bash\n'+s+'\n');p.chmod(0o755)
        for n in ('queue','acct','cancel'): (self.root/n).touch()
    def call(self,*args,ok=True):
        r=subprocess.run([str(APP),*args],cwd=self.root,env=self.env,text=True,capture_output=True)
        self.assertEqual(r.returncode==0,ok,(args,r.stdout,r.stderr));return r.stdout if ok else r.stderr
    def p(self,*args,**kwargs): return self.call('project',*args,**kwargs)
    def record(self,id):return next(d for d in (self.state/'jobs').glob('run-*') if (d/'job_id').exists() and (d/'job_id').read_text().strip()==id)
    def row(self,id,state='PENDING',reason='DependencyNeverSatisfied'):return f'{id}|b|{state}|0:00|mit_normal|{reason}|Unknown\n'
    def unresolved(self):
        self.p('run','a','--yes');self.p('status','--refresh')
    def test_archive_restore_and_no_false_success(self):
        self.unresolved();d=self.record('100');before=(d/'status.tsv').read_bytes()
        self.p('archive','100','--reason','old',ok=False);self.assertFalse((d/'archive.json').exists())
        self.p('archive','100','--reason','old','--yes');self.assertEqual((d/'status.tsv').read_bytes(),before)
        self.assertIn('ARCHIVED (unconfirmed)',self.p('status'))
        self.p('run','b','--reuse','a=100','--yes',ok=False)
        self.p('restore','100','--yes');self.assertIn('unresolved/active',self.p('run','a','--yes',ok=False))
        self.p('archive','100','--reason','checked','--yes');self.p('run','a','--yes');self.assertEqual((self.root/'next').read_text().strip(),'102')
    def test_archive_refuses_live_or_offline_and_reappearance(self):
        self.unresolved();(self.root/'queue').write_text(self.row('100','RUNNING','node'))
        self.p('archive','100','--reason','x','--yes',ok=False)
        (self.root/'queue').write_text('');(self.root/'offline').touch();self.p('archive','100','--reason','x','--yes',ok=False)
        (self.root/'offline').unlink();self.p('archive','100','--reason','x','--yes');(self.root/'queue').write_text(self.row('100','RUNNING','node'));self.p('run','a','--yes',ok=False)
        self.assertEqual((self.root/'next').read_text().strip(),'101')
    def test_blocked_chain_and_cancel_confirmation(self):
        self.p('run','--yes');(self.root/'acct').write_text('100|FAILED|start|end|0:01|42:0\n');(self.root/'queue').write_text(self.row('101')+self.row('102',reason='Dependency'))
        rows=json.loads(self.p('status','--refresh','--json'));self.assertEqual([r['state'] for r in rows],['FAILED','BLOCKED (PENDING)','BLOCKED (PENDING)'])
        self.p('cancel-blocked','101',ok=False);self.p('cancel-blocked','102','--yes',ok=False);self.assertEqual((self.root/'cancel').read_text(),'')
        self.p('cancel-blocked','101','--yes');self.assertIn('--state=PENDING',(self.root/'cancel').read_text());self.assertTrue((self.record('101')/'cancel_request.json').exists());self.assertEqual((self.record('101')/'status.tsv').read_text().split('\t')[0],'PENDING')
    def test_cancel_race_and_failure(self):
        self.p('run','a','--yes');(self.root/'queue').write_text(self.row('100','RUNNING','node'));self.p('cancel-blocked','100','--yes',ok=False);self.assertEqual((self.root/'cancel').read_text(),'')
        (self.root/'queue').write_text(self.row('100'));(self.root/'deny').touch();self.p('cancel-blocked','100','--yes',ok=False);self.assertFalse((self.record('100')/'cancel_request.json').exists())
    def test_diagnostics_receipt_and_isolation(self):
        self.unresolved();d=self.record('100');(d/'execution.tsv').write_text('1\t100\t0\tEXITED\t2026-12-07T00:00:00+0000\t2026-12-07T00:00:01+0000\t42\n')
        self.assertIn('EXITED (42) / unconfirmed',self.p('status'));self.assertIn('controller probe',self.p('diagnostics'));self.p('cancel-blocked','999','--yes',ok=False)
        self.p('archive','999','--reason','x','--yes',ok=False)

if __name__=='__main__':unittest.main(verbosity=2)
