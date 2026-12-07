import os,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'lib/project'))
from interactions import *
class InteractionsTests(unittest.TestCase):
 def test_keymap_validation(self):
  self.assertEqual(validate_keymap(DEFAULT_KEYS),DEFAULT_KEYS)
  for bad in ({'h':'submit_all'},{'s':'submit_all','ss':'submit_selected'},{'zz':'invalid'},{'abc':'refresh'}):
   with self.assertRaises(ProjectError):validate_keymap(bad)
 def test_visual_range(self):
  rows=[{'name':n} for n in 'abcd'];self.assertEqual(range_marks(rows,1,3,{'a'}),set('abcd'));self.assertEqual(range_marks(rows,3,1,set('abcd'),True),{'a'})
 def test_navigation_bookmarks(self):
  with tempfile.TemporaryDirectory() as t:
   old=dict(os.environ)
   try:
    os.environ.update(SLURM_TUI_STATE_DIR=t+'/state',SLURM_TUI_CONFIG_DIR=t+'/config')
    save_navigation(['/one','/two'],{'/one':{'name':'alpha','run':'run-old'}},'/two');self.assertEqual(load_navigation()['tabs'],['/one','/two'])
    add_bookmark('test','/one','alpha');self.assertEqual(bookmarks()['test'],['/one','alpha'])
    p=Path(t)/'config/keymap.toml';p.write_text('[keys]\n"ss" = "submit_selected"\n');self.assertEqual(keymap(),{'ss':'submit_selected'})
   finally:os.environ.clear();os.environ.update(old)
if __name__=='__main__':unittest.main(verbosity=2)
