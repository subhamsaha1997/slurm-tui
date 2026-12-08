#!/usr/bin/env python3
"""Historical accounting budget, fairness, manual refresh, and live priority."""
import os,tempfile,subprocess,unittest
from pathlib import Path
APP=Path(__file__).resolve().parents[1]/'bin/slurm-tui'
class SyncTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name);self.jobs=self.root/'state/jobs';self.jobs.mkdir(parents=True);bin=self.root/'bin';bin.mkdir();self.env=dict(os.environ,PATH=str(bin)+':'+os.environ['PATH'],MOCK=str(self.root),SLURM_TUI_STATE_DIR=str(self.root/'state'),SLURM_TUI_CONFIG_DIR=str(self.root/'config'))
        for n,s in {'squeue':'cat "$MOCK/queue"','sacct':'while [[ $# -gt 0 ]]; do if [[ $1 == -j ]]; then echo "$2" >> "$MOCK/queries"; shift; fi; shift; done; cat "$MOCK/acct"','scontrol':'exit 1'}.items():
            p=bin/n;p.write_text('#!/bin/bash\n'+s+'\n');p.chmod(0o755)
        for n in ('queue','acct','queries'):(self.root/n).touch()
    def record(self,jid,state='COMPLETED',source='scontrol'):
        d=self.jobs/f'run-{jid:05d}';d.mkdir();(d/'spec').mkdir();(d/'job_id').write_text(str(jid)+'\n');(d/'status.tsv').write_text(state+'\t-\t-\t00:00:01\t0:0\n');(d/'status_source').write_text(source+'\n');return d
    def sync(self,background=True):
        (self.root/'queries').write_text('');r=subprocess.run([str(APP),'sync'],env=dict(self.env,SLURM_TUI_BACKGROUND_SYNC='1' if background else '0'),capture_output=True,text=True);self.assertEqual(r.returncode,0,r.stderr);return set((self.root/'queries').read_text().replace('\n',',').strip(',').split(','))-set([''])
    def test_budget_rotation_and_explicit_full_sync(self):
        for i in range(100,215):self.record(i)
        for i in range(300,310):self.record(i,source='sacct')
        first=self.sync();second=self.sync();third=self.sync();self.assertEqual((len(first),len(second),len(third)),(50,50,15));self.assertFalse(first&second or first&third or second&third);self.assertEqual(len(self.sync()),0);self.assertEqual(len(self.sync(False)),115)
    def test_live_job_bypasses_rate_limit(self):
        d=self.record(100,'AWAITING_ACCOUNTING','unconfirmed');self.sync();(self.root/'queue').write_text('100|test|RUNNING|00:01|mit_normal|node|start|01:00:00|59:59\n');self.sync();self.assertTrue((d/'status.tsv').read_text().startswith('RUNNING\t'));self.assertEqual((d/'status_source').read_text().strip(),'squeue')
    def test_manual_reconciliation_ignores_recent_hint(self):
        d=self.record(100);self.sync();(self.root/'acct').write_text('100|FAILED|start|end|00:00:01|1:0\n');self.assertEqual(self.sync(),set());self.assertEqual(self.sync(False),{'100'});self.assertTrue((d/'status.tsv').read_text().startswith('FAILED\t'))
if __name__=='__main__':unittest.main(verbosity=2)
