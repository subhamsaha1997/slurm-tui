"""Virtual, read-only children of a saved run. Never inspect arbitrary paths."""
from pathlib import Path
from model import FIELDS, read, ProjectError
from explorer import log_window

ARTIFACTS = ('Overview', 'stdout', 'stderr', 'Batch script', 'Configuration', 'Execution receipt', 'Run history', 'Resource usage', 'Research notebook')

def artifact_path(run, name):
    p=run['path']; jid=run['id']
    if name in ('stdout','stderr'):
        out=read(p/'output_dir')
        if not out or not jid.isascii() or not jid.isdigit(): return None
        return Path(out)/('slurm-'+jid+('.out' if name=='stdout' else '.err'))
    return {'Batch script':p/'job.sh','Execution receipt':p/'execution.tsv','Run history':p/'events.tsv'}.get(name)

def artifact_preview(arg,limit=65536):
    run,name=arg
    if not run: return ['No selected run']
    if name=='Overview':
        from preview import load_preview
        p=load_preview(run)
        return [f'Job: {run["id"] or "unconfirmed"} | {run["state"]}',*p['time'], 'Saved command: '+p['spec']['command'], 'Status source: '+run['source']]
    if name=='Configuration':
        return [k+' = '+read(run['path']/'spec'/k) for k in FIELDS]
    if name in ('Resource usage','Research notebook'):
        # Locate only the selected run's project-scoped local sidecars.
        from types import SimpleNamespace
        from model import digest,state_dir
        root=read(run['path']/'project_root')
        if not root:return ['No recorded project root']
        project=SimpleNamespace(journal_dir=state_dir()/'projects'/digest(root))
        if name=='Resource usage':
            from resources import cached,render
            return render(cached(project,run)).splitlines()
        from notebook import load,lines
        return lines(load(project,run))
    path=artifact_path(run,name)
    if path is None: return ['No confirmed log path']
    try:
        lines,start,size=log_window(path,limit)
        return [str(path),f'Bytes {start}-{size}',*lines[-100:]]
    except (OSError,ProjectError) as exc: return [str(exc)]
