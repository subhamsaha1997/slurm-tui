"""Optional project command line and curses entry point (Python 3.11+)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import tomllib

# -I intentionally excludes the script directory; import only our own modules.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from model import Project, ProjectError, Plan, backend, parse_assignments, status_rows, records, progress_for, read, receipt_summary

from recovery import archive, restore, cancel_blocked, diagnostics
from registry import register, unregister, entries, import_history, config_path, summaries

EXAMPLE = '''schema_version = 1

[project]
name = "My research project"

[defaults]
directory = "."
partition = "mit_normal"
cpus = 2
memory = "4G"
time = "01:00:00"
requeue = false
progress = false
# environment = "research"  # existing slurm-tui environment profile

[experiments.baseline]
description = "Replace with your baseline command"
command = "hostname; date"

[experiments.proposed]
command = "hostname; date"
cpus = 4

[experiments.validation]
command = "echo validation"
depends_on = ["baseline", "proposed"]
'''


def parser():
    p = argparse.ArgumentParser(prog='slurm-tui project', description='Declarative experiments; no automatic retries.')
    p.add_argument('--file', type=Path, help='Explicit experiments.toml (otherwise search parents)')
    sub = p.add_subparsers(dest='action', required=True)
    sub.add_parser('init', help='Create example experiments.toml in current directory')
    sub.add_parser('doctor', help='Check project runtime without submitting jobs')
    sub.add_parser('list', help='List declared experiments')
    sub.add_parser('workspace', help='Browse registered projects from any directory')
    sub.add_parser('projects', help='List registered projects and cached summaries')
    index = sub.add_parser('index', help='Inspect or rebuild the local workspace cache (no Slurm calls)')
    index.add_argument('--rebuild', action='store_true', help='Re-read all authoritative local run records')
    sub.add_parser('import-history', help='Register existing projects from saved run records')
    add = sub.add_parser('register', help='Register a project directory or experiments.toml')
    add.add_argument('path', nargs="?", type=Path)
    remove = sub.add_parser('unregister', help='Remove registry entry only; keep all run records')
    remove.add_argument('path', type=Path)
    remove.add_argument('--yes', action='store_true')
    sub.add_parser('tui', help='Open the curses project interface')
    sub.add_parser('plans', help='List saved submission plans')
    sub.add_parser('diagnostics', help='Show cached synchronization evidence without scheduler calls')
    for action in ('archive','restore','cancel-blocked'):
        rec = sub.add_parser(action, help='Explicit recovery of a project run')
        rec.add_argument('job', help='Exact job ID or record key')
        rec.add_argument('--yes', action='store_true', help='Confirm the recovery action')
        if action=='archive': rec.add_argument('--reason', required=True)
    status = sub.add_parser('status', help='Show cached project run status')
    status.add_argument('--refresh', action='store_true', help='Sync with Slurm before displaying')
    status.add_argument('--json', action='store_true')
    notebook=sub.add_parser('notebook',help='Read or annotate a saved run without modifying its specification')
    notebook.add_argument('job');nb=notebook.add_mutually_exclusive_group();nb.add_argument('--note');nb.add_argument('--add-tag');nb.add_argument('--remove-tag');nb.add_argument('--artifact');nb.add_argument('--remove-artifact');nb.add_argument('--paper-result',choices=['yes','no']);notebook.add_argument('--json',action='store_true')
    report=sub.add_parser('report',help='Export a Markdown research report to stdout')
    report.add_argument('jobs',nargs='*');report.add_argument('--paper-only',action='store_true')
    usage=sub.add_parser('usage',help='View cached resource evidence or explicitly query Slurm')
    usage.add_argument('job');usage.add_argument('--refresh',action='store_true');usage.add_argument('--json',action='store_true')
    cmp=sub.add_parser('compare',help='Compare two exact saved runs; no scheduler calls')
    cmp.add_argument('left');cmp.add_argument('right');cmp.add_argument('--format',choices=['table','json','csv','markdown'],default='table');cmp.add_argument('--changed-only',action='store_true')
    runs = sub.add_parser('runs', help='Show all recorded project runs (including removed definitions)')
    runs.add_argument('name', nargs='?')
    for action in ('plan','run'):
        s = sub.add_parser(action, help='Preview a plan' if action=='plan' else 'Preview or submit a plan')
        s.add_argument('names', nargs='*', help='Experiment names; default all; includes prerequisites')
        s.add_argument('--sequential', action='store_true', help='Add success dependency between each planned job')
        s.add_argument('--reuse', action='append', default=[], metavar='NAME=JOB_ID', help='Explicitly reuse a matching successful run')
        s.add_argument('--set', action='append', default=[], metavar='FIELD=TOML_VALUE', help='Override a single selected experiment')
        s.add_argument('--allow-active', action='store_true', help='Allow another run while a prior run is active')
        if action=='run':
            s.add_argument('--yes', action='store_true', help='Actually submit; default preview only')
    return p


def main():
    p = parser(); args = p.parse_args()
    if args.action == 'doctor':
        print(f'Python: {sys.version.split()[0]} ({sys.executable})\nTOML parser: available')
        try:
            import curses
            print(f'curses: available ({getattr(curses,"ncurses_version","version unknown")})')
        except ImportError:
            print('curses unavailable; project CLI still works; use slurm-tui bash for legacy TUI')
        return 0
    if args.action=='workspace':
        from tui import run
        run(None)
        return 0
    if args.action=='index':
        from index import RunIndex
        from time import perf_counter
        start=perf_counter(); cached=RunIndex.load()
        if args.rebuild: cached=RunIndex.refresh(cached,force=True)
        if cached is None:
            print('No valid cached index. Open the workspace or run project index --rebuild.')
        else:
            print(f'Index: {RunIndex.cache_path()}')
            print(f'Indexed records: {len(cached.items)}; projects with runs: {len(cached.by_root)}')
            print(f'{"Rebuild" if args.rebuild else "Cache load"}: {1000*(perf_counter()-start):.1f} ms')
            print('Display cache only; authoritative run records and scheduler state unchanged.')
        return 0
    if args.action=='projects':
        print('name\tcompleted/total\tactive\troot\tstatus')
        for e in summaries(entries()):
            print(f'{e["name"]}\t{e["completed"]}/{e["total"]}\t{e["running"]}\t{e["root"]}\t{e["error"] or "available"}')
        return 0
    if args.action=='register':
        project=register(Project.load(config_path(args.path) if args.path else args.file))
        print(f'Registered {project.name}: {project.root}')
        return 0
    if args.action=='unregister':
        if not args.yes: raise ProjectError('Explicit --yes required; no action taken')
        print(f'Unregistered {unregister(args.path)}; all job records preserved.')
        return 0
    if args.action=='import-history':
        count, skipped=import_history()
        print(f'Registered or refreshed {count} projects.')
        for root,error in skipped: print(f'Skipped {root}: {error}',file=sys.stderr)
        return 0
    if args.action=='init':
        path = args.file or Path.cwd()/'experiments.toml'
        if path.name != 'experiments.toml':
            raise ProjectError('Configuration filename must be experiments.toml')
        with path.open('x', encoding='utf-8') as f:
            f.write(EXAMPLE)
        register(Project.load(path))
        print(f'Created {path}. Edit before submitting.')
        return 0
    project = Project.load(args.file)
    if args.action == 'diagnostics':
        print('\n'.join(diagnostics(project)))
    elif args.action in {'archive','restore','cancel-blocked'}:
        if not args.yes:
            raise ProjectError('Explicit --yes required; no action taken')
        action={'archive':archive,'restore':restore,'cancel-blocked':cancel_blocked}[args.action]
        print(action(project,args.job,args.reason) if args.action=='archive' else action(project,args.job))
    elif args.action == 'list':
        for n in project.order([])[0]:
            print(n+'\t'+', '.join(project.experiments[n].get('depends_on', [])))
    elif args.action == 'status':
        refresh_error = False
        if args.refresh:
            try:
                backend('sync')
            except ProjectError as exc:
                print(f'Refresh incomplete; showing available evidence: {exc}',file=sys.stderr)
                refresh_error = True
        rows = status_rows(project)
        if args.json:
            print(json.dumps(rows,default=str,indent=2))
        else:
            print('experiment\tstate\tjob_id\telapsed\tprogress\truns\tsource\tlocal_receipt\tdisplay_state')
            for r in rows:
                latest = r['latest'] or {}
                prog = progress_for(latest) if latest else None
                print('\t'.join([r['name'],r['state'],latest.get('id') or '-',latest.get('elapsed') or '-',
                                f'{prog[0]}/{prog[1]}' if prog else '-',str(len(r['runs'])),latest.get('source','-'),receipt_summary(latest.get('receipt')),r['display_state']]))
        if refresh_error:
            return 1
    elif args.action=='notebook':
        from notebook import load,update,lines
        from recovery import select_run
        action=next(((k,getattr(args,k.replace('-','_'))) for k in ('note','add-tag','remove-tag','artifact','remove-artifact','paper-result') if getattr(args,k.replace('-','_')) is not None),None)
        if action:
            k,v=action;data=update(project,args.job,k,v=='yes' if k=='paper-result' else v)
        else:data=load(project,select_run(project,args.job))
        print(json.dumps(data,indent=2,ensure_ascii=True) if args.json else '\n'.join(lines(data)))
    elif args.action=='report':
        from notebook import report
        print(report(project,args.jobs,args.paper_only))
    elif args.action=='usage':
        from resources import query,cached,render
        from recovery import select_run
        data=query(project,args.job) if args.refresh else cached(project,select_run(project,args.job))
        print(json.dumps(data,indent=2) if args.json else render(data))
    elif args.action=='compare':
        from comparison import compare,render
        print(render(compare(project,args.left,args.right),args.format,args.changed_only))
    elif args.action=='runs':
        print('experiment\tjob_id\tstate\tsubmitted\tend\trecord')
        for r in records(project):
            if args.name is None or r['name']==args.name:
                print('\t'.join(str(r[k] or '-') for k in ('name','id','state','submitted','end','record')))
    elif args.action=='plans':
        print('campaign\tstate\tsubmitted/reused\ttotal\tjournal')
        for f in sorted((project.journal_dir/'plans').glob('*.json'),reverse=True):
            data = json.loads(read(f))
            print(f'{data["campaign"]}\t{data["state"]}\t{sum(r["state"] in {"SUBMITTED","REUSED"} for r in data["results"].values())}\t{len(data["order"])}\t{f}')
    elif args.action in {'run','plan'}:
        plan = Plan.build(project,args.names,args.sequential,parse_assignments(args.set,True),parse_assignments(args.reuse),args.allow_active)
        for line in plan.lines():
            print(line)
        if getattr(args,'yes',False):
            register(project)
            plan.submit()
    elif args.action=='tui':
        from tui import run
        run(register(project))
    return 0


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except (ProjectError, OSError, ValueError, tomllib.TOMLDecodeError, ImportError) as exc:
        print(f'Error: {exc}',file=sys.stderr)
        raise SystemExit(1)
    except KeyboardInterrupt:
        print('\nInterrupted. Inspect any submitted runs before trying again.',file=sys.stderr)
        raise SystemExit(130)
