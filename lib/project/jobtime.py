"""Explicit, audited time-limit increases. Scheduler permissions remain authoritative."""
from datetime import datetime, timezone
import getpass
import re
import subprocess
import uuid
from model import ProjectError, require, live_queue, project_lock, atomic_json
from recovery import select_run
from preview import seconds, duration


def control(*args):
    try:
        return subprocess.run(['scontrol',*args],capture_output=True,text=True,timeout=10,check=True).stdout
    except subprocess.CalledProcessError as exc:
        raise ProjectError((exc.stderr or exc.stdout or str(exc)).strip()) from exc
    except (OSError,subprocess.TimeoutExpired) as exc:
        raise ProjectError(str(exc)) from exc


def fields(text):
    return dict(re.findall(r'(?:^|\s)([A-Za-z][A-Za-z0-9]*)=([^\s]+)',text))


def inspect_limit(project,key):
    run=select_run(project,key);jid=run['id']
    require(jid.isascii() and jid.isdigit(),'Expected an exact confirmed job ID')
    queue=live_queue();require(jid in queue,'Job is not in your live queue')
    row=queue[jid];require(row[2] in {'PENDING','RUNNING','SUSPENDED'},'Only pending/running/suspended jobs support time-limit requests')
    job=fields(control('-o','show','job',jid))
    require(job.get('JobId')==jid and job.get('JobState')==row[2],'Job changed or controller response is ambiguous; refresh')
    # id -un is authoritative, unlike user-controlled environment variables.
    try:user=subprocess.check_output(['id','-un'],text=True,timeout=5).strip()
    except (OSError,subprocess.SubprocessError) as exc:raise ProjectError('Cannot verify job ownership') from exc
    require(job.get('UserId','').split('(')[0]==user,'Job owner could not be verified')
    partition=job.get('Partition','');require(re.fullmatch(r'[A-Za-z0-9_.-]+',partition) is not None,'Expected a single partition')
    limit=seconds(job.get('TimeLimit'));require(limit is not None and limit>0,'Current finite time limit is unavailable')
    part=fields(control('-o','show','partition',partition));require(part.get('PartitionName')==partition,'Partition response does not match job')
    maximum=part.get('MaxTime','');max_seconds=seconds(maximum)
    require(max_seconds is not None or maximum=='UNLIMITED','Partition time limit unavailable')
    return {'record':run['record'],'job_id':jid,'state':row[2],'partition':partition,'limit':limit,'max':max_seconds,'elapsed':row[3]}


def proposed_limit(info, extra_minutes):
    require(type(extra_minutes) is int and 1<=extra_minutes<=525600,'Enter a positive number of additional minutes (up to one year)')
    limit=info['limit']+60*extra_minutes
    require(limit%60==0,'Scheduler limit is not a whole minute; inspect Slurm directly')
    require(info['max'] is None or limit<=info['max'],'Requested total exceeds partition maximum')
    return limit


def extend(project, reviewed, extra_minutes):
    """Refresh and compare the exact reviewed state before one scheduler mutation."""
    target=proposed_limit(reviewed,extra_minutes)
    with project_lock(project):
        current=inspect_limit(project,reviewed['record'])
        require(all(current[k]==reviewed[k] for k in ('job_id','state','partition','limit','max')),'Job state or limits changed since review; inspect again')
        run=select_run(project,reviewed['record']); path=run['path']/'time_requests'/f'{uuid.uuid4().hex}.json'
        data={'schema_version':1,'job_id':current['job_id'],'old_seconds':current['limit'],'requested_seconds':target,'state_at_request':current['state'],'at':datetime.now(timezone.utc).isoformat(),'result':'REQUESTING'}
        atomic_json(path,data)
        try:
            # Slurm treats an integer TimeLimit as minutes. Absolute reviewed total, never blind +=.
            control('update','JobId='+current['job_id'],'TimeLimit='+str(target//60))
        except ProjectError as exc:
            data.update(result='UNCONFIRMED',error=str(exc));atomic_json(path,data)
            raise ProjectError('Time change not confirmed; scheduler may have denied it. Refresh before any further request: '+str(exc)) from exc
        try:
            check=fields(control('-o','show','job',current['job_id']))
            verified=check.get('JobId')==current['job_id'] and seconds(check.get('TimeLimit'))==target
            data.update(result='VERIFIED' if verified else 'UNCONFIRMED',observed=check.get('TimeLimit',''))
        except ProjectError as exc:
            data.update(result='UNCONFIRMED',error=str(exc));verified=False
        atomic_json(path,data)
    return ('Verified scheduler limit: '+duration(target) if verified else 'Scheduler acknowledged request, but new limit is unconfirmed. Refresh before further requests.')
