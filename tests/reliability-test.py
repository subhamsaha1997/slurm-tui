#!/usr/bin/env python3
"""Regression tests for absent accounting, controller evidence and local receipts."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

APP = Path(__file__).resolve().parents[1]/'bin/slurm-tui'

class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='slurm-reconcile-')
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name); self.state=self.root/'state'
        mocks=self.root/'bin'; mocks.mkdir()
        self.env=dict(os.environ, MOCK=str(self.root), PATH=str(mocks)+':'+os.environ['PATH'], SLURM_TUI_STATE_DIR=str(self.state), SLURM_TUI_CONFIG_DIR=str(self.root/'config'))
        self.env.pop('SLURM_TUI_PROJECT_PYTHON',None)
        for n,src in {
            'sbatch': 'n=$(cat "$MOCK/next" 2>/dev/null || echo 100); echo "$((n+1))" > "$MOCK/next"; echo "$n"',
            'squeue': '[[ ! -e "$MOCK/queue-error" ]] || exit 1; cat "$MOCK/queue"',
            'sacct': '[[ ! -e "$MOCK/acct-error" ]] || { echo "accounting offline" >&2; exit 1; }; cat "$MOCK/acct"',
            'scontrol': 'echo "${*: -1}" >> "$MOCK/probes"; cat "$MOCK/controller-${*: -1}" 2>/dev/null',
        }.items():
            p=mocks/n; p.write_text('#!/bin/bash\n'+src+'\n'); p.chmod(0o755)
        for n in ('queue','acct','probes'): (self.root/n).touch()
        (self.root/'experiments.toml').write_text('schema_version=1\n[project]\nname="Reliability"\n[experiments.baseline]\ncommand="echo test"\n[experiments.followup]\ncommand="echo next"\ndepends_on=["baseline"]\n')
    def call(self,*args,ok=True):
        r=subprocess.run([str(APP),*args],cwd=self.root,env=self.env,capture_output=True,text=True)
        self.assertEqual(r.returncode==0,ok,(args,r.stdout,r.stderr)); return r
    def submit(self,command='echo ok'):
        r=self.call('submit','--name','test','--command',command,'--yes')
        jid=r.stdout.splitlines()[0].split()[-1]
        return jid,self.record(jid)
    def record(self,jid):
        return next(d for d in (self.state/'jobs').glob('run-*') if (d/'job_id').read_text().strip()==jid)
    def state_of(self,d): return (d/'status.tsv').read_text().split('\t')[0]
    def source(self,d): return (d/'status_source').read_text().strip()
    def controller(self,jid,state='COMPLETED',code='0:0',user=None):
        user=user or subprocess.check_output(['id','-un'],text=True).strip()
        (self.root/f'controller-{jid}').write_text(f'JobId={jid} JobName=test UserId={user}(1000) JobState={state} StartTime=2026-12-07T05:32:00 EndTime=2026-12-07T05:32:30 RunTime=00:00:30 ExitCode={code}\n')
    def run_script(self,d,jid,restart=0):
        return subprocess.run(['bash',str(d/'job.sh')],cwd=self.root,env=dict(self.env,SLURM_JOB_ID=jid,SLURM_RESTART_COUNT=str(restart)),capture_output=True,text=True)
    def test_controller_then_accounting(self):
        jid,d=self.submit(); self.controller(jid)
        self.call('sync'); self.assertEqual((self.state_of(d),self.source(d)),('COMPLETED','scontrol'))
        (self.root/f'controller-{jid}').unlink(); self.call('sync'); self.assertEqual(self.state_of(d),'COMPLETED')
        (self.root/'acct').write_text(f'{jid}|FAILED|start|end|00:00:30|1:0\n')
        self.call('sync'); self.assertEqual((self.state_of(d),self.source(d)),('FAILED','sacct'))
    def test_live_queue_precedes_controller(self):
        jid,d=self.submit(); self.controller(jid)
        (self.root/'queue').write_text(f'{jid}|test|RUNNING|0:06|mit_normal|node|2026-12-07T05:32:00|00:10:00|09:54\n')
        self.call('sync'); self.assertEqual((self.state_of(d),self.source(d)),('RUNNING','squeue')); self.assertEqual((self.root/'probes').read_text(),''); self.assertEqual((d/'status.tsv').read_text().split('\t')[1],'2026-12-07T05:32:00')
    def test_stale_accounting_uses_controller(self):
        jid,d=self.submit(); self.controller(jid,'TIMEOUT','0:15')
        (self.root/'acct').write_text(f'{jid}|RUNNING|start|Unknown|0:06|0:0\n')
        self.call('sync'); self.assertEqual((self.state_of(d),self.source(d)),('TIMEOUT','scontrol'))
    def test_missing_and_invalid_controller(self):
        jid,d=self.submit(); self.controller(jid,user='not-the-current-user')
        self.call('sync'); self.assertEqual((self.state_of(d),self.source(d)),('AWAITING_ACCOUNTING','unconfirmed'))
        self.call('sync'); self.assertEqual((self.root/'probes').read_text().splitlines(),[jid])
        (d/'controller_probe').unlink(); self.controller(jid,code='1:0'); self.call('sync'); self.assertEqual(self.state_of(d),'AWAITING_ACCOUNTING')
    def test_accounting_error_reports_partial_and_applies_controller(self):
        self.call('project','run','baseline','--yes'); jid='100'; d=self.record(jid); self.controller(jid)
        (self.root/'acct-error').touch(); r=self.call('project','status','--refresh',ok=False)
        self.assertIn('Refresh incomplete',r.stderr); self.assertIn('COMPLETED',r.stdout); self.assertIn('scontrol',r.stdout); self.assertEqual(self.state_of(d),'COMPLETED')
        self.assertFalse((self.state/'cache/sync.time').exists()); self.assertTrue((self.state/'cache/sync.attempt').exists())
    def test_success_failure_receipts_preserve_exit_and_output(self):
        for command,code in [('echo ok',0),('echo before; false; echo after',1),('exit 7',7),('exec bash -c "exit 9"',9),('false | true',1)]:
            jid,d=self.submit(command); r=self.run_script(d,jid); self.assertEqual(r.returncode,code); self.assertNotIn('after',r.stdout)
            fields=(d/'execution.tsv').read_text().strip().split('\t'); self.assertEqual(fields[:4],['1',jid,'0','EXITED']); self.assertEqual(fields[-1],str(code))
            self.assertEqual(self.state_of(d),'SUBMITTED')
        self.call('sync'); self.assertEqual(self.state_of(d),'AWAITING_ACCOUNTING')
    def test_setup_failure_receipt(self):
        self.call('submit','--command','echo should-not-run','--setup','exit 17','--yes'); d=self.record('100')
        r=self.run_script(d,'100'); self.assertEqual(r.returncode,17); self.assertNotIn('should-not-run',r.stdout); self.assertTrue((d/'execution.tsv').read_text().endswith('\t17\n'))
    def test_receipt_never_grants_reuse_or_implicit_retry(self):
        self.call('project','run','baseline','--yes'); d=self.record('100'); self.run_script(d,'100'); self.call('sync')
        r=self.call('project','status','--json'); row=json.loads(r.stdout)[0]; self.assertEqual(row['state'],'AWAITING_ACCOUNTING'); self.assertEqual(row['latest']['receipt']['exit'],'0')
        self.call('project','run','followup','--reuse','baseline=100','--yes',ok=False); self.call('project','run','baseline','--yes',ok=False)
        self.assertEqual((self.root/'next').read_text().strip(),'101')
    def test_restart_receipt_replaces_previous_attempt_and_rejects_bad_id(self):
        self.call('project','run','baseline','--yes'); d=self.record('100'); self.run_script(d,'100'); self.run_script(d,'100',restart=2)
        self.assertEqual(json.loads(self.call('project','status','--json').stdout)[0]['latest']['receipt']['restart'],2)
        self.run_script(d,'999'); self.assertIsNone(json.loads(self.call('project','status','--json').stdout)[0]['latest']['receipt'])
    def test_no_receipt_without_slurm_environment(self):
        jid,d=self.submit(); env=dict(self.env); env.pop('SLURM_JOB_ID',None)
        r=subprocess.run(['bash',str(d/'job.sh')],env=env,capture_output=True,text=True); self.assertEqual(r.returncode,0); self.assertFalse((d/'execution.tsv').exists())
    def test_probe_budget_and_fairness(self):
        jobs=[self.submit() for _ in range(7)]; self.call('sync'); self.assertEqual(len((self.root/'probes').read_text().splitlines()),5)
        self.call('sync'); self.assertEqual(len(set((self.root/'probes').read_text().splitlines())),7)
        self.call('sync'); self.assertEqual(len((self.root/'probes').read_text().splitlines()),7)
    def test_queue_error_keeps_cached_state(self):
        jid,d=self.submit(); self.controller(jid); (self.root/'queue-error').touch(); self.call('sync',ok=False); self.assertEqual(self.state_of(d),'SUBMITTED'); self.assertEqual((self.root/'probes').read_text(),'')

if __name__=='__main__': unittest.main(verbosity=2)
