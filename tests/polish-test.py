import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'lib/project'))
from polish import LocationHistory,clipboard_sequence
from tui import search_preview
from model import ProjectError
class PolishTests(unittest.TestCase):
 def test_history(self):
  h=LocationHistory(3)
  for n in 'abcd':h.visit(n)
  self.assertEqual(h.items,list('bcd'));self.assertEqual(h.move(-1),'c');h.visit('c');self.assertEqual(h.move(1),'d');h.move(-1);h.visit('x');self.assertIsNone(h.move(1))
 def test_clipboard(self):
  self.assertEqual(clipboard_sequence('hello'),'\x1b]52;c;aGVsbG8=\x07')
  with self.assertRaises(ProjectError):clipboard_sequence('a'*8193)
 def test_incremental(self):
  fn=search_preview([{'name':'alpha','state':'FAILED'},{'name':'beta','state':'COMPLETED'}]);self.assertEqual(fn('alp',2),['alpha']);self.assertEqual(fn('state:failed',2),['alpha']);self.assertEqual(fn('',1),['alpha'])
if __name__=='__main__':unittest.main(verbosity=2)
