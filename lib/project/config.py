"""User-editable TOML appearance and scheduler preferences; preserve old JSON."""
from pathlib import Path
import os,tempfile,tomllib
from explorer import ui_path, literal, preferences, COLUMNS
from model import ProjectError,require

COLORS={'black','red','green','yellow','blue','magenta','cyan','white','default'}
DEFAULT_THEME={'success':'green','failure':'red','waiting':'yellow','running':'cyan'}

def config_path():return ui_path().with_name('config.toml')

def atomic_text(path,text):
    path.parent.mkdir(parents=True,exist_ok=True);fd,tmp=tempfile.mkstemp(prefix='.config-',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:f.write(text);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def serialize(data):
    lines=[]
    for section,values in data.items():
        require(isinstance(values,dict),'Only configuration tables are supported')
        lines.append('['+literal(section)+']')
        for k,v in values.items():lines.append(literal(k)+' = '+literal(v))
        lines.append('')
    return '\n'.join(lines)+'\n'

def validate(data):
    require(isinstance(data,dict) and set(data)<={'manager','preview','scheduler','ui'},'Unknown config section')
    require(all(isinstance(v,dict) for v in data.values()),'Configuration sections must be tables')
    manager=data.get('manager',{});require(set(manager)<={'ratio','experiment_columns','run_columns','color','show_borders'},'Unknown manager option')
    if 'ratio' in manager:require(isinstance(manager['ratio'],list) and len(manager['ratio'])==3 and all(type(v) is int and 1<=v<=12 for v in manager['ratio']),'ratio requires three integers (1-12)')
    for k,allowed in COLUMNS.items():
        if k in manager:
            values=manager[k];require(isinstance(values,list) and all(isinstance(v,str) and v in allowed for v in values) and len(set(values))==len(values),'Invalid '+k)
    for k in ('color','show_borders'):
        if k in manager:require(type(manager[k]) is bool,k+' must be boolean')
    for section,key,minval,maxval in [('preview','max_bytes',4096,1048576),('scheduler','refresh_interval',15,3600)]:
        values=data.get(section,{});require(set(values)<={key},'Unknown '+section+' option')
        if key in values:require(type(values[key]) is int and minval<=values[key]<=maxval,'Invalid '+key)
    ui=data.get('ui',{});require(set(ui)<={'remember_tabs','remember_selection'},'Unknown UI option')
    require(all(type(v) is bool for v in ui.values()),'UI preferences must be boolean')
    return data

def load_config(migrate=False):
    path=config_path();base={'manager':{**preferences(),'show_borders':True},'preview':{'max_bytes':65536},'scheduler':{'refresh_interval':30},'ui':{'remember_tabs':True,'remember_selection':True}}
    if path.exists():
        data=validate(tomllib.loads(path.read_text(encoding='utf-8')))
        for section,values in data.items():base[section].update(values)
    elif migrate:atomic_text(path,serialize(base))
    return base

def save_manager(values):
    data=load_config();data['manager'].update(values);validate(data);atomic_text(config_path(),serialize(data))

def theme():
    path=ui_path().with_name('theme.toml')
    if not path.exists():return dict(DEFAULT_THEME)
    data=tomllib.loads(path.read_text(encoding='utf-8'));require(set(data)=={'status'} and isinstance(data['status'],dict),'theme.toml requires [status]')
    values=data['status'];require(set(values)<=set(DEFAULT_THEME) and all(isinstance(v,str) and v in COLORS for v in values.values()),'Invalid status color')
    return {**DEFAULT_THEME,**values}
