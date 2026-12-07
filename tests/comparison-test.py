import os,sys,tempfile,unittest,json,csv,io
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'lib/project'))
from model import Project,ProjectError
from comparison import compare,render
class ComparisonTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.env=patch.dict(os.environ,{'SLURM_TUI_STATE_DIR':str(self.root/'state')});self.env.start();self.addCleanup(self.env.stop)
  (self.root/'experiments.toml').write_text('schema_version=1\n[experiments.test]\ncommand="different current definition"\n');self.project=Project.load(self.root/'experiments.toml')
  self.a=self.make('run-a','100','00:02:00','COMPLETED','1','=formula');self.b=self.make('run-b','101','00:01:00','COMPLETED','2','echo new')
 def make(self,name,jid,elapsed,state,cpus,cmd):
  d=self.root/'state/jobs'/name;(d/'spec').mkdir(parents=True)
  for k,v in {'project_root':str(self.root),'project_experiment':'test','job_id':jid,'status.tsv':f'{state}\t-\t-\t{elapsed}\t0:0','status_source':'sacct','spec/cpus':cpus,'spec/command':cmd,'project_git_commit':'abc','project_git_dirty':'yes'}.items():(d/k).write_text(v)
  return d
 def test_saved_specs_and_ratio(self):
  x=compare(self.project,'100','run-b');self.assertEqual(x['a']['spec']['command'],'=formula');self.assertEqual(x['runtime']['speedup_a_over_b'],2);self.assertEqual(x['runtime']['runtime_change_percent'],-50);self.assertIsNone(x['a']['spec']['memory']);self.assertIn('not causal',x['caveat'])
 def test_failed_and_unconfirmed_no_ratio(self):
  (self.b/'status_source').write_text('unconfirmed');self.assertIsNone(compare(self.project,'100','101')['runtime']);(self.b/'status_source').write_text('sacct');(self.b/'status.tsv').write_text('FAILED\t-\t-\t00:01:00\t42:0');self.assertIsNone(compare(self.project,'100','101')['runtime'])
 def test_exports_and_scope(self):
  data=compare(self.project,'100','101');self.assertEqual(json.loads(render(data,'json'))['a']['job_id'],'100');self.assertTrue(any(r['run_a']=="'=formula" for r in csv.DictReader(io.StringIO(render(data,'csv')))));self.assertIn('spec.cpus',render(data,'markdown',True))
  with self.assertRaises(ProjectError):compare(self.project,'100','100')
  with self.assertRaises(ProjectError):compare(self.project,'100','not-found')
if __name__=='__main__':unittest.main(verbosity=2)
