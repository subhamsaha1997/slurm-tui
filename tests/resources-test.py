import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'lib/project'))
from resources import parse_accounting,parse_live,cpu_seconds,memory_bytes
from model import ProjectError
class ResourceTests(unittest.TestCase):
 def test_accounting(self):
  raw='123|COMPLETED|4|120|04:00| |4Gn|10|\n123.batch|COMPLETED|4|120|03:00|1G|||gres/gpuutil=80\n123.0|COMPLETED|4|120|01:00|512M|||\n123.extern|COMPLETED|4|120|00:00|9G|||\n1234.batch|COMPLETED|4|120|04:00|9G|||'
  x=parse_accounting('123',raw);self.assertEqual(x['cpu_efficiency_percent'],50);self.assertEqual(x['wall_time_percent'],20);self.assertEqual(x['peak_step_task_rss_bytes'],1024**3);self.assertEqual(len(x['steps']),2);self.assertEqual(len(x['gpu_evidence']),1)
 def test_unknown_duplicate(self):
  raw='123|FAILED|4|120|||||' ;x=parse_accounting('123',raw);self.assertIsNone(x['cpu_efficiency_percent']);self.assertIsNone(x['peak_step_task_rss_bytes']);self.assertIsNone(x['wall_time_percent'])
  with self.assertRaises(ProjectError):parse_accounting('123',raw+'\n'+raw)
 def test_live(self):
  x=parse_live('123','123.batch|250M|00:02|1|\n124.batch|9G|00:02|1|');self.assertEqual(x['peak_step_task_rss_bytes'],250*1024**2);self.assertNotIn('cpu_efficiency_percent',x)
 def test_units(self):
  self.assertAlmostEqual(cpu_seconds('00:01.250'),1.25);self.assertEqual(memory_bytes('1.5G'),int(1.5*1024**3));self.assertIsNone(memory_bytes('unknown'));self.assertIsNone(cpu_seconds('bad'))
if __name__=='__main__':unittest.main(verbosity=2)
