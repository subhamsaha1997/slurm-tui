"""Explicit, read-only resource queries with conservative metrics and local evidence cache."""
from datetime import datetime,timezone
import json,re,subprocess
from model import read,require,ProjectError,atomic_json,project_lock
from recovery import select_run
from preview import seconds
from comparison import plain


def uint(value):
    return int(value) if re.fullmatch(r'[0-9]{1,18}',value or '') else None

def cpu_seconds(value):
    whole,dot,frac=(value or '').partition('.')
    n=seconds(whole)
    return n+(float('0.'+frac) if dot else 0) if n is not None and (not dot or re.fullmatch(r'[0-9]{1,9}',frac)) else None

def memory_bytes(value):
    # Slurm accounting size fields are binary units; absent/unitless values stay unknown.
    m=re.fullmatch(r'([0-9]{1,18}(?:\.[0-9]{1,9})?)([KMGTPE])(?:i?B)?',value or '',re.I)
    return round(float(m[1])*1024**('KMGTPE'.index(m[2].upper())+1)) if m else None

def parse_accounting(jid,raw):
    rows=[]
    for line in raw.splitlines():
        fields=line.split('|')
        if len(fields)==10 and not fields[-1]:fields.pop()
        if len(fields)!=9:continue
        key=fields[0];step=key[len(jid)+1:] if key.startswith(jid+'.') else ''
        if key!=jid and not re.fullmatch(r'(?:batch|[0-9]+)',step):continue
        rows.append(dict(zip(('id','state','cpus','elapsed','cpu','rss','reqmem','limit','tres'),fields)))
    parents=[r for r in rows if r['id']==jid];require(len(parents)==1,'No unique accounting allocation record; metrics unavailable')
    p=parents[0];cpus=uint(p['cpus']);elapsed=uint(p['elapsed']);cpu=cpu_seconds(p['cpu']);limit=uint(p['limit']);terminal=p['state']=='COMPLETED'
    efficiency=100*cpu/(cpus*elapsed) if terminal and cpu is not None and cpus and elapsed else None
    if efficiency is not None and not 0<=efficiency<=100:efficiency=None
    steps=[r for r in rows if r['id']!=jid];rss=[n for r in steps if (n:=memory_bytes(r['rss'])) is not None]
    return {'source':'sacct','state':p['state'],'allocated_cpus':cpus,'elapsed_seconds':elapsed,'cpu_seconds':cpu,'cpu_efficiency_percent':efficiency,
            'requested_memory':p['reqmem'] or None,'peak_step_task_rss_bytes':max(rss) if rss else None,
            'limit_minutes':limit,'wall_time_percent':100*elapsed/(60*limit) if elapsed is not None and limit else None,
            'steps':steps,'gpu_evidence':[{ 'step':r['id'],'tres':r['tres']} for r in steps if 'gres/gpu' in r['tres']]}

def parse_live(jid,raw):
    steps=[]
    for line in raw.splitlines():
        fields=line.split('|')
        if len(fields)==6 and not fields[-1]:fields.pop()
        if len(fields)==5 and re.fullmatch(re.escape(jid)+r'\.(?:batch|[0-9]+)',fields[0]):
            steps.append(dict(zip(('id','rss','average_cpu','tasks','tres'),fields)))
    require(steps,'No running-step statistics available')
    rss=[n for r in steps if (n:=memory_bytes(r['rss'])) is not None]
    return {'source':'sstat','state':'live step observation','peak_step_task_rss_bytes':max(rss) if rss else None,'steps':steps,
            'gpu_evidence':[{'step':r['id'],'tres':r['tres']} for r in steps if 'gres/gpu' in r['tres']]}

def cache_path(project,run):return project.journal_dir/'usage'/f'{run["record"]}.json'
def cached(project,run):
    path=cache_path(project,run)
    if not path.exists():return None
    data=json.loads(read(path));require(isinstance(data,dict) and data.get('schema_version')==1 and data.get('record')==run['record'] and data.get('job_id')==run['id'],'Invalid usage evidence')
    return data

def query(project,key):
    r=select_run(project,key);jid=r['id'];require(re.fullmatch(r'[0-9]+',jid or ''),'A confirmed numeric job ID is required')
    if r['state']=='RUNNING':
        args=['sstat','-a','-n','-P','-j',jid,'--format=JobID%50,MaxRSS,AveCPU,NTasks,TRESUsageInMax%200'];parser=parse_live
    else:
        args=['sacct','-n','-P','-j',jid,'--format=JobIDRaw%50,State%40,AllocCPUS,ElapsedRaw,TotalCPU,MaxRSS,ReqMem,TimelimitRaw,TRESUsageInMax%200'];parser=parse_accounting
    try:output=subprocess.run(args,check=True,capture_output=True,text=True,timeout=15).stdout
    except (OSError,subprocess.SubprocessError) as exc:raise ProjectError('Resource query unavailable; cached evidence unchanged: '+str(exc)) from exc
    data=parser(jid,output);data.update(schema_version=1,record=r['record'],job_id=jid,observed=datetime.now(timezone.utc).isoformat())
    with project_lock(project):atomic_json(cache_path(project,r),data)
    return data

def render(data):
    if not data:return 'No cached resource observation. Explicitly refresh resource usage to query Slurm.'
    def fmt(v):return 'unknown' if v is None else f'{v:.1f}%'
    rss=data.get('peak_step_task_rss_bytes');lines=[f'Job {data["job_id"]} | {data["source"]} | {data["observed"]}',f'State at observation: {data["state"]}',f'Allocated CPUs: {plain(data.get("allocated_cpus"))}',f'CPU efficiency: {fmt(data.get("cpu_efficiency_percent"))}',f'Wall-time utilization: {fmt(data.get("wall_time_percent"))}',f'Peak step/task RSS: {rss/1024**3:.3f} GiB' if rss is not None else 'Peak step/task RSS: unknown',f'Requested memory (scheduler): {plain(data.get("requested_memory"))}']
    lines += ['Memory is the maximum reported step/task RSS, NOT a job-wide concurrent peak. GPU counters depend on site accounting; raw high-water TRES are not mean device utilization.']
    for r in data.get('gpu_evidence',[]):lines.append(f'{r["step"]}: {r["tres"]}')
    eff=data.get('cpu_efficiency_percent');wall=data.get('wall_time_percent')
    if eff is not None and eff<50:lines.append('Review CPU count on a comparable workload; low observed efficiency alone does not justify reducing resources.')
    if wall is not None and wall<50 and data.get('state')=='COMPLETED':lines.append('Review wall-time request across representative successful runs; retain safety margin.')
    return '\n'.join(lines)
