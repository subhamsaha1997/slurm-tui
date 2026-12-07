import os,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'lib/project'))
from model import Project,ProjectError
from recovery import select_run
from notebook import load,update,report
class NotebookTests(unittest.TestCase):
 def setUp(self):
  tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name);self.env=patch.dict(os.environ,{'SLURM_TUI_STATE_DIR':str(self.root/'state')});self.env.start();self.addCleanup(self.env.stop)
  (self.root/'experiments.toml').write_text('schema_version=1\n[experiments.test]\ncommand="echo test"\n');self.project=Project.load(self.root/'experiments.toml');d=self.root/'state/jobs/run-a';(d/'spec').mkdir(parents=True);self.d=d
  for k,v in {'project_root':str(self.root),'project_experiment':'test','job_id':'100','status.tsv':'COMPLETED\t-\t-\t00:00:30\t0:0','status_source':'sacct','spec/command':'echo test','project_git_commit':'abc','project_git_dirty':'yes'}.items():(d/k).write_text(v)
 def test_note_and_tag_preserve_run(self):
  before=(self.d/'status.tsv').read_bytes();self.assertEqual(load(self.project,select_run(self.project,'100'))['notes'],[]);update(self.project,'100','note','<script>\nresult');update(self.project,'100','add-tag','paper');update(self.project,'100','add-tag','paper');data=update(self.project,'100','paper-result',True);self.assertEqual(data['tags'],['paper']);self.assertEqual((self.d/'status.tsv').read_bytes(),before);self.assertEqual((self.d/'spec/command').read_text(),'echo test');self.assertNotIn('<script>',report(self.project,paper_only=True));self.assertIn('git&#95;dirty',report(self.project,paper_only=True));self.assertTrue(data['paper_result'])
 def test_artifact_reference_and_remove(self):
  p=self.root/'figure.dat';p.write_text('result');data=update(self.project,'100','artifact','figure.dat');self.assertEqual(data['artifacts'][0]['path'],'figure.dat');update(self.project,'100','remove-artifact','figure.dat');self.assertTrue(p.exists());self.assertEqual(load(self.project,select_run(self.project,'100'))['artifacts'],[])
  with self.assertRaises(ProjectError):update(self.project,'100','artifact','/etc/passwd')
 def test_filter_and_validation(self):
  self.assertIn('No matching runs',report(self.project,paper_only=True));self.assertIn('## test',report(self.project,['100']))
  with self.assertRaises(ProjectError):update(self.project,'100','note','')
  with self.assertRaises(ProjectError):update(self.project,'999','add-tag','valid')
  with self.assertRaises(ProjectError):update(self.project,'100','add-tag','not a tag')
  with self.assertRaises(ProjectError):report(self.project,['100','run-a'])
if __name__=='__main__':unittest.main(verbosity=2)
