#!/usr/bin/env python3
"""Project integration suite: actual Bash backend, disposable scheduler mocks."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import sys

APP = Path(__file__).resolve().parents[1]/'bin/slurm-tui'
sys.path.insert(0,str(APP.parents[1]/'lib/project'))
from model import Project, Plan, ProjectError, records, progress_for, project_lock

CONFIG = '''schema_version = 1
[project]
name = "Project test"
[defaults]
directory = "./work space"
cpus = 2
memory = "4G"
time = "01:00:00"
[experiments.baseline]
command = "echo baseline"
progress = true
[experiments.proposed]
command = "echo proposed"
cpus = 4
[experiments.validation]
command = "echo validation"
depends_on = ["baseline", "proposed"]
'''

class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='slurm-project-')
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name); self.work=self.root/'work space'; self.work.mkdir()
        self.path=self.root/'experiments.toml'; self.path.write_text(CONFIG)
        self.state=self.root/'state'; self.bin=self.root/'mock'; self.bin.mkdir()
        self.env=dict(os.environ, SLURM_TUI_STATE_DIR=str(self.state),SLURM_TUI_CONFIG_DIR=str(self.root/'config'), MOCK=str(self.root),PATH=str(self.bin)+':'+os.environ['PATH'])
        self.env.pop('SLURM_TUI_PROJECT_PYTHON',None)
        for name,src in {
            'sbatch':'''if [[ $1 == --test-only ]]; then exit 0; fi
n=$(cat "$MOCK/next" 2>/dev/null || echo 100); echo "$((n+1))" > "$MOCK/next"
printf '%s\\n' "$@" > "$MOCK/args-$n"
if [[ -f "$MOCK/fail-$n" ]]; then echo 'lost acknowledgement' >&2; exit 1; fi
echo "$n;mock"''',
            'squeue':'cat "$MOCK/queue"', 'sacct':'cat "$MOCK/acct"',
            'sinfo':"echo 'mit_normal|up|12:00:00'", 'scancel':'exit 0', 'scontrol':'echo mock',
        }.items():
            p=self.bin/name;p.write_text('#!/bin/bash\n'+src+'\n');p.chmod(0o755)
        (self.root/'queue').touch();(self.root/'acct').touch()
    def call(self,*args,ok=True,cwd=None):
        r=subprocess.run([str(APP),*args],cwd=cwd or self.work,env=self.env,capture_output=True,text=True)
        self.assertEqual(r.returncode==0,ok,(args,r.stdout,r.stderr))
        return r.stdout if ok else r.stderr
    def args(self,id): return (self.root/f'args-{id}').read_text().splitlines()
    def jobs(self): return list((self.state/'jobs').glob('run-*'))
    def job(self,id): return next(d for d in self.jobs() if (d/'job_id').exists() and (d/'job_id').read_text().strip()==str(id))
    def complete(self,*ids):
        (self.root/'acct').write_text(''.join(f'{i}|COMPLETED|2026-01-01T00:00:00|2026-01-01T00:01:00|00:01:00|0:0\n' for i in ids));self.call('sync')
    def test_discovery_and_preview(self):
        out=self.call('project','plan','validation');self.assertIn('baseline: SUBMIT',out);self.assertIn('proposed: SUBMIT',out);self.assertIn('validation: SUBMIT',out);self.assertIn('cpus/task=4',out);self.assertIn(str(self.work),out);self.assertFalse(self.jobs());self.assertFalse((self.root/'next').exists())
    def test_parallel_dependency_and_journal(self):
        self.call('project','run','--yes');self.assertEqual(len(self.jobs()),3)
        self.assertNotIn('--dependency=', ' '.join(self.args(100)));self.assertNotIn('--dependency=', ' '.join(self.args(101)))
        self.assertIn('--dependency=afterok:100:101',self.args(102));self.assertIn('--kill-on-invalid-dep=yes',self.args(102))
        data=json.loads(next((self.state/'projects').glob('*/plans/*.json')).read_text());self.assertEqual(data['state'],'SUBMITTED');self.assertEqual(data['config'],CONFIG);self.assertEqual(data['results']['validation']['id'],'102')
        self.assertEqual((self.job(101)/'spec/cpus').read_text().strip(),'4');self.assertEqual((self.job(101)/'project_experiment').read_text().strip(),'proposed');self.assertIn('Project:',self.call('show','101'))
    def test_sequential(self):
        self.call('project','run','--sequential','--yes');self.assertIn('--dependency=afterok:100',self.args(101));self.assertIn('--dependency=afterok:100:101',self.args(102))
    def test_selection_and_override(self):
        self.call('project','run','baseline','--set','cpus=7','--yes');self.assertEqual(len(self.jobs()),1);self.assertIn('--cpus-per-task=7',self.args(100));self.assertIn('--chdir='+str(self.work),self.args(100))
    def test_invalid_definitions(self):
        for bad in (CONFIG.replace('"baseline", "proposed"','"absent"'), CONFIG.replace('[experiments.baseline]','[experiments.baseline]\ndepends_on = ["validation"]'),CONFIG.replace('cpus = 4','cpus = true'),CONFIG.replace('cpus = 4','unknown = 4'),CONFIG.replace('schema_version = 1','schema_version = true')):
            self.path.write_text(bad);self.call('project','run','--yes',ok=False);self.assertFalse(self.jobs())
    def test_all_preflight_before_submission(self):
        self.path.write_text(CONFIG.replace('echo validation','if'));self.call('project','run','--yes',ok=False);self.assertFalse(self.jobs())
    def test_no_login_execution(self):
        self.path.write_text(CONFIG.replace('echo baseline',f'touch {self.root}/executed'));self.call('project','plan','baseline');self.call('project','run','baseline','--yes');self.assertFalse((self.root/'executed').exists())
    def test_duplicate_active_and_uncertain(self):
        self.call('project','run','baseline','--yes');self.assertIn('already has',self.call('project','run','baseline','--yes',ok=False));self.assertEqual(len(self.jobs()),1)
        self.call('project','run','baseline','--allow-active','--yes');self.assertEqual(len(self.jobs()),2)
        (self.root/'fail-102').touch();self.call('project','run','proposed','--yes',ok=False)
        self.assertIn('Uncertain',self.call('project','run','validation','--allow-active','--yes',ok=False));self.assertEqual(len(self.jobs()),3)
    def test_partial_submission_stops(self):
        (self.root/'fail-101').touch();self.call('project','run','--yes',ok=False);self.assertEqual(len(self.jobs()),2);self.assertFalse((self.root/'args-102').exists())
        data=json.loads(next((self.state/'projects').glob('*/plans/*.json')).read_text());self.assertEqual(data['state'],'STOPPED');self.assertIn('lost acknowledgement',data['error']);self.assertIn('STOPPED',self.call('project','plans'))
    def test_reuse_matching_successful_only(self):
        self.call('project','run','baseline','--yes');self.call('project','run','validation','--reuse','baseline=100','--yes',ok=False);self.complete(100)
        self.call('project','run','validation','--reuse','baseline=100','--yes');self.assertIn('--dependency=afterok:101',self.args(102));self.assertEqual((self.job(102)/'project_dependencies').read_text().strip(),'100:101');self.assertEqual(len(self.jobs()),3)
        self.complete(100,101,102);self.path.write_text(CONFIG.replace('echo baseline','echo modified'))
        self.assertIn('specification differs',self.call('project','plan','validation','--reuse','baseline=100',ok=False))
    def test_blocked_and_manual_rerun(self):
        self.call('project','run','--yes');(self.root/'acct').write_text('100|COMPLETED|x|y|00:01:00|0:0\n101|FAILED|x|y|00:01:00|1:0\n102|CANCELLED|x|y|00:00:00|0:0\n');out=self.call('project','status','--refresh');self.assertIn('BLOCKED (CANCELLED)',out);self.assertEqual(len(self.jobs()),3)
        self.call('project','run','validation','--reuse','baseline=100','--yes');self.assertIn('--dependency=afterok:103',self.args(104));self.assertEqual(len(self.jobs()),5)
    def test_progress_and_legacy_rerun(self):
        self.call('project','run','baseline','--yes');d=self.job(100);self.assertIn('SLURM_TUI_PROGRESS_FILE',(d/'job.sh').read_text());self.assertNotIn('100%',self.call('project','status'))
        (d/'progress.txt').write_text('completed=2\ntotal=5\nmessage=test\n');self.assertIn('2/5',self.call('project','status'))
        (d/'progress.txt').write_text('completed=9\ntotal=5\n');self.assertNotIn('9/5',self.call('project','status'))
        self.call('rerun','100','--cpus','3','--yes');new=self.job(101);self.assertEqual((new/'project_root').read_text().strip(),str(self.root));self.assertEqual((new/'parent_job_id').read_text().strip(),'100');self.assertIn('SLURM_TUI_PROGRESS_FILE',(new/'job.sh').read_text());self.assertFalse((new/'progress.txt').exists())
    def test_project_isolation_and_removed_definition(self):
        self.call('project','run','baseline','--yes');other=self.root/'other';other.mkdir();(other/'experiments.toml').write_text(CONFIG.replace('./work space','.'))
        out=self.call('project','status',cwd=other);self.assertIn('NOT_RUN',out);self.assertNotIn('\t100\t',out)
        self.path.write_text(CONFIG[:CONFIG.index('[experiments.baseline]')]+ '[experiments.new]\ncommand="echo new"\n');self.assertIn('baseline',self.call('project','runs'))
    def test_init_no_overwrite_and_runtime_fallback(self):
        self.call('project','init',cwd=self.root,ok=False);self.assertEqual(self.path.read_text(),CONFIG)
        d=self.root/'new';d.mkdir();self.call('project','init',cwd=d);self.assertIn('baseline',self.call('project','list',cwd=d))
        self.env['SLURM_TUI_PROJECT_PYTHON']='/not/available';self.call('project','doctor',ok=False);self.assertEqual(self.call('--version').strip(),'0.7.0-alpha.3');self.assertIn('history',self.call('--help'))
    def test_stale_plan_and_project_lock(self):
        # Model-level test using the same real backend and environment.
        from unittest.mock import patch
        with patch.dict(os.environ,self.env,clear=True):
            p=Project.load(self.path);plan=Plan.build(p,['baseline']);self.path.write_text(CONFIG+'\n# changed\n')
            with self.assertRaisesRegex(ProjectError,'changed after preview'):plan.submit()
            with project_lock(p):
                with self.assertRaisesRegex(ProjectError,'lock exists'):plan.submit()
        self.assertFalse(self.jobs())

if __name__=='__main__': unittest.main(verbosity=2)
