"""Coalesced session-local preview worker and conservative wall-time display."""
from concurrent.futures import ThreadPoolExecutor
from collections import OrderedDict
import re

from model import progress_for, read, state_dir


def seconds(value):
    """Slurm elapsed / time-limit output: MM:SS, HH:MM:SS, D-HH:MM:SS."""
    if not isinstance(value,str) or not re.fullmatch(r'(?:[0-9]{1,8}-)?[0-9]{1,8}(?::[0-9]{2}){1,2}',value): return None
    days,sep,clock=value.partition('-')
    if not sep: days='0';clock=value
    parts=list(map(int,clock.split(':')))
    if any(v>=60 for v in parts[-2:]) and len(parts)==3:return None
    if parts[-1]>=60 or (sep and (len(parts)!=3 or parts[0]>=24)):return None
    return int(days)*86400+sum(v*60**i for i,v in enumerate(reversed(parts)))


def duration(value):
    days,rest=divmod(value,86400);hours,rest=divmod(rest,3600);minutes,secs=divmod(rest,60)
    return (f'{days}-' if days else '')+f'{hours:02}:{minutes:02}:{secs:02}'


def time_lines(run, requested, queue_row=None, observed=''):
    """Never infer an authoritative deadline from the original request."""
    result=['Elapsed: '+(run['elapsed'] or '-')+' | Exit: '+run['exit']]
    if requested: result+=['Requested wall time: '+requested]
    # The queue observation must refer to the same job and state. It is not a live clock.
    if run['state'] in {'RUNNING','PENDING','SUSPENDED','CONFIGURING','COMPLETING'}:
        if run.get('source')=='squeue' and queue_row and len(queue_row)==9 and queue_row[0]==run['id'] and queue_row[2]==run['state'] and queue_row[3]==run['elapsed']:
            limit,left=queue_row[7:9]
            result+=['Scheduler limit: '+limit,'Remaining (queue): '+left]
            remain=seconds(left)
            if run['state']=='RUNNING' and remain is not None and remain<=300:
                result+=['WARNING: <= 5 minutes remaining at last observation']
            if observed: result+=['Queue observed: '+observed]
        elif run['state']=='RUNNING':
            total,elapsed=seconds(requested),seconds(run['elapsed'])
            if total is not None and elapsed is not None:
                result+=['Remaining (request estimate): '+duration(max(0,total-elapsed)), 'Current scheduler limit unknown.']
            else: result+=['Remaining: unknown']
    return result


def load_preview(run):
    if not run:return {}
    p=run['path']/'spec'; fields={k:read(p/k) for k in ('command','cpus','memory','time')}
    # Read the cached queue only; never call Slurm during navigation.
    cache=state_dir()/'cache'; row=None
    for line in read(cache/'queue').splitlines():
        parts=line.split('|')
        if len(parts)==9 and parts[0]==run['id']:
            if row is not None:row=None;break
            row=parts
    return {'spec':fields,'progress':progress_for(run),'time':time_lines(run,fields['time'],row,read(cache/'queue.time'))}


class PreviewWorker:
    """One in-flight task, one latest desired key; stale results never render."""
    def __init__(self,loader=load_preview):
        self.loader=loader;self.pool=ThreadPoolExecutor(max_workers=1);self.future=None;self.inflight=None
        self.wanted=None;self.arg=None;self.ready=None;self.value={};self.error='';self.cache=OrderedDict()
    def request(self,key,arg):
        if key==self.wanted:return
        self.wanted=key;self.arg=arg;self.ready=None;self.value={};self.error=''
        if key in self.cache:
            self.value=self.cache[key];self.cache.move_to_end(key);self.ready=key
        self._start()
    def _start(self):
        if self.future is None and self.wanted is not None and self.ready!=self.wanted:
            self.inflight=self.wanted;self.future=self.pool.submit(self.loader,self.arg)
    def poll(self):
        if self.future is None or not self.future.done():return False
        key=self.inflight;future=self.future;self.future=None;self.inflight=None
        changed=key==self.wanted
        if changed:
            try:
                self.value=future.result();self.error=''
                self.cache[key]=self.value;self.cache.move_to_end(key)
                while len(self.cache)>32:self.cache.popitem(last=False)
            except Exception as exc:self.value={};self.error=str(exc)
            self.ready=key
        self._start()
        return changed
    def close(self):
        self.pool.shutdown(wait=False,cancel_futures=True)
