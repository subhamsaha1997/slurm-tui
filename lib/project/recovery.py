"""Explicit recovery actions; never manufacture a terminal scheduler state."""
from datetime import datetime, timezone
import subprocess
from model import (ProjectError, require, records, project_lock, live_queue,
                   atomic_json, read, state_dir)


def select_run(project, key):
    matches = [r for r in records(project) if key in (r['id'],r['record'])]
    require(bool(key) and len(matches)==1, 'Expected one exact project job ID or record key')
    return matches[0]


def archive(project, key, reason):
    require(isinstance(reason,str) and 0<len(reason.strip())<=500 and not any(ord(c)<32 for c in reason), 'A reason of 1–500 printable characters is required')
    with project_lock(project):
        r=select_run(project,key)
        require(r['state']=='AWAITING_ACCOUNTING' and r['id'].isascii() and r['id'].isdigit(), 'Only unresolved runs with confirmed job IDs can be archived; recover uncertain submissions first')
        require(not r['archive'], 'Run is already archived')
        require(r['id'] not in live_queue(), 'Job is still in the live queue; cannot archive')
        atomic_json(r['path']/'archive.json',{'schema_version':1,'job_id':r['id'],'archived':True,'reason':reason.strip(),'at':datetime.now(timezone.utc).isoformat()})
    return f'Archived unresolved run {r["id"]}; scheduler state unchanged, not eligible for reuse.'


def restore(project,key):
    with project_lock(project):
        r=select_run(project,key)
        require(r['archive'], 'Run is not archived')
        data=dict(r['archive'], archived=False, restored_at=datetime.now(timezone.utc).isoformat())
        atomic_json(r['path']/'archive.json',data)
    return f'Restored {r["id"]}; normal conflict checks apply.'


def cancel_blocked(project,key):
    with project_lock(project):
        r=select_run(project,key)
        jid=r['id']
        require(jid.isascii() and jid.isdigit(), 'Only exact confirmed job IDs can be cancelled')
        queue=live_queue()
        require(jid in queue and queue[jid][2]=='PENDING', 'Job is not currently pending; no cancellation requested')
        require(queue[jid][5]=='DependencyNeverSatisfied', 'Scheduler has not confirmed an impossible dependency; no cancellation requested')
        # Filter again in scancel to narrow the race between observation and request.
        try:
            user=subprocess.check_output(['id','-un'],text=True,timeout=5).strip()
            subprocess.run(['scancel','--state=PENDING','--user='+user,'--',jid],check=True,capture_output=True,text=True,timeout=10)
        except (OSError,subprocess.SubprocessError) as exc:
            raise ProjectError(f'Cancellation acknowledgement unavailable: {exc}; refresh before any further action') from exc
        atomic_json(r['path']/'cancel_request.json',{'job_id':jid,'at':datetime.now(timezone.utc).isoformat(),'reason':'DependencyNeverSatisfied'})
    return f'Cancellation requested for {jid}; refresh to confirm scheduler state.'


def diagnostics(project):
    cache=state_dir()/'cache'
    lines=['Project: '+str(project.root), 'Last sync attempt: '+(read(cache/'sync.attempt') or 'never'),
           'Last successful sync: '+(read(cache/'sync.time') or 'never'), 'Last queue refresh: '+(read(cache/'queue.time') or 'never')]
    for name in ('queue','accounting'):
        error=read(cache/(name+'.error'))
        lines.append(f'Last {name} error: '+(error[:2000] or 'none recorded'))
    rs=records(project)
    lines.append(f'Runs: {len(rs)}; unresolved: {sum(r["state"]=="AWAITING_ACCOUNTING" for r in rs)}; archived: {sum(bool(r["archive"]) for r in rs)}')
    for r in rs:
        if r['state'] in {'AWAITING_ACCOUNTING','SUBMITTING','SUBMISSION_UNCERTAIN','INCOMPLETE'}:
            lines.append(f'{r["name"]} {r["id"] or r["record"]}: {r["state"]}; source={r["source"]}; observed={r["observed"] or "-"}; controller probe (epoch)={read(r["path"]/"controller_probe") or "never"}')
    return lines
