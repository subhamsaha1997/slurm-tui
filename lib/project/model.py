"""Project definitions, immutable plan snapshots, and the Bash scheduler bridge."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import tomllib
from dataclasses import dataclass
from datetime import datetime, timezone
from contextlib import contextmanager
import uuid

APP = Path(__file__).resolve().parents[2] / 'bin/slurm-tui'
FIELDS = 'name directory command partition nodes tasks cpus memory time gpus account qos constraint dependency requeue setup output env_type env_module env_target env_diagnostics'.split()
KEYS = (set(FIELDS) - {'name', 'dependency'}) | {'profile', 'environment', 'progress'}
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z')
SUCCESS = {'COMPLETED'}
FAILED = {'FAILED', 'CANCELLED', 'TIMEOUT', 'OUT_OF_MEMORY', 'NODE_FAIL', 'BOOT_FAIL', 'DEADLINE', 'REVOKED', 'SPECIAL_EXIT', 'PREEMPTED', 'INVALID_SCRIPT'}
UNCERTAIN = {'SUBMITTING', 'SUBMISSION_UNCERTAIN'}

class ProjectError(Exception):
    pass


def require(ok, message):
    if not ok:
        raise ProjectError(message)


def state_dir():
    return Path(os.environ.get('SLURM_TUI_STATE_DIR') or Path(os.environ.get('XDG_STATE_HOME') or Path.home()/'.local/state')/'slurm-tui')


def discover(start=None):
    p = Path(start or Path.cwd()).resolve()
    for folder in (p, *p.parents):
        if (folder/'experiments.toml').is_file():
            return folder/'experiments.toml'
    raise ProjectError('No experiments.toml found. Run slurm-tui project init in your project.')


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.tmp-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(value, f, ensure_ascii=True, indent=2)
            f.write('\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read(path):
    try:
        return path.read_text(encoding='utf-8').rstrip('\n')
    except FileNotFoundError:
        return ''


def backend(*args, cwd=None, env=None):
    # No shell expansion: arguments are values, never executed on the login node.
    p = subprocess.run([str(APP), *args], cwd=cwd, env=env, capture_output=True,
                       text=True, encoding='utf-8', errors='strict')
    if p.returncode:
        raise ProjectError((p.stderr.strip() or p.stdout.strip() or 'Backend failed') + f' (exit {p.returncode})')
    return p.stdout


def absolute(root, value):
    if value.startswith('$HOME/'):
        value = str(Path.home()) + value[5:]
    elif value == '$HOME':
        value = str(Path.home())
    p = Path(value).expanduser()
    return str((root/p).resolve())


def validate_layer(values, where):
    require(isinstance(values, dict), f'{where} must be a table')
    unknown = set(values)-KEYS
    require(not unknown, f'{where}: unknown fields {", ".join(sorted(unknown))}')
    for k, v in values.items():
        if k in {'nodes', 'tasks', 'cpus'}:
            require(type(v) is int and v > 0, f'{where}.{k}: positive integer required')
        elif k in {'progress', 'requeue'}:
            require(type(v) is bool, f'{where}.{k}: true or false required')
        elif k == 'gpus' and type(v) is int:
            require(v >= 0, f'{where}.gpus: nonnegative count required')
        else:
            require(isinstance(v, str) and '\0' not in v, f'{where}.{k}: string required')
    return values


@dataclass
class Project:
    path: Path
    raw: str
    name: str
    defaults: dict
    experiments: dict

    @property
    def root(self):
        return self.path.parent

    @property
    def config_hash(self):
        return hashlib.sha256(self.raw.encode()).hexdigest()

    @property
    def journal_dir(self):
        return state_dir()/'projects'/digest(str(self.root))

    @classmethod
    def load(cls, path=None):
        path = Path(path or discover()).expanduser().resolve()
        require(path.name == 'experiments.toml', 'Configuration filename must be experiments.toml')
        require(not any(c in str(path) for c in '\r\n\t%'), 'Project path contains unsupported characters')
        return cls.parse(path, path.read_text(encoding='utf-8'))

    @classmethod
    def parse(cls, path, raw):
        data = tomllib.loads(raw)
        require(set(data) <= {'schema_version', 'project', 'defaults', 'experiments'}, 'Unknown top-level configuration key')
        require(type(data.get('schema_version')) is int and data['schema_version'] == 1, 'schema_version = 1 required')
        info = data.get('project', {})
        require(isinstance(info, dict) and set(info) <= {'name','description'}, 'Invalid [project] fields')
        require(all(isinstance(v, str) for v in info.values()), 'Project metadata must be strings')
        name = info.get('name', path.parent.name)
        require(bool(name.strip()), 'Project name must not be empty')
        defaults = validate_layer(data.get('defaults', {}), 'defaults')
        exps = data.get('experiments', {})
        require(isinstance(exps, dict) and bool(exps), 'Declare at least one [experiments.NAME]')
        for n, exp in exps.items():
            require(NAME.fullmatch(n) is not None and isinstance(exp, dict), f'Invalid experiment: {n}')
            deps = exp.get('depends_on', [])
            require(isinstance(deps, list) and all(isinstance(x, str) for x in deps), f'{n}.depends_on: list of names required')
            require(len(deps) == len(set(deps)), f'{n}: duplicate dependencies')
            require(isinstance(exp.get('description',''), str), f'{n}.description: string required')
            validate_layer({k:v for k,v in exp.items() if k not in {'depends_on','description'}}, n)
            for dep in deps:
                require(dep in exps, f'{n}: unknown dependency {dep}')
        project = cls(path, raw, name, defaults, exps)
        project.order([])  # reject cycles anywhere, not only in a selected subset
        return project

    def order(self, names, sequential=False):
        names = names or list(self.experiments)
        require(len(names) == len(set(names)), 'Duplicate experiment selection')
        order, visiting, done = [], set(), set()
        def visit(n):
            require(n in self.experiments, f'Unknown experiment: {n}')
            require(n not in visiting, f'Dependency cycle at {n}')
            if n in done:
                return
            visiting.add(n)
            for d in self.experiments[n].get('depends_on', []):
                visit(d)
            visiting.remove(n)
            done.add(n)
            order.append(n)
        for n in names:
            visit(n)
        deps = {n:list(self.experiments[n].get('depends_on', [])) for n in order}
        if sequential:
            for a,b in zip(order,order[1:]):
                if a not in deps[b]:
                    deps[b].append(a)
        return order, deps

    def resolve(self, name, overrides=None):
        exp = {k:v for k,v in self.experiments[name].items() if k not in {'description','depends_on'}}
        layers = [self.defaults, exp, overrides or {}]
        # Resolve named profile/environment first within each layer; explicit fields win.
        opts = ['--name',name,'--directory',str(self.root)]
        progress = False
        for layer in layers:
            validate_layer(layer, name)
            for k in ['profile','environment', *FIELDS]:
                if k not in layer:
                    continue
                v = layer[k]
                if k in {'directory','output'} and v:
                    v = absolute(self.root,v)
                elif k == 'env_target' and v and (v.startswith(('/', './','../','~','$HOME/'))):
                    v = absolute(self.root,v)
                elif k == 'requeue':
                    v = 'yes' if v else 'no'
                elif k == 'gpus' and v == 0:
                    v = ''
                opts.extend(['--'+k.replace('_','-'), str(v)])
            progress = layer.get('progress',progress)
        raw = backend('project-job','resolve',*opts,cwd=self.root).split('\0')
        require(raw[-1] == '' and len(raw) == 2*len(FIELDS)+1, 'Unexpected backend response')
        spec = dict(zip(raw[0:-1:2],raw[1:-1:2]))
        require(set(spec) == set(FIELDS), 'Incomplete resolved backend specification')
        return {'spec':spec, 'progress':progress, 'hash':digest([spec,progress])}


def execution_receipt(path, job_id):
    """Evidence from the last batch attempt only; never used as Slurm state."""
    if not job_id or not job_id.isascii() or not job_id.isdigit():
        return None
    try:
        with (path/'execution.tsv').open('rb') as f:
            raw = f.read(1025)
        if len(raw)>1024 or raw.count(b'\n')!=1 or not raw.endswith(b'\n'):
            return None
        version, jid, restart, phase, started, ended, code = raw.decode('ascii').rstrip('\n').split('\t')
        if version!='1' or jid!=job_id or not re.fullmatch(r'[0-9]{1,9}',restart):
            return None
        stamp = r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}[+-][0-9]{4}'
        if not re.fullmatch(stamp,started):
            return None
        if phase=='STARTED' and ended==code=='-':
            pass
        elif phase=='EXITED' and re.fullmatch(stamp,ended) and re.fullmatch(r'[0-9]{1,3}',code) and int(code)<=255:
            pass
        else:
            return None
        return {'phase':phase,'restart':int(restart),'start':started,'end':ended,'exit':code}
    except (OSError,ValueError,UnicodeError):
        return None


def receipt_summary(receipt):
    if not receipt:
        return '-'
    attempt=receipt['restart']+1
    return (f'Attempt {attempt}: batch exited {receipt["exit"]}' if receipt['phase']=='EXITED'
            else f'Attempt {attempt}: batch started (no exit receipt)')


def plan_journals(project, limit=10):
    for f in sorted((project.journal_dir/'plans').glob('*.json'),reverse=True)[:limit]:
        try:
            data=json.loads(read(f))
            if (not isinstance(data,dict) or not isinstance(data.get('state'),str)
                    or not isinstance(data.get('results'),dict) or not isinstance(data.get('order'),list)
                    or any(not isinstance(n,str) for n in data['order'])
                    or any(not isinstance(v,dict) for v in data['results'].values())):
                raise ValueError('Invalid journal')
            yield f,data
        except (OSError,ValueError):
            yield f,{'state':'UNREADABLE','order':[],'results':{},'error':'Inspect journal file manually.'}


def read_record(d):
    """Read the authoritative files. Indexes are display-only consumers."""
    status = (read(d/'status.tsv') or 'INCOMPLETE').split('\t')
    status += ['-']*(5-len(status))
    jid=read(d/'job_id')
    return {'record':d.name, 'path':d, 'name':read(d/'project_experiment'), 'id':jid,
            'campaign':read(d/'project_campaign'), 'hash':read(d/'project_spec_hash'), 'state':status[0],
            'start':status[1], 'end':status[2], 'elapsed':status[3], 'exit':status[4],
            'dependency':read(d/'spec/dependency'), 'prerequisites':read(d/'project_dependencies'), 'submitted':read(d/'submitted'),
            'requeue':read(d/'spec/requeue'), 'source':read(d/'status_source') or 'legacy/unknown',
            'observed':read(d/'status_observed'), 'receipt':execution_receipt(d,jid), 'archive':archive_info(d,jid)}


def record_order(r):
    return (r['submitted'], int(r['id']) if r['id'].isdigit() else 10**30, r['record'])


def records(project):
    # Safety checks and CLI commands always read the source, not the UI index.
    result = []
    for d in (state_dir()/'jobs').glob('run-*'):
        if d.is_dir() and read(d/'project_root') == str(project.root):
            result.append(read_record(d))
    return sorted(result, key=record_order, reverse=True)


def is_failure(r):
    return r['state'] in FAILED and not (r['state']=='PREEMPTED' and r['requeue']=='yes')


def progress_for(r):
    if read(r['path']/'project_progress') != 'yes':
        return None
    try:
        p = r['path']/'progress.txt'
        with p.open('rb') as f:
            raw = f.read(4097)
        if len(raw)>4096:
            return None
        fields = dict(line.split('=',1) for line in raw.decode().splitlines())
        completed, total = int(fields['completed']),int(fields['total'])
        if not 0 <= completed <= total or total <= 0:
            return None
        return completed,total,fields.get('message','')[:200]
    except (OSError, UnicodeError, ValueError, KeyError):
        return None


def archive_info(path, jid):
    try:
        data = json.loads(read(path/'archive.json'))
        if (isinstance(data, dict) and data.get('job_id') == jid and jid
                and data.get('schema_version') == 1 and data.get('archived') is True
                and isinstance(data.get('reason'), str) and data['reason'].strip()):
            return data
    except (OSError, ValueError):
        pass
    return None


def live_queue():
    # Fresh, user-scoped evidence; never perform a destructive operation using a cache.
    try:
        user = subprocess.check_output(['id','-un'], text=True, timeout=5).strip()
        p = subprocess.run(['squeue','-h','-u',user,'-o','%i|%j|%T|%M|%P|%R|%S'],
                           capture_output=True,text=True,timeout=10,check=True)
    except (subprocess.SubprocessError, OSError) as exc:
        raise ProjectError(f'Cannot verify live queue: {exc}') from exc
    result = {}
    for line in p.stdout.splitlines():
        fields = line.split('|')
        require(len(fields)==7 and bool(fields[0]) and bool(fields[2]), 'Unexpected live queue response; operation stopped')
        require(fields[0] not in result, 'Duplicate job ID in live queue; operation stopped')
        result[fields[0]] = fields
    return result


def blocked_jobs(rs, queue=None):
    """Use actual historical job IDs, not the latest run of a named experiment."""
    ids = {r['id']:r for r in rs if r['id']}
    blocked = {}
    queue = queue or {}
    for r in rs:
        if r['id'] and r['state']=='PENDING' and r['id'] in queue and queue[r['id']][5]=='DependencyNeverSatisfied':
            blocked[r['id']] = ['scheduler: DependencyNeverSatisfied']
    # A chain of afterok dependencies is permanently blocked if any prerequisite failed.
    for _ in range(len(rs)):
        changed = False
        for r in rs:
            jid=r['id']; dep=r['dependency']
            if not jid or r['state'] not in {'SUBMITTED','PENDING','CANCELLED','AWAITING_ACCOUNTING'} or not re.fullmatch(r'afterok:[0-9]+(?::[0-9]+)*',dep):
                continue
            bad = [i for i in dep[8:].split(':') if i in ids and (is_failure(ids[i]) or i in blocked)]
            if bad and jid not in blocked:
                blocked[jid]=bad; changed=True
        if not changed:
            break
    return blocked


def cached_queue():
    return {f[0]:f for line in read(state_dir()/'cache/queue').splitlines()
            if len(f:=line.split('|')) in (7,9)}


def display_state(r, blocked):
    if not r: return 'NOT_RUN'
    state=r['state']
    if blocked: return 'BLOCKED ('+state+')'
    if state=='AWAITING_ACCOUNTING':
        if r['archive']: return 'ARCHIVED (unconfirmed)'
        receipt=r['receipt']
        if receipt and receipt['phase']=='EXITED': return 'EXITED ('+receipt['exit']+') / unconfirmed'
    return state


def status_rows(project, rs=None, queue=None):
    rs = records(project) if rs is None else rs
    blocked = blocked_jobs(rs, cached_queue() if queue is None else queue)
    by_name = {n:[] for n in project.experiments}
    for r in rs:
        by_name.setdefault(r['name'],[]).append(r)
    rows = []
    for n,runs in by_name.items():
        latest = runs[0] if runs else None
        state = latest['state'] if latest else 'NOT_RUN'
        causes = blocked.get(latest['id'],[]) if latest else []
        if causes: state='BLOCKED ('+state+')'
        rows.append({'name':n,'state':state,'display_state':display_state(latest,causes),'latest':latest,'runs':runs,'blocked':causes})
    return rows


def provenance(root):
    try:
        git = subprocess.run(['git','-C',str(root),'rev-parse','HEAD'],capture_output=True,text=True,check=True).stdout.strip()
        dirty = subprocess.run(['git','-C',str(root),'status','--porcelain','--untracked-files=normal'],capture_output=True,text=True,check=True).stdout
        return git, 'yes' if dirty else 'no'
    except (OSError,subprocess.CalledProcessError):
        return 'unknown','unknown'


@dataclass
class Plan:
    project: Project
    order: list
    dependencies: dict
    resolved: dict
    reuse: dict
    allow_active: bool = False

    @classmethod
    def build(cls, project, names, sequential=False, overrides=None, reuse=None, allow_active=False):
        overrides = overrides or {}; reuse = reuse or {}
        require(not overrides or len(names)==1, '--set requires exactly one explicitly selected experiment')
        order,deps = project.order(names,sequential)
        resolved = {n:project.resolve(n,overrides if names and n==names[0] else {}) for n in order}
        require(set(reuse)<=set(order), 'Reused experiment is outside this plan')
        rs = records(project)
        for n, jid in reuse.items():
            found = [r for r in rs if r['name']==n and r['id']==jid]
            require(len(found)==1 and found[0]['state']=='COMPLETED' and found[0]['exit']=='0:0' and not found[0]['archive'], f'{n}: reuse requires a confirmed successful run of this project and experiment')
            r = found[0]
            require(r['hash']==resolved[n]['hash'], f'{n}: saved specification differs; run it anew')
            require(all(d in reuse for d in deps[n]), f'{n}: reuse requires all of its prerequisites to be reused')
            expected = ':'.join(reuse[d] for d in deps[n])
            require(r['prerequisites']==expected, f'{n}: historical dependencies differ from this plan')
        return cls(project,order,deps,resolved,reuse,allow_active)

    def lines(self):
        yield f'Project: {self.project.name} ({self.project.root})'
        yield f'Plan: {len(self.order)} experiments; {len(self.order)-len(self.reuse)} NEW, {len(self.reuse)} REUSE; no automatic retries.'
        for n in self.order:
            s = self.resolved[n]['spec']
            action = 'REUSE '+self.reuse[n] if n in self.reuse else 'SUBMIT'
            deps = ', '.join(self.dependencies[n]) or 'none'
            yield f'{n}: {action}; after successful: {deps}'
            yield f'  {s["partition"]}, nodes={s["nodes"]}, tasks={s["tasks"]}, cpus/task={s["cpus"]}, mem={s["memory"]}, time={s["time"]}, GPUs={s["gpus"] or "none"}'
            yield f'  directory={s["directory"]}; environment={s["env_type"]} {s["env_target"]}; progress={self.resolved[n]["progress"]}'
            yield f'  command={s["command"]}'
            if s['setup']:
                yield f'  setup={s["setup"]}'
        yield 'Slurm decides actual start times. Source files are not frozen.'

    def check_conflicts(self):
        queue = None
        for r in records(self.project):
            if r['state'] in UNCERTAIN or (r['state']=='INCOMPLETE' and not r['id']):
                raise ProjectError(f'Uncertain/incomplete run {r["record"]}; inspect/recover before submitting this project')
            if r['name'] in self.order and r['name'] not in self.reuse and not self.allow_active:
                if r['archive'] and r['state']=='AWAITING_ACCOUNTING':
                    if queue is None: queue=live_queue()
                    require(r['id'] not in queue, f'Archived run {r["id"]} is live again; inspect before submitting')
                    continue
                require(r['state'] in SUCCESS or is_failure(r), f'{r["name"]} already has an unresolved/active run {r["id"]}; sync or explicitly use --allow-active')

    def submit(self, notify=print):
        project = self.project
        with project_lock(project):
            self.check_conflicts()
            # Refuse a stale plan if the TOML changed after preview.
            require(project.path.read_text(encoding='utf-8') == project.raw, 'Configuration changed after preview; rebuild the plan')
            if len(self.reuse)==len(self.order):
                notify('All selected runs are reused; nothing submitted.')
                return
            campaign = 'plan-'+datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:12]
            journal = project.journal_dir/'plans'/f'{campaign}.json'
            rev,dirty = provenance(project.root)
            data = {'schema_version':1,'project':str(project.root),'campaign':campaign,'config':project.raw,
                    'config_hash':project.config_hash,'git_commit':rev,'git_dirty':dirty,'order':self.order,
                    'dependencies':self.dependencies,'resolved':self.resolved,'reuse':self.reuse,'results':{},'state':'SUBMITTING'}
            atomic_json(journal,data)
            ids = dict(self.reuse)
            try:
                for n in self.order:
                    if n in self.reuse:
                        data['results'][n] = {'state':'REUSED','id':ids[n]}
                        atomic_json(journal,data)
                        continue
                    spec = dict(self.resolved[n]['spec'])
                    # Reused runs are already confirmed successful; their IDs may no longer be
                    # known to slurmctld. Keep them in provenance, not in live dependencies.
                    prerequisites = ':'.join(ids[d] for d in self.dependencies[n])
                    spec['dependency'] = dependency([ids[d] for d in self.dependencies[n] if d not in self.reuse])
                    opts = [a for k in FIELDS for a in ('--'+k.replace('_','-'),spec[k])]
                    data['results'][n] = {'state':'SUBMITTING'}
                    atomic_json(journal,data)
                    result = backend('project-job','submit',str(project.root),n,campaign,self.resolved[n]['hash'],
                                     'yes' if self.resolved[n]['progress'] else 'no',project.config_hash,rev,dirty,prerequisites,*opts,cwd=project.root)
                    match = re.search(r'^Submitted job ([0-9]+)$',result,re.M)
                    require(match is not None, 'No confirmed job ID; inspect history before retrying')
                    ids[n] = match.group(1)
                    data['results'][n] = {'state':'SUBMITTED','id':ids[n]}
                    atomic_json(journal,data)
                    notify(f'{n}: {result.strip()}')
                data['state'] = 'SUBMITTED'
            except BaseException as exc:
                data['state'] = 'STOPPED'
                data['error'] = str(exc)
                atomic_json(journal,data)
                raise
            atomic_json(journal,data)
            notify(f'Plan recorded: {journal}')


def dependency(ids):
    return 'afterok:'+':'.join(ids) if ids else ''


@contextmanager
def project_lock(project):
    p = project.journal_dir/'lock'
    p.parent.mkdir(parents=True,exist_ok=True)
    try:
        p.mkdir()
    except FileExistsError:
        raise ProjectError(f'Project submission lock exists: {p}. Inspect pending/uncertain submissions before removing a stale lock.') from None
    try:
        yield
    finally:
        p.rmdir()


def parse_assignments(values, typed=False):
    result = {}
    for v in values:
        require('=' in v, 'Expected NAME=VALUE')
        k,v = v.split('=',1)
        require(k not in result, f'Duplicate key: {k}')
        if typed:
            parsed = tomllib.loads('value='+v)
            require(set(parsed)=={'value'}, 'Expected a single TOML value')
            result[k] = parsed['value']
        else:
            result[k] = v
        if not typed:
            require(v.isascii() and v.isdigit(), 'Reuse requires a numeric Slurm job ID')
    return result
