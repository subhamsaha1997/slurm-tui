"""Versioned, project-scoped research annotations separate from saved runs."""
from datetime import datetime,timezone
import json,re
from pathlib import Path
from model import ProjectError, require, atomic_json, project_lock, read, records
from recovery import select_run
from comparison import snapshot,md


def now():return datetime.now(timezone.utc).isoformat()
def location(project,run):return project.journal_dir/'research'/f'{run["record"]}.json'
def empty(run):return {'schema_version':1,'record':run['record'],'job_id':run['id'],'notes':[],'tags':[],'artifacts':[],'paper_result':False,'updated':None}

def load(project,run):
    p=location(project,run)
    if not p.exists():return empty(run)
    data=json.loads(read(p));require(isinstance(data,dict) and data.get('schema_version')==1 and data.get('record')==run['record'] and data.get('job_id')==run['id'],'Invalid notebook record')
    require(isinstance(data.get('notes'),list) and all(isinstance(n,dict) and isinstance(n.get('text'),str) and isinstance(n.get('at'),str) for n in data['notes']), 'Invalid notes')
    require(isinstance(data.get('tags'),list) and all(isinstance(t,str) for t in data['tags']), 'Invalid tags')
    require(isinstance(data.get('artifacts'),list) and all(isinstance(a,dict) and isinstance(a.get('path'),str) and isinstance(a.get('at'),str) for a in data['artifacts']), 'Invalid artifacts')
    require(type(data.get('paper_result')) is bool,'Invalid paper-result flag')
    return data

def note_text(value):
    require(isinstance(value,str) and 0<len(value.strip())<=16000 and not any(ord(c)<32 and c not in '\n\t' for c in value),'Note must contain 1–16000 characters; control characters are not allowed')
    return value.strip()

def artifact_ref(project,value):
    require(isinstance(value,str) and 0<len(value)<=4096 and not any(ord(c)<32 for c in value),'Invalid artifact path')
    p=(project.root/Path(value).expanduser()).resolve();require(p.is_relative_to(project.root),'Artifact must be within the project directory')
    require(p.is_file(),'Artifact must be an existing regular file');return str(p.relative_to(project.root))

def update(project,key,action,value):
    with project_lock(project):
        run=select_run(project,key);data=load(project,run)
        if action=='note':
            require(len(data['notes'])<1000,'Notebook has reached 1000 notes');data['notes'].append({'at':now(),'text':note_text(value)})
        elif action in ('add-tag','remove-tag'):
            require(isinstance(value,str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}',value),'Tag must be 1–64 letters, digits, dots, underscores or hyphens')
            tags=set(data['tags']);tags.add(value) if action=='add-tag' else tags.discard(value);require(len(tags)<=100,'At most 100 tags');data['tags']=sorted(tags)
        elif action=='artifact':
            path=artifact_ref(project,value)
            if not any(a['path']==path for a in data['artifacts']):
                require(len(data['artifacts'])<500,'At most 500 artifact references');data['artifacts'].append({'at':now(),'path':path})
        elif action=='remove-artifact':
            # Exact stored path; never touches the referenced file.
            data['artifacts']=[a for a in data['artifacts'] if a['path']!=value]
        elif action=='paper-result':
            require(type(value) is bool,'Expected true or false');data['paper_result']=value
        else:raise ProjectError('Unknown notebook action')
        data['updated']=now();atomic_json(location(project,run),data)
    return data

def lines(data):
    result=['Paper result: '+('yes' if data['paper_result'] else 'no'),'Tags: '+(', '.join(data['tags']) or 'none'),'Updated: '+(data.get('updated') or 'never'),'Notes:']
    for n in data['notes']:result += [n['at'],*n['text'].splitlines(),'']
    if not data['notes']:result.append('(none)')
    result+=['Artifact references (not snapshots):']+[a['path'] for a in data['artifacts']]
    return result

def report(project,keys=(),paper_only=False):
    runs=[select_run(project,k) for k in keys] if keys else records(project)
    require(len({r['record'] for r in runs})==len(runs),'Duplicate report run')
    out=['# Research run report', '', 'Project: '+md(project.name),'', 'Generated: '+now(),'', 'Saved submission metadata and observed scheduler state; source files and artifact contents are not frozen. A dirty Git flag means the commit alone does not reproduce the run.','']
    count=0
    for r in runs:
        note=load(project,r)
        if paper_only and not note['paper_result']:continue
        count+=1;s=snapshot(r)
        out += ['## '+md(s['experiment'])+' — '+md(s['job_id'] or s['record']),'', '| Field | Value |','|---|---|']
        fields=[(k,s[k]) for k in ('record','state','source','observed','submitted','elapsed','exit','git_commit','git_dirty','spec_hash')]+list(s['spec'].items())
        out += [f'| {md(k)} | {md(v)} |' for k,v in fields]
        out += ['', 'Paper result: '+('yes' if note['paper_result'] else 'no'), '', 'Tags: '+md(', '.join(note['tags']) or 'none'), '', '### Research notes','']
        for n in note['notes']:out += ['**'+md(n['at'])+'**','',*[md(line) for line in n['text'].splitlines()],'']
        out+=['### Artifact references','']+['- '+md(a['path']) for a in note['artifacts']]+['']
        from resources import cached,render
        usage=cached(project,r)
        if usage:out+=['### Cached resource evidence','']+[md(line) for line in render(usage).splitlines()]+['']
    if not count:out+=['No matching runs.']
    return '\n'.join(out)
