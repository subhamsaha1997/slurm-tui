"""Small per-project registry; no filesystem crawl or scheduler requests."""
from pathlib import Path
import json
from model import Project, ProjectError, require, state_dir, digest, atomic_json, read


def registry_dir():
    return state_dir()/'registry'


def config_path(value):
    p=Path(value).expanduser().resolve()
    return p if p.name=='experiments.toml' else p/'experiments.toml'


def register(project):
    path=registry_dir()/(digest(str(project.root))+'.json')
    value={'schema_version':1,'root':str(project.root),'name':project.name}
    try:
        if json.loads(read(path))==value: return project
    except (OSError,ValueError): pass
    atomic_json(path,value)
    return project


def unregister(value):
    return unregister_root(config_path(value).parent)


def unregister_root(root):
    # The picker uses the saved registry identity, not a newly resolved symlink.
    root=Path(root)
    require(root.is_absolute(),'Expected an absolute project root')
    path=registry_dir()/(digest(str(root))+'.json')
    require(path.is_file(),'Project is not registered')
    path.unlink()
    return root


def entries():
    result=[]
    for f in registry_dir().glob('*.json'):
        try:
            data=json.loads(read(f)); root=Path(data['root'])
            require(data['schema_version']==1 and root.is_absolute() and f.stem==digest(str(root)), 'Invalid registry entry')
            name=data['name']; require(isinstance(name,str),'Invalid name')
        except (OSError,ValueError,KeyError,TypeError,ProjectError):
            continue
        try:
            project=Project.load(root/'experiments.toml')
            result.append({'root':root,'name':project.name,'project':project,'error':''})
        except (OSError,ValueError,ProjectError) as exc:
            result.append({'root':root,'name':name,'project':None,'error':str(exc)})
    return sorted(result,key=lambda e:(e['name'].casefold(),str(e['root'])))


def import_history():
    roots=set()
    for d in (state_dir()/'jobs').glob('run-*'):
        try:
            root=read(d/'project_root')
            if root and Path(root).is_absolute(): roots.add(root)
        except (OSError,ValueError): pass
    count=0; skipped=[]
    for root in sorted(roots):
        try:
            register(Project.load(Path(root)/'experiments.toml')); count+=1
        except (OSError,ValueError,ProjectError) as exc: skipped.append((root,str(exc)))
    return count,skipped


def remember(project):
    atomic_json(state_dir()/'workspace.json',{'root':str(project.root)})


def last_root():
    try: return json.loads(read(state_dir()/'workspace.json')).get('root','')
    except (ValueError,AttributeError,OSError): return ''


def summaries(items):
    """One pass over local records, grouped by root and experiment; no Slurm RPCs."""
    by_root={str(e['root']):{} for e in items}
    for d in (state_dir()/'jobs').glob('run-*'):
        try:
            root=read(d/'project_root')
            if root not in by_root: continue
            name=read(d/'project_experiment'); stamp=read(d/'submitted'); jid=read(d/'job_id')
            state=(read(d/'status.tsv') or 'INCOMPLETE').split('\t')[0]
            key=(stamp,int(jid) if jid.isdigit() else 10**30,d.name)
            prior=by_root[root].get(name)
            if prior is None or key>prior[0]: by_root[root][name]=(key,state)
        except (OSError,ValueError): continue
    for e in items:
        p=e['project']; states=by_root[str(e['root'])]
        e['total']=len(p.experiments) if p else 0
        e['completed']=sum(states.get(n,(None,''))[1]=='COMPLETED' for n in p.experiments) if p else 0
        e['running']=sum(states.get(n,(None,''))[1] in {'RUNNING','PENDING','SUBMITTED','CONFIGURING','COMPLETING'} for n in p.experiments) if p else 0
    return items
