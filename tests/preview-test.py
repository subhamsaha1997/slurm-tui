#!/usr/bin/env python3
"""Shared renderer, coalescing and elapsed/remaining display unit tests."""
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'lib/project'))
from preview import PreviewWorker, duration, seconds, time_lines, load_preview
from surface import Surface, put
from model import cached_queue, blocked_jobs

class FakeScreen:
    def __init__(self,h,w):self.h=h;self.w=w;self.calls=[]
    def getmaxyx(self):return self.h,self.w
    def addstr(self,y,x,text,attr):self.calls.append((y,x,text,attr))

class PreviewTests(unittest.TestCase):
    def run_record(self,state='RUNNING'):
        return {'state':state,'id':'101','elapsed':'00:55:00','exit':'-','source':'squeue'}
    def test_duration(self):
        self.assertEqual(seconds('0:06'),6); self.assertEqual(seconds('1-02:03:04'),93784)
        self.assertEqual(seconds('00:55:00'),3300);self.assertEqual(duration(93784),'1-02:03:04')
        for bad in ('UNLIMITED','NOT_SET','-', '0:99','1-24:00:00','1-00:61:00','-1:00:00'):
            self.assertIsNone(seconds(bad),bad)
    def test_remaining_matches_queue_not_submission_spec(self):
        row=['101','test','RUNNING','00:55:00','normal','node','start','02:00:00','01:05:00']
        lines=time_lines(self.run_record(),'01:00:00',row,'2026-12-07T06:00:00')
        self.assertIn('Scheduler limit: 02:00:00',lines); self.assertIn('Remaining (queue): 01:05:00',lines)
        self.assertFalse(any('WARNING' in l for l in lines))
        row[-1]='00:05:00'; self.assertTrue(any('WARNING' in l for l in time_lines(self.run_record(),'01:00:00',row)))
    def test_stale_or_missing_queue_is_only_estimate(self):
        row=['102','test','RUNNING','00:55:00','normal','node','start','02:00:00','00:05:00']
        lines=time_lines(self.run_record(),'01:00:00',row)
        self.assertIn('Remaining (request estimate): 00:05:00',lines)
        self.assertFalse(any('WARNING' in l for l in lines))
        self.assertFalse(any('Remaining' in l for l in time_lines(self.run_record('COMPLETED'),'01:00:00',row)))
    def test_queue_backwards_compatible(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'SLURM_TUI_STATE_DIR':tmp}):
            cache=Path(tmp)/'cache';cache.mkdir();(cache/'queue').write_text('101|name|PENDING|0:00|p|DependencyNeverSatisfied|N/A|1:00:00|1:00:00\n102|name|RUNNING|1:00|p|node|start\n')
            queue=cached_queue();self.assertEqual(set(queue),{'101','102'})
            self.assertEqual(blocked_jobs([{'id':'101','state':'PENDING','dependency':''}],queue),{'101':['scheduler: DependencyNeverSatisfied']})
    def test_worker_coalesces_without_stale_result(self):
        started=threading.Event();release=threading.Event();calls=[]
        def slow(value):
            calls.append(value)
            if value=='A':started.set();release.wait(2)
            return {'value':value}
        w=PreviewWorker(slow)
        try:
            w.request('A','A');self.assertTrue(started.wait(1))
            w.request('B','B');w.request('C','C');self.assertEqual(w.value,{})
            self.assertEqual(calls,['A']);release.set()
            deadline=time.monotonic()+2
            while w.ready!='C' and time.monotonic()<deadline:w.poll();time.sleep(.005)
            self.assertEqual(w.value,{'value':'C'});self.assertEqual(calls,['A','C'])
            w.request(None,None);w.request('C','C');self.assertEqual(w.value,{'value':'C'});self.assertIsNone(w.future)
        finally:release.set();w.close()
    def test_worker_drops_selection_when_empty(self):
        release=threading.Event();w=PreviewWorker(lambda _: (release.wait(1),{'old':True})[1])
        try:
            w.request('old',None);w.request(None,None);release.set();deadline=time.monotonic()+1
            while w.future and time.monotonic()<deadline:w.poll();time.sleep(.005)
            self.assertEqual(w.value,{});self.assertIsNone(w.ready)
        finally:release.set();w.close()
    def test_layout_width_and_safe_unicode(self):
        for width,n in [(75,1),(76,2),(100,3),(140,3)]:
            s=Surface(FakeScreen(25,width)); regions=[r for r in (s.parent,s.current,s.preview) if r]
            self.assertEqual(len(regions),n);self.assertTrue(all(r.x+r.width<=width for r in regions))
        screen=FakeScreen(25,80);put(screen,0,0,'界界界abc',width=5)
        self.assertEqual(screen.calls[0][2],'界界');put(screen,1,0,'a\x1bb',width=10);self.assertEqual(screen.calls[1][2],'a b')

if __name__=='__main__':unittest.main(verbosity=2)
