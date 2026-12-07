#!/usr/bin/env python3
"""Explorer model tests. No Slurm commands are invoked."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'lib/project'))
from explorer import candidate, save_definition, visible, matches, preferences, save_preferences, log_window
from model import Project, ProjectError

class ExplorerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name); self.path=self.root/'experiments.toml'
        self.path.write_text('schema_version=1\n# preserve this\n[defaults]\ncpus=2\n[experiments.alpha]\ncommand="echo alpha"\n[experiments.beta]\ncommand="echo beta"\ndepends_on=["alpha"]\n')
        self.project=Project.load(self.path)
        self.env=patch.dict(os.environ,{'SLURM_TUI_STATE_DIR':str(self.root/'state'),'SLURM_TUI_CONFIG_DIR':str(self.root/'config')});self.env.start();self.addCleanup(self.env.stop)
    def test_filter_natural_sort(self):
        rows=[{'id':'20','state':'FAILED'},{'id':'3','state':'FAILED'},{'id':'4','state':'RUNNING'}]
        self.assertEqual([x['id'] for x in visible(rows,'state:failed','name')],['3','20'])
        self.assertEqual([x['id'] for x in visible(rows,'state:failed','name',True)],['20','3'])
        self.assertEqual(len(rows),3);self.assertFalse(matches(rows[0],'state:running'))
        self.assertTrue(matches({'name':'alpha','display_state':'BLOCKED (PENDING)'},'state:blocked alpha'))
    def test_edit_and_create_preserve_other_tables(self):
        new=candidate(self.project,'alpha',{'command':'echo "unicode \u03b1"','cpus':4})
        self.assertEqual(new.experiments['beta'],self.project.experiments['beta']);self.assertEqual(new.defaults,self.project.defaults)
        self.assertIn('# preserve this',new.raw);self.assertEqual(self.path.read_text(),self.project.raw)
        self.path.chmod(0o640);save_definition(self.project,new);self.assertEqual(self.path.stat().st_mode & 0o777,0o640)
        added=candidate(new,'new.one',{'command':'true','depends_on':['beta']},True);save_definition(new,added)
        self.assertEqual(Project.load(self.path).experiments['new.one']['depends_on'],['beta'])
    def test_invalid_edit_never_writes(self):
        for data in ({'depends_on':['beta']},{'cpus':0},{'depends_on':['missing']}):
            with self.assertRaises(ProjectError):candidate(self.project,'alpha',data)
        with self.assertRaises(ProjectError):candidate(self.project,'alpha',{},True)
        self.assertEqual(self.path.read_text(),self.project.raw)
    def test_stale_edit_never_overwrites(self):
        new=candidate(self.project,'alpha',{'command':'true'});self.path.write_text(self.project.raw+'# external edit\n')
        with self.assertRaises(ProjectError):save_definition(self.project,new)
        self.assertTrue(self.path.read_text().endswith('# external edit\n'))
    def test_unusual_table_refused(self):
        self.path.write_text('schema_version=1\n[experiments]\nalpha={command="true"}\n')
        with self.assertRaises(ProjectError):candidate(Project.load(self.path),'alpha',{'command':'false'})
    def test_config_validation(self):
        prefs=preferences();prefs['ratio']=[2,3,5];prefs['run_columns']=['state','exit'];prefs['color']=False;save_preferences(prefs)
        self.assertEqual(preferences(),prefs)
        save_preferences({'ratio':[0,3,5],'run_columns':['invalid'],'color':'no'});self.assertEqual(preferences()['ratio'],[1,3,4]);self.assertTrue(preferences()['color'])
    def test_bounded_log_tail(self):
        log=self.root/'log';log.write_bytes(b'x'*100000+b'\nEND\n');lines,start,size=log_window(log)
        self.assertEqual(size-start,65536);self.assertEqual(lines[-1],'END');log.write_text('ROTATED\n');self.assertEqual(log_window(log)[0],['ROTATED'])

if __name__=='__main__': unittest.main(verbosity=2)
