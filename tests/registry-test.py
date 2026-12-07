"""Registry CLI tests; no scheduler commands are needed."""
import json, os, subprocess, tempfile, unittest
from pathlib import Path
APP=Path(__file__).resolve().parents[1]/'bin/slurm-tui'
class RegistryTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup); self.root=Path(temp.name)
        self.state=self.root/'state'; self.env=dict(os.environ,SLURM_TUI_STATE_DIR=str(self.state),SLURM_TUI_CONFIG_DIR=str(self.root/'config'))
        self.env.pop('SLURM_TUI_PROJECT_PYTHON',None)
        self.a=self.root/'project A'; self.a.mkdir(); self.b=self.root/'B'; self.b.mkdir()
        for p in (self.a,self.b):
            (p/'experiments.toml').write_text('schema_version=1\n[project]\nname="same name"\n[experiments.alpha]\ncommand="echo hello"\n')
    def call(self,*args,ok=True,cwd=None):
        p=subprocess.run([str(APP),'project',*args],env=self.env,cwd=cwd or self.root,text=True,capture_output=True)
        self.assertEqual(p.returncode==0,ok,(args,p.stdout,p.stderr));return p.stdout
    def test_canonical_registration_and_duplicate_names(self):
        link=self.root/'alias'; link.symlink_to(self.a,target_is_directory=True)
        self.call('register',str(link)); self.call('register',str(self.a/'experiments.toml')); self.call('register',str(self.b))
        rows=self.call('projects'); self.assertEqual(rows.count('same name'),2); self.assertEqual(len(list((self.state/'registry').glob('*.json'))),2)
        self.assertIn(str(self.a),rows);self.assertNotIn(str(link),rows)
    def test_missing_or_invalid_configuration_kept(self):
        self.call('register',str(self.a));(self.a/'experiments.toml').unlink()
        self.assertIn(str(self.a),self.call('projects'));self.assertNotIn('available',self.call('projects'))
        self.call('register',str(self.a),ok=False);self.call('register',str(self.b));(self.b/'experiments.toml').write_text('bad=')
        self.assertIn(str(self.b),self.call('projects'))
    def test_import_and_unregister_preserve_records(self):
        d=self.state/'jobs/run-example';d.mkdir(parents=True);(d/'project_root').write_text(str(self.a));(d/'project_experiment').write_text('alpha');(d/'status.tsv').write_text('COMPLETED\t-\t-\t-\t0:0');(d/'job_id').write_text('10')
        self.call('import-history');self.assertIn('1/1',self.call('projects'));self.call('unregister',str(self.a),ok=False)
        self.call('unregister',str(self.a),'--yes');self.assertTrue(d.is_dir());self.assertNotIn(str(self.a),self.call('projects'))
    def test_init_registers_and_corrupt_entry_repair(self):
        new=self.root/'new';new.mkdir();self.call('init',cwd=new);self.assertIn(str(new),self.call('projects'))
        path=next((self.state/'registry').glob('*.json'));path.write_text('broken');self.call('register',str(new));self.assertIn(str(new),self.call('projects'))
if __name__=='__main__':unittest.main(verbosity=2)
