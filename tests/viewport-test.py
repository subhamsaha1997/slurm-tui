"""Viewport cost is independent of total history size after data is loaded."""
import sys,time,statistics,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'lib/project'))
from surface import Surface,LazyLabels
class Screen:
 def getmaxyx(self):return 28,150
 def addstr(self,*args):pass
class ViewportTests(unittest.TestCase):
 def test_large_history_formats_only_visible_rows(self):
  calls=[];rows=list(range(100000));labels=LazyLabels(rows,lambda n:(calls.append(n) or str(n),''));frame=Surface(Screen());frame.list(frame.current,'Runs',labels,90000,True)
  self.assertLessEqual(len(calls),frame.page);self.assertIn(90000,calls);self.assertEqual(len(labels),100000)
 def test_slice_bounded(self):
  calls=[];labels=LazyLabels(range(100000),lambda n:calls.append(n) or str(n));self.assertEqual(labels[10:13],['10','11','12']);self.assertEqual(calls,[10,11,12])
 def test_viewport_benchmark(self):
  frame=Surface(Screen());labels=LazyLabels(range(100000),lambda n:(f'{n} RUNNING 00:05:00','RUNNING'));samples=[]
  for i in range(300):
   start=time.perf_counter_ns();frame.list(frame.current,'History',labels,50000+i,True);samples.append((time.perf_counter_ns()-start)/1e6)
  p95=sorted(samples)[int(len(samples)*.95)-1];print(f'Synthetic viewport (100000 items, 300 draws): median={statistics.median(samples):.3f}ms p95={p95:.3f}ms',flush=True)
  # Loose CI threshold: benchmark is a local renderer measurement, not network or scheduler latency.
  self.assertLess(statistics.median(samples),30)
if __name__=='__main__':unittest.main(verbosity=2)
