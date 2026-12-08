"""Rebuildable, session-local display index. Never used to authorize mutations.

Writers atomically replace mutable top-level metadata files, changing the run
folder's mtime/ctime. Full refresh also notices external in-place modifications.
No database, migration, additional package, or network-filesystem locks.
"""
from collections import defaultdict
from pathlib import Path
import os
import json
import re
import time
from model import state_dir, read, read_record, record_order, status_rows, cached_queue, atomic_json

ACTIVE={'RUNNING','PENDING','SUBMITTED','CONFIGURING','COMPLETING'}

class RunIndex:
    def __init__(self, directory, items, queue, scanned, loaded):
        self.directory=directory; self.items=items; self.queue=queue;self.ready=True
        self.scanned=scanned; self.loaded=loaded; self.by_root=defaultdict(list)
        self.latest={}; self._rows={}; self._summaries_key=None; self._summaries=[]
        for _,root,row in items.values():
            if row is not None:self.by_root[root].append(row)
        for root,rows in self.by_root.items():
            rows.sort(key=record_order,reverse=True)
            latest={}
            for r in rows:latest.setdefault(r['name'],r['state'])
            self.latest[root]=latest

    @classmethod
    def empty(cls):
        result=cls(state_dir()/'jobs',{}, {},0,0);result.ready=False;return result

    @staticmethod
    def signature(stat):
        return (stat.st_dev,stat.st_ino,stat.st_mtime_ns,stat.st_ctime_ns)

    @classmethod
    def build(cls, previous=None, force=False):
        directory=state_dir()/'jobs'; old=previous.items if previous and previous.directory==directory and not force else {}
        items={};scanned=loaded=0
        try: iterator=os.scandir(directory)
        except FileNotFoundError:return cls(directory,{},cached_queue(),0,0)
        with iterator:
            for e in iterator:
                if not e.name.startswith('run-') or not e.is_dir(follow_symlinks=False):continue
                scanned+=1;d=Path(e.path)
                try:
                    sig=cls.signature(e.stat(follow_symlinks=False)); cached=old.get(e.name)
                    if cached and cached[0]==sig:
                        items[e.name]=cached;continue
                    root=read(d/'project_root'); row=read_record(d) if root else None;loaded+=1
                    # A concurrent atomic write or unfinished submission must be read again next pass.
                    end=cls.signature(d.stat())
                    items[e.name]=(sig if sig==end and ((row is None and (d/'job_id').is_file()) or (row and row['id'] and row['state'] not in {'SUBMITTING','SUBMISSION_UNCERTAIN','INCOMPLETE'})) else None,root,row)
                except FileNotFoundError:continue
                except (OSError,ValueError):
                    # Do not silently replace prior evidence with an empty record.
                    if e.name in old:
                        _,root,row=old[e.name];items[e.name]=(None,root,row)
                    else:raise
        return cls(directory,items,cached_queue(),scanned,loaded)

    @staticmethod
    def cache_path():
        return state_dir()/'cache/run-index-v1.json'

    @classmethod
    def load(cls):
        """A cached display snapshot, never evidence for a scheduler decision."""
        directory=state_dir()/'jobs'
        try:
            with cls.cache_path().open('rb') as f: raw=f.read(64*1024*1024+1)
            if len(raw)>64*1024*1024:return None
            data=json.loads(raw)
            if data['version']!=1 or data['directory']!=str(directory):return None
            items={}
            fields={'record','name','id','campaign','hash','state','start','end','elapsed','exit','dependency','prerequisites','submitted','requeue','source','observed'}
            for name,entry in data['items'].items():
                sig,root,row=entry
                if not re.fullmatch(r'run-[A-Za-z0-9_.-]+',name):return None
                if not isinstance(root,str) or (root and not Path(root).is_absolute()):return None
                if sig is not None and (not isinstance(sig,list) or len(sig)!=4 or any(type(v) is not int for v in sig)):return None
                if row is not None:
                    if not isinstance(row,dict) or set(row)!=fields|{'receipt','archive'} or row['record']!=name or not root:return None
                    if any(not isinstance(row[k],str) for k in fields):return None
                    receipt=row['receipt'];archive=row['archive']
                    if receipt is not None and (not isinstance(receipt,dict) or set(receipt)!={'phase','restart','start','end','exit'} or type(receipt['restart']) is not int or any(not isinstance(receipt[k],str) for k in ('phase','start','end','exit'))):return None
                    if archive is not None and (not isinstance(archive,dict) or not isinstance(archive.get('reason'),str)):return None
                    row={**row,'path':directory/name}
                items[name]=(tuple(sig) if sig is not None else None,root,row)
            return cls(directory,items,cached_queue(),0,0)
        except (OSError,ValueError,KeyError,TypeError,AttributeError,RecursionError):return None

    def save(self):
        # Cache failures must not affect the application or its authoritative records.
        try:
            data={'version':1,'directory':str(self.directory),'items':{name:[sig,root,{k:v for k,v in row.items() if k!='path'} if row is not None else None] for name,(sig,root,row) in self.items.items()}}
            atomic_json(self.cache_path(),data)
        except (OSError,ValueError):pass

    @classmethod
    def refresh(cls, previous=None, force=False):
        index=cls.build(previous,force)
        # Do not rewrite a large snapshot on every running-job update.
        try: due=time.time()-cls.cache_path().stat().st_mtime>=300
        except OSError: due=True
        if force or previous is None or (due and (index.loaded or len(index.items)!=len(previous.items))):index.save()
        return index

    def rows(self, project):
        key=(str(project.root),project.config_hash)
        if key not in self._rows:
            rows=status_rows(project,self.by_root.get(key[0],[]),self.queue)
            if not self.ready:
                for row in rows:row['state']=row['display_state']='LOADING_INDEX'
            self._rows[key]=rows
        return self._rows[key]

    def summaries(self, catalog):
        # The catalog changes only after explicit registry operations.
        key=tuple((str(e['root']),e['name'],e['error'],e['project'].config_hash if e['project'] else '') for e in catalog)
        if key!=self._summaries_key:
            result=[]
            for e in catalog:
                p=e['project'];states=self.latest.get(str(e['root']),{})
                result.append({**e,'total':len(p.experiments) if p else 0,
                               'completed':sum(states.get(n)=='COMPLETED' for n in p.experiments) if p else 0,
                               'running':sum(states.get(n) in ACTIVE for n in p.experiments) if p else 0})
            self._summaries_key=key;self._summaries=result
        return self._summaries
