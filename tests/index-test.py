#!/usr/bin/env python3
"""Incremental index and authoritative-source invariants."""
import os,sys,tempfile,unittest,subprocess
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'lib/project'))
import model,registry,index

class IndexTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name)
        env=patch.dict(os.environ,{'SLURM_TUI_STATE_DIR':str(self.root/'state')});env.start();self.addCleanup(env.stop)
        self.jobs=model.state_dir()/'jobs';self.jobs.mkdir(parents=True)
        self.a,self.b=[self.project(n) for n in ('A','B')]
        self.one=self.run_record('one',self.a,100);self.two=self.run_record('two',self.b,200)
    def project(self,name):
        p=self.root/name;p.mkdir();f=p/'experiments.toml';f.write_text('schema_version=1\n[project]\nname="'+name+'"\n[experiments.test]\ncommand="echo test"\n');return registry.register(model.Project.load(f))
    def run_record(self,key,p,jid):
        d=self.jobs/('run-'+key);d.mkdir();(d/'spec').mkdir()
        for k,v in {'project_root':str(p.root),'project_experiment':'test','job_id':str(jid),'submitted':'2026-01-01','status.tsv':'COMPLETED\t-\t-\t00:00:01\t0:0','status_source':'sacct','spec/requeue':'no'}.items():(d/k).write_text(v+'\n')
        return d
    def atomic(self,path,value):
        tmp=path.with_suffix('.tmp');tmp.write_text(value);tmp.replace(path)
    def test_matches_fresh_rows_and_registry(self):
        snap=index.RunIndex.build();self.assertEqual(snap.rows(self.a),model.status_rows(self.a));self.assertEqual(snap.rows(self.b),model.status_rows(self.b));self.assertEqual(snap.summaries(registry.entries()),registry.summaries(registry.entries()))
    def test_warm_lookup_no_record_reads(self):
        snap=index.RunIndex.build();catalog=registry.entries()
        with patch('index.read_record',side_effect=AssertionError('unexpected record read')),patch('index.read',side_effect=AssertionError('unexpected root read')):
            for _ in range(50):snap.rows(self.a);snap.rows(self.b);snap.summaries(catalog)
            new=index.RunIndex.build(snap);self.assertEqual(new.loaded,0);self.assertEqual(new.scanned,2)
    def test_incremental_atomic_change_new_and_removed(self):
        snap=index.RunIndex.build();self.atomic(self.one/'status.tsv','FAILED\t-\t-\t00:00:01\t1:0\n');self.run_record('new',self.b,201)
        import shutil;shutil.rmtree(self.two)
        new=index.RunIndex.build(snap);self.assertEqual(new.loaded,2);self.assertEqual(snap.rows(self.a)[0]['state'],'COMPLETED');self.assertEqual(new.rows(self.a),model.status_rows(self.a));self.assertEqual(new.rows(self.b),model.status_rows(self.b))
    def test_in_place_edit_full_refresh_and_authoritative_cli(self):
        snap=index.RunIndex.build();(self.one/'status.tsv').write_text('FAILED\t-\t-\t00:00:01\t1:0\n');self.assertEqual(snap.rows(self.a)[0]['state'],'COMPLETED');self.assertEqual(model.status_rows(self.a)[0]['state'],'FAILED');self.assertEqual(index.RunIndex.build(snap,force=True).rows(self.a)[0]['state'],'FAILED')
    def test_snapshot_roundtrip_and_corruption(self):
        snap=index.RunIndex.refresh();saved=index.RunIndex.load();self.assertIsNotNone(saved);self.assertEqual(saved.rows(self.a),snap.rows(self.a));self.assertEqual(index.RunIndex.build(saved).loaded,0);index.RunIndex.cache_path().write_text('broken');self.assertIsNone(index.RunIndex.load());self.assertEqual(index.RunIndex.refresh().rows(self.b),model.status_rows(self.b))
    def test_uncertain_records_rechecked_even_without_folder_change(self):
        (self.one/'status.tsv').write_text('SUBMITTING\n');snap=index.RunIndex.build();(self.one/'status.tsv').write_text('FAILED\t-\t-\t00:00:01\t1:0\n');new=index.RunIndex.build(snap);self.assertEqual(new.rows(self.a)[0]['state'],'FAILED');self.assertEqual(new.loaded,1)
    def test_cli_rebuild_without_scheduler(self):
        env=dict(os.environ,SLURM_TUI_CONFIG_DIR=str(self.root/'config'))
        r=subprocess.run([str(model.APP),'project','index','--rebuild'],env=env,capture_output=True,text=True,check=True)
        self.assertIn('Indexed records: 2',r.stdout);self.assertIn('Rebuild:',r.stdout)
        self.assertEqual(index.RunIndex.load().rows(self.a),model.status_rows(self.a))
    def test_empty_index_does_not_imply_not_run(self):
        self.assertEqual(index.RunIndex.empty().rows(self.a)[0]['state'],'LOADING_INDEX')
if __name__=='__main__':unittest.main(verbosity=2)
