"""Configuration, typed fields, bounded incremental logs, audited time changes."""
import json,os,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'lib/project'))
from model import Project,ProjectError
from explorer import save_preferences,LogTail
from config import load_config,save_manager,theme,config_path
from typed_editor import parse_field,list_directory
from jobtime import inspect_limit,extend,proposed_limit
class BetaTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
  e=patch.dict(os.environ,{'SLURM_TUI_STATE_DIR':str(self.root/'state'),'SLURM_TUI_CONFIG_DIR':str(self.root/'config')});e.start();self.addCleanup(e.stop)
  p=self.root/'experiments.toml';p.write_text('schema_version=1\n[experiments.alpha]\ncommand="true"\n');self.project=Project.load(p)
  self.run=self.root/'state/jobs/run-test';(self.run/'spec').mkdir(parents=True)
  for k,v in {'project_root':str(self.root),'project_experiment':'alpha','job_id':'123','status.tsv':'RUNNING\t-\t-\t00:10:00\t-','submitted':'2026-12-07'}.items():(self.run/k).write_text(v+'\n')
  (self.run/'spec/time').write_text('01:00:00\n')
 def test_config_migration_and_theme(self):
  save_preferences({'ratio':[2,3,5],'color':False});data=load_config(True);self.assertEqual(data['manager']['ratio'],[2,3,5]);self.assertFalse(data['manager']['color']);self.assertTrue(config_path().exists());self.assertTrue(config_path().with_name('workspace-ui.json').exists())
  save_manager({'ratio':[1,4,5]});self.assertEqual(load_config()['manager']['ratio'],[1,4,5]);config_path().with_name('theme.toml').write_text('[status]\nrunning="blue"\n');self.assertEqual(theme()['running'],'blue')
  config_path().write_text('[manager]\nratio=[0,3,4]\n');self.assertRaises(ProjectError,load_config)
 def test_field_validation(self):
  self.assertEqual(parse_field('cpus','8'),8);self.assertEqual(parse_field('memory','32G'),'32G');self.assertEqual(parse_field('time','1-00:00:00'),'1-00:00:00');self.assertEqual(parse_field('depends_on','a, b, a'),['a','b']);self.assertFalse(parse_field('progress','false'))
  for field,value in [('cpus','0'),('memory','0G'),('time','00:00:00'),('time','00:99:00'),('gpus','bad'),('progress','yes')]:self.assertRaises(ProjectError,parse_field,field,value)
 def test_file_picker_bounded(self):
  (self.root/'dir space').mkdir();(self.root/'script.py').write_text('print(1)');self.assertIn('dir space/',[r[0] for r in list_directory(self.root)[0]]);self.assertIn('script.py',[r[0] for r in list_directory(self.root,True)[0]]);self.assertTrue(list_directory(self.root,True,1)[1])
 def test_incremental_log_and_rotation(self):
  p=self.root/'log';p.write_bytes(b'abcdef\n');reader=LogTail(p,8);self.assertEqual(reader.read()[0],['abcdef']);
  with p.open('ab') as f:f.write(b'xyz\n')
  self.assertEqual(reader.read()[0],['def','xyz']);p.rename(self.root/'old');p.write_text('new\n');self.assertEqual(reader.read()[0],['new']);p.write_text('x');self.assertEqual(reader.read()[0],['x']);fifo=self.root/'fifo';os.mkfifo(fifo);self.assertRaises(ProjectError,LogTail(fifo).read)
 def control(self,*args):
  if args[:3]==('-o','show','job'):return f'JobId=123 UserId={self.user}(1) JobState=RUNNING Partition=test TimeLimit={self.limit}'
  if args[:3]==('-o','show','partition'):return 'PartitionName=test MaxTime=02:00:00'
  if args[0]=='update':self.mutations.append(args);self.limit='01:30:00';return ''
  raise AssertionError(args)
 def fixture(self):
  import subprocess
  self.user=subprocess.check_output(['id','-un'],text=True).strip();self.limit='01:00:00';self.mutations=[];p=patch('jobtime.live_queue',return_value={'123':['123','alpha','RUNNING','00:10:00','test','node','start']});p.start();self.addCleanup(p.stop)
 def test_time_verified_and_original_spec_unchanged(self):
  self.fixture()
  with patch('jobtime.control',side_effect=self.control):
   info=inspect_limit(self.project,'123');self.assertEqual(proposed_limit(info,30),5400);self.assertRaises(ProjectError,proposed_limit,info,61);self.assertIn('Verified',extend(self.project,info,30))
  self.assertEqual(self.mutations,[('update','JobId=123','TimeLimit=90')]);self.assertEqual((self.run/'spec/time').read_text(),'01:00:00\n');self.assertEqual(json.loads(next((self.run/'time_requests').glob('*.json')).read_text())['result'],'VERIFIED')
 def test_time_stale_refuses(self):
  self.fixture()
  with patch('jobtime.control',side_effect=self.control):
   info=inspect_limit(self.project,'123');self.limit='01:10:00';self.assertRaises(ProjectError,extend,self.project,info,30)
  self.assertEqual(self.mutations,[]);self.assertFalse((self.run/'time_requests').exists())
 def test_denial_is_audited_no_retry(self):
  self.fixture()
  def deny(*args):
   if args[0]=='update':self.mutations.append(args);raise ProjectError('Access denied')
   return self.control(*args)
  with patch('jobtime.control',side_effect=deny):info=inspect_limit(self.project,'123');self.assertRaises(ProjectError,extend,self.project,info,30)
  self.assertEqual(len(self.mutations),1);self.assertEqual(json.loads(next((self.run/'time_requests').glob('*.json')).read_text())['result'],'UNCONFIRMED')
if __name__=='__main__':unittest.main(verbosity=2)
