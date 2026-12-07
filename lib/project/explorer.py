"""Local explorer presentation, bounded logs, and safe TOML definition edits."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat
import tempfile
import tomllib

from model import Project, ProjectError, NAME, KEYS, require, project_lock, atomic_json

DEFAULT_UI = {'ratio': [1, 3, 4], 'experiment_columns': ['state', 'runs'],
              'run_columns': ['state', 'elapsed'], 'color': True}
COLUMNS = {'experiment_columns': {'state', 'runs', 'job', 'elapsed'},
           'run_columns': {'state', 'elapsed', 'submitted', 'source', 'exit'}}


def ui_path():
    return Path(os.environ.get('SLURM_TUI_CONFIG_DIR') or Path(os.environ.get('XDG_CONFIG_HOME') or Path.home()/'.config')/'slurm-tui')/'workspace-ui.json'


def preferences():
    result = dict(DEFAULT_UI)
    try:
        data = json.loads(ui_path().read_text(encoding='utf-8'))
        if not isinstance(data, dict): return result
        ratio = data.get('ratio')
        if isinstance(ratio, list) and len(ratio)==3 and all(type(x) is int and 1<=x<=12 for x in ratio): result['ratio']=ratio
        for key, allowed in COLUMNS.items():
            values=data.get(key)
            if isinstance(values,list) and all(isinstance(x,str) and x in allowed for x in values) and len(set(values))==len(values): result[key]=values
        if type(data.get('color')) is bool: result['color']=data['color']
    except (OSError,ValueError): pass
    return result


def save_preferences(prefs):
    atomic_json(ui_path(),prefs)


def natural(value):
    return tuple((1,int(part)) if part.isascii() and part.isdigit() else (0,part.casefold()) for part in re.split(r'([0-9]+)',str(value)))


def matches(item, query):
    if not query.strip(): return True
    state=str(item.get('display_state',item.get('state',''))).casefold()
    if 'project' in item:
        state='unavailable' if item.get('error') else 'active' if item.get('running') else 'completed' if item.get('total') and item.get('completed')==item.get('total') else 'idle'
    text=' '.join(str(item.get(k,'')) for k in ('name','id','record','root','submitted','display_state','state')).casefold()+' '+state
    for word in query.casefold().split():
        if word.startswith('state:'):
            if word[6:] not in state: return False
        elif word not in text: return False
    return True


def visible(items, query='', sort='default', reverse=False):
    result=[item for item in items if matches(item,query)]
    def key(item):
        latest=item.get('latest') or item
        if sort=='name': return natural(item.get('name') or item.get('id') or item.get('record',''))
        if sort=='state': return (str(item.get('display_state',item.get('state',''))),str(item.get('name',item.get('id','')))) if 'project' not in item else (bool(item.get('error')),item.get('running',0),item.get('completed',0))
        if sort=='time': return (latest.get('submitted',''),str(latest.get('record','')))
        return 0
    if sort!='default': result.sort(key=key,reverse=reverse)
    elif reverse: result.reverse()
    return result


class LogTail:
    """Bounded incremental reader, with rotation/truncation detection."""
    def __init__(self,path,limit=65536):
        self.path=Path(path);self.limit=limit;self.identity=None;self.size=0;self.raw=b'';self.mtime=None
    def read(self):
        fd=os.open(self.path,os.O_RDONLY|os.O_NONBLOCK)
        with os.fdopen(fd,'rb') as f:
            st=os.fstat(f.fileno());require(stat.S_ISREG(st.st_mode),'Log is not a regular file')
            identity=(st.st_dev,st.st_ino);size=st.st_size
            if identity!=self.identity or size<self.size or (size==self.size and st.st_mtime_ns!=self.mtime) or size-self.size>=self.limit:
                f.seek(max(0,size-self.limit));self.raw=f.read(self.limit)
            elif size>self.size:
                f.seek(self.size);self.raw=(self.raw+f.read(min(size-self.size,self.limit)))[-self.limit:]
            self.identity=identity;self.size=size;self.mtime=st.st_mtime_ns
        return self.raw.decode('utf-8',errors='replace').splitlines(),max(0,self.size-len(self.raw)),self.size


def log_window(path,limit=65536):
    return LogTail(path,limit).read()


def literal(value):
    if isinstance(value,str): return json.dumps(value,ensure_ascii=False)
    if type(value) is bool: return str(value).lower()
    if type(value) is int: return str(value)
    if isinstance(value,list): return '['+', '.join(literal(v) for v in value)+']'
    raise ProjectError('Unsupported field type')


def candidate(project,name,values,create=False):
    """Replace only a conventional experiment table; validate full semantic diff."""
    require(NAME.fullmatch(name) is not None,'Invalid experiment name')
    require((name not in project.experiments) if create else (name in project.experiments),'Experiment already exists or is missing')
    require(set(values)<=KEYS|{'depends_on','description'},'Unknown field')
    header='[experiments.'+literal(name)+']'
    block=header+'\n'+''.join(f'{k} = {literal(v)}\n' for k,v in values.items())+'\n'
    if create:
        raw=project.raw.rstrip('\n')+'\n\n'+block
    else:
        # A conservative source edit. The exact parsed table and all other values
        # must match the requested semantic diff, even with unusual TOML syntax.
        lines=project.raw.splitlines(keepends=True)
        headers=[i for i,line in enumerate(lines) if re.match(r'^\s*\[',line)]
        starts=[i for i in headers if re.fullmatch(r'\s*\[experiments\.(?:'+re.escape(name)+r'|'+re.escape(literal(name))+r')\]\s*(?:#.*)?',lines[i].rstrip('\r\n'))]
        require(len(starts)==1,'Use e (external editor) for nonstandard TOML tables')
        start=starts[0]; end=next((i for i in headers if i>start),len(lines))
        while end>start+1 and (not lines[end-1].strip() or lines[end-1].lstrip().startswith('#')): end-=1
        raw=''.join(lines[:start])+block+''.join(lines[end:])
    expected=tomllib.loads(project.raw); expected['experiments'][name]=dict(values)
    require(tomllib.loads(raw)==expected,'Cannot safely rewrite this TOML layout; use e (external editor)')
    return Project.parse(project.path,raw)


def save_definition(project, updated):
    require(project.path==updated.path,'Project path mismatch')
    with project_lock(project):
        require(project.path.read_text(encoding='utf-8')==project.raw,'Configuration changed on disk; reload before editing')
        mode=stat.S_IMODE(project.path.stat().st_mode)
        fd,tmp=tempfile.mkstemp(prefix='.experiments-',dir=project.root)
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as f:
                os.fchmod(f.fileno(),mode); f.write(updated.raw); f.flush(); os.fsync(f.fileno())
            require(project.path.read_text(encoding='utf-8')==project.raw,'Configuration changed during edit')
            os.replace(tmp,project.path)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
    return updated
