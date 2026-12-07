"""Curses frontend. Scheduler refresh runs in a session-local worker only."""
from __future__ import annotations

import curses
from concurrent.futures import ThreadPoolExecutor
import os
import shlex
import signal
import sys
import subprocess
import time
import unicodedata

from registry import register, entries, summaries, remember, last_root
from recovery import cancel_blocked, diagnostics
from model import APP, Plan, Project, ProjectError, backend, status_rows, progress_for, state_dir, read, receipt_summary, plan_journals


def clean(value):
    # External filenames, scheduler data, and config must never inject control sequences.
    return ''.join(c if unicodedata.category(c)[0] != 'C' else ' ' for c in str(value))


def put(win,y,x,value,attr=0):
    h,w = win.getmaxyx()
    if 0<=y<h and 0<=x<w-1:
        try:
            win.addnstr(y,x,clean(value),w-x-1,attr)
        except curses.error:
            pass


def keypress(screen):
    k=screen.getch()
    if k!=27: return k
    # Bracketed paste must not be interpreted as submission shortcuts.
    screen.timeout(40)
    tail=[]
    try:
        for _ in range(5):
            c=screen.getch()
            if c==-1: break
            tail.append(c)
        if tail==list(b'[200~'):
            end=list(b'\x1b[201~'); recent=[]
            screen.timeout(200)
            deadline=time.monotonic()+2
            while time.monotonic()<deadline:
                c=screen.getch()
                if c==-1: continue
                deadline=time.monotonic()+2
                recent=(recent+[c])[-6:]
                if recent==end: break
            return -1
        for c in reversed(tail): curses.ungetch(c)
        return 27
    finally:
        screen.timeout(200)


def paste_mode(enabled):
    sys.stdout.write('\x1b[?2004h' if enabled else '\x1b[?2004l'); sys.stdout.flush()


def modal(screen,title,lines,confirm=False):
    pos=0; lines=list(lines)
    while True:
        h,w=screen.getmaxyx(); screen.erase()
        put(screen,0,0,title,curses.A_BOLD)
        # Wrap lines, including commands, instead of hiding arguments.
        from textwrap import wrap
        display=[part for line in lines for part in (wrap(clean(line), max(1,w-2),replace_whitespace=False) or [''])]
        page=max(1,h-3); pos=max(0,min(pos,max(0,len(display)-page)))
        for y,line in enumerate(display[pos:pos+page],1):
            put(screen,y,0,line)
        put(screen,h-1,0,'j/k scroll | PgUp/PgDn | y confirm | h/q/Esc cancel' if confirm else 'j/k scroll | h/q/Esc/Enter back',curses.A_REVERSE)
        screen.refresh()
        # Input timeout is used by the main loop, not to repaint an idle modal.
        while True:
            k=keypress(screen)
            if k != -1: break
        if k in (ord('q'),ord('h'),curses.KEY_LEFT,27): return False
        if confirm and k==ord('y') and h>=10 and w>=40: return True
        if not confirm and k in (10,13): return False
        if k in (ord('j'),curses.KEY_DOWN): pos+=1
        elif k in (ord('k'),curses.KEY_UP): pos-=1
        elif k==curses.KEY_NPAGE: pos+=page
        elif k==curses.KEY_PPAGE: pos-=page
        elif k==curses.KEY_HOME: pos=0
        elif k==curses.KEY_END: pos=len(display)


def external(screen,args,cwd=None):
    paste_mode(False); curses.def_prog_mode(); curses.endwin()
    try:
        return subprocess.run(args,cwd=cwd).returncode
    finally:
        curses.reset_prog_mode(); paste_mode(True); screen.keypad(True); screen.touchwin(); screen.refresh()



def project_picker(screen, current=None):
    items=summaries(entries()); selected=0; offset=0
    preferred=str(current.root) if current else last_root()
    selected=next((i for i,e in enumerate(items) if str(e['root'])==preferred),0)
    while True:
        h,w=screen.getmaxyx(); screen.erase()
        put(screen,0,0,'slurm-tui 0.6.1 | Projects',curses.A_BOLD)
        if h<10 or w<40:
            put(screen,2,0,'Terminal too small. Resize or q to quit.')
        else:
            put(screen,1,0,'Projects /  |  cached completion and active counts')
            page=max(1,h-7); offset=max(0,min(offset,selected)); offset=max(offset,selected-page+1)
            split=w>=100; left=w//2 if split else w-1
            put(screen,2,0,'Projects [focus] >',curses.A_BOLD)
            for y,e in enumerate(items[offset:offset+page],3):
                i=y-3+offset
                label=f'{e["name"]}  {e["completed"]}/{e["total"]}  active:{e["running"]}' if not e['error'] else f'{e["name"]}  UNAVAILABLE'
                put(screen,y,0,label[:left-1],curses.A_REVERSE if i==selected else 0)
            if split and items:
                for y in range(2,h-3): put(screen,y,left,'|')
                preview=items[selected]['project']; x=left+1
                put(screen,2,x,'Experiments (preview)',curses.A_BOLD)
                if preview:
                    for y,name in enumerate(list(preview.experiments)[:page],3): put(screen,y,x,name)
                else: put(screen,3,x,'Configuration unavailable')
            if items:
                e=items[selected]; put(screen,h-3,0,e['error'] or str(e['root']))
            else:
                put(screen,3,0,'No registered projects. Run slurm-tui project register PATH')
                put(screen,4,0,'or slurm-tui project import-history to find saved projects.')
            put(screen,h-2,0,'Register from CLI: slurm-tui project register PATH')
            put(screen,h-1,0,'j/k move | l/Enter open | r reload | q/Esc back',curses.A_REVERSE)
        screen.refresh()
        while True:
            k=keypress(screen)
            if k!=-1: break
        if k in (ord('q'),27): return None
        if k==curses.KEY_RESIZE or h<10 or w<40: continue
        if k in (ord('j'),curses.KEY_DOWN): selected=min(max(0,len(items)-1),selected+1)
        elif k in (ord('k'),curses.KEY_UP): selected=max(0,selected-1)
        elif k in (ord('g'),curses.KEY_HOME): selected=0
        elif k in (ord('G'),curses.KEY_END): selected=max(0,len(items)-1)
        elif k==ord('r'):
            root=items[selected]['root'] if items else None
            items=summaries(entries()); selected=next((i for i,e in enumerate(items) if e['root']==root),0)
        elif k in (ord('l'),curses.KEY_RIGHT,10,13,curses.KEY_ENTER) and items:
            try: return Project.load(items[selected]['root']/'experiments.toml')
            except (ProjectError,OSError,ValueError) as exc: modal(screen,'Project unavailable',[str(exc)])

def run(project):
    if not (os.isatty(0) and os.isatty(1)):
        raise ProjectError('Project TUI needs an interactive terminal (SSH -t).')
    def stop(signum, _frame):
        raise SystemExit(128+signum)
    old={sig:signal.signal(sig,stop) for sig in (signal.SIGTERM,signal.SIGHUP)}
    try:
        curses.wrapper(interface,project)
    finally:
        for sig,handler in old.items(): signal.signal(sig,handler)
        paste_mode(False)


def interface(screen,project):
    try: curses.curs_set(0)
    except curses.error: pass
    curses.set_escdelay(50)
    screen.keypad(True); screen.timeout(200); paste_mode(True)
    colors={}
    if curses.has_colors():
        try:
            curses.use_default_colors()
            for i,(name,color) in enumerate([('success',curses.COLOR_GREEN),('failure',curses.COLOR_RED),('waiting',curses.COLOR_YELLOW)],1):
                curses.init_pair(i,color,-1); colors[name]=curses.color_pair(i)
        except curses.error: pass
    if project is None:
        project=project_picker(screen)
        if project is None: return
    register(project); remember(project)
    pool=ThreadPoolExecutor(max_workers=1)
    future=None; last=time.monotonic(); refresh=max(15,int(os.environ.get('SLURM_TUI_REFRESH','30'))) if os.environ.get('SLURM_TUI_REFRESH','30').isdigit() else 30
    rows=status_rows(project); selected=0; offset=0; marked=set(); reuse={}; focus=0; detail_offset=0
    run_key=None; run_offset=0
    run_cursors={}; project_cursors={}
    sequential=False; notice='Cached state; r refreshes Slurm. No automatic retries.'; dirty=True
    def reload():
        return status_rows(project)
    def sync():
        error=''
        try:
            backend('sync')
        except ProjectError as e:
            error=str(e)
        return status_rows(project),error
    def refresh_now():
        nonlocal future,last,notice
        if future is None:
            future=pool.submit(sync); last=time.monotonic(); notice='Refreshing Slurm in this session...'
    def selected_row():
        return rows[selected] if rows and 0<=selected<len(rows) else None
    def selected_run():
        row=selected_row(); runs=row['runs'] if row else []
        return next((r for r in runs if r['record']==run_key),None) if run_key else (runs[0] if runs else None)
    def save_run_cursor():
        row=selected_row(); active=selected_run()
        if row and active and run_key: run_cursors[row['name']]=active['record']
    def restore_run_cursor():
        nonlocal run_key,run_offset,detail_offset
        row=selected_row(); saved=run_cursors.get(row['name']) if row else None
        run_key=saved if row and any(a['record']==saved for a in row['runs']) else None
        run_offset=detail_offset=0
    def change_rows(new):
        nonlocal rows, selected, run_key
        old=selected_row(); old_run=selected_run(); rows=new
        selected=next((i for i,r in enumerate(rows) if old and r['name']==old['name']),min(selected,max(0,len(rows)-1)))
        if not old or not selected_row() or old['name']!=selected_row()['name']: restore_run_cursor()
        elif old_run and (run_key or focus in (1,2)):
            run_key=old_run['record'] if any(a['record']==old_run['record'] for a in selected_row()['runs']) else None
    def draw():
        nonlocal offset, run_offset
        h,w=screen.getmaxyx(); screen.erase()
        put(screen,0,0,f'slurm-tui 0.6.1 | Project: {project.name}',curses.A_BOLD)
        if h<10 or w<40:
            put(screen,2,0,'Terminal too small. Resize or q to quit.')
            screen.refresh(); return
        crumbs=['Projects',project.name]
        row=selected_row(); active=selected_run()
        if focus in (2,1) and row: crumbs.append(row['name'])
        if focus==1 and active: crumbs.append('Run '+(active['id'] or active['record']))
        put(screen,1,0,' / '.join(crumbs),curses.A_BOLD)
        put(screen,3,0,str(project.root)+' | Sync: '+(read(state_dir()/'cache/sync.time') or 'never'))
        count=sum(r['state']=='COMPLETED' for r in rows if r['name'] in project.experiments)
        put(screen,2,0,f'{count}/{len(project.experiments)} completed | marked {len(marked)} | reuse {len(reuse)} | mode: {"sequential" if sequential else "Slurm dependencies"}')
        page=max(1,h-7); offset=max(0,min(offset,selected)); offset=max(offset,selected-page+1)
        wide=w>=125; split=w>=100; left=min(38,w//3) if wide else min(48,w//2) if split else w-1
        runs_left=left+1 if wide or (split and focus==0) else 0
        runs_width=min(34,w//4) if wide else w-runs_left-1 if split and focus==0 else left if split and focus==2 else w-1
        show_runs=wide or focus==2 or (split and focus==0)
        if wide or focus==0:
            put(screen,4,0,'Experiments' + (' [focus]' if focus==0 else '') + ' >',curses.A_BOLD)
            for y,r in enumerate(rows[offset:offset+page],5):
                i=y-5+offset; name_width=max(10,min(24,left-19)); label=f'{"=" if r["name"] in reuse else "*" if r["name"] in marked else " "} {r["name"]:<{name_width}.{name_width}} {"Acct pending" if r["display_state"]=="AWAITING_ACCOUNTING" else r["display_state"]}'
                kind='success' if r['state'] in {'COMPLETED','RUNNING'} else 'failure' if r['state'] in {'FAILED','TIMEOUT','OUT_OF_MEMORY','SUBMISSION_UNCERTAIN'} else 'waiting' if r['state'].startswith(('BLOCKED','PENDING','SUBMITTED','AWAITING_ACCOUNTING')) else ''
                put(screen,y,0,label[:left-1],colors.get(kind,0) | ((curses.A_REVERSE if focus==0 else curses.A_BOLD) if i==selected else 0))
        if show_runs:
            if runs_left:
                for y in range(4,h-2): put(screen,y,left,'|')
            put(screen,4,runs_left,'Run history'+(' [focus]' if focus==2 else '')+' >',curses.A_BOLD)
            row=selected_row(); runs=row['runs'] if row else []; active=selected_run()
            ix=next((i for i,a in enumerate(runs) if active and a['record']==active['record']),0)
            run_offset=max(0,min(run_offset,ix)); run_offset=max(run_offset,ix-page+1)
            for y,a in enumerate(runs[run_offset:run_offset+page],5):
                label=f'{a["id"] or "?"} {a["state"]}' + (' [archived]' if a['archive'] else '')
                put(screen,y,runs_left,label[:runs_width-1],(curses.A_REVERSE if focus==2 else curses.A_BOLD) if active and y-5+run_offset==ix else 0)
            if not runs: put(screen,5,runs_left,'No recorded runs')
        if wide or (split and focus==2) or focus==1:
            x=runs_left+runs_width+1 if wide else left+1 if split and focus==2 else 0
            if x:
                for y in range(4,h-2): put(screen,y,x-1,'|')
            put(screen,4,x,'Selected experiment / Run details' + (' [focus]' if focus==1 else ''),curses.A_BOLD)
            r=selected_row(); lines=[]
            if r:
                n=r['name']; exp=project.experiments.get(n)
                lines=[n, 'Latest: '+r['display_state'], 'Prerequisites: '+(', '.join(exp.get('depends_on',[])) or 'none') if exp is not None else 'Definition removed']
                if exp is not None:
                    vals={**project.defaults,**exp}
                    lines += ['Definition: '+str(vals.get('command','')), f'Defined CPUs: {vals.get("cpus","default")} | Memory: {vals.get("memory","default")}']
                if selected_run():
                    a=selected_run(); lines += [f'Job: {a["id"] or "unconfirmed"} | {a["state"]}',f'Elapsed: {a["elapsed"]} | Exit: {a["exit"]}', 'Saved command: '+read(a['path']/'spec/command'), 'Saved CPUs: '+read(a['path']/'spec/cpus')+' | Memory: '+read(a['path']/'spec/memory'), 'End: '+a['end']]
                    lines += ['Status source: '+a['source'], 'Observed: '+(a['observed'] or '-')]
                    if a['archive']: lines += ['Archived: '+a['archive']['reason'], 'Scheduler evidence unchanged.']
                    if a['receipt']:
                        lines += ['Local: '+receipt_summary(a['receipt']), 'Receipt is not scheduler confirmation.']
                    if a==r['latest'] and r['blocked']: lines += ['Blocking evidence: '+', '.join(r['blocked'])]
                    progress=progress_for(a)
                    if progress:
                        done,total,message=progress; lines += [f'Progress: {done}/{total} ({100*done/total:.1f}%)',message]
                    lines+=['Selected run: '+a['record'], 'Submitted: '+a['submitted']]
            for y,line in enumerate(lines[detail_offset:detail_offset+page],5): put(screen,y,x,line)
        active=selected_run()
        context=(' | Run '+(active['id'] or active['record'])) if active and focus==0 else ''
        put(screen,h-2,0,notice+context)
        put(screen,h-1,0,('h Projects | l Runs | jk move | s submit | a all | ? help | q' if focus==0 else 'h Experiments | l Details | jk move | o/x logs | ? help | q' if focus==2 else 'h Runs | jk scroll | o/x logs | H saved run | ? help | q'),curses.A_REVERSE)
        screen.refresh()
    try:
        while True:
            if future is not None and future.done():
                try:
                    new,error=future.result(); change_rows(new)
                    notice='Refresh incomplete; available evidence updated: '+error if error else 'Slurm synchronized.'
                except (ProjectError,OSError,ValueError) as e: notice='Refresh failed; cached state kept: '+str(e)
                future=None; dirty=True
            if future is None and time.monotonic()-last>=refresh:
                refresh_now(); dirty=True
            if dirty: draw(); dirty=False
            k=keypress(screen)
            if k==-1: continue
            if k in (ord('q'),27): break
            if k==curses.KEY_RESIZE: dirty=True; continue
            h,w=screen.getmaxyx()
            if h<10 or w<40: continue
            dirty=True
            row=selected_row()
            # h/l traverse hierarchy without wrapping. At experiment level h opens the parent project list.
            if k in (ord('h'),curses.KEY_LEFT) and focus==0: k=ord('P')
            if k in (ord('l'),curses.KEY_RIGHT,10,13,curses.KEY_ENTER):
                if focus==0 and row:
                    active=selected_run(); run_key=active['record'] if active else None
                    save_run_cursor(); focus=2; detail_offset=0
                elif focus==2 and selected_run():
                    run_key=selected_run()['record']; save_run_cursor(); focus=1; detail_offset=0
                elif focus==2: notice='No recorded runs to inspect.'
            elif k in (ord('h'),curses.KEY_LEFT):
                focus=2 if focus==1 else 0; detail_offset=0
            elif k in (9,curses.KEY_BTAB):
                focus=(0,2,1)[((0,2,1).index(focus)+(1 if k==9 else -1))%3]; detail_offset=0
                if focus==1 and not selected_run(): focus=2
            elif k in (ord('1'),ord('2'),ord('3')):
                focus={ord('1'):0,ord('2'):2,ord('3'):1}[k]; detail_offset=0
                if focus==1 and not selected_run(): focus=2
            elif k in (ord('j'),curses.KEY_DOWN,ord('k'),curses.KEY_UP,curses.KEY_NPAGE,curses.KEY_PPAGE,curses.KEY_HOME,curses.KEY_END,ord('g'),ord('G')):
                delta={ord('j'):1,curses.KEY_DOWN:1,ord('k'):-1,curses.KEY_UP:-1,curses.KEY_NPAGE:max(1,h-7),curses.KEY_PPAGE:-max(1,h-7),ord('g'):-10**6,curses.KEY_HOME:-10**6,ord('G'):10**6,curses.KEY_END:10**6}[k]
                if focus==0:
                    new=max(0,min(max(0,len(rows)-1),selected+delta))
                    if new!=selected:
                        save_run_cursor(); selected=new; restore_run_cursor()
                    detail_offset=0
                elif focus==2 and row and row['runs']:
                    runs=row['runs']; active=selected_run(); ix=next((i for i,a in enumerate(runs) if active and a['record']==active['record']),0)
                    run_key=runs[max(0,min(len(runs)-1,ix+delta))]['record']; save_run_cursor(); detail_offset=0
                elif focus==1: detail_offset=max(0,min(20,detail_offset+delta))
            elif k==ord(' ') and row and row['name'] in project.experiments:
                n=row['name']; marked.symmetric_difference_update({n})
            elif k==ord('u') and row and row['name'] in project.experiments:
                n=row['name']
                if n in reuse: del reuse[n]; notice=f'Reuse removed: {n}'
                else:
                    candidates=[selected_run()] if focus in (1,2) else row['runs']
                    successful=next((a for a in candidates if a and a['state']=='COMPLETED' and a['exit']=='0:0' and a['hash'] and not a['archive']),None)
                    if successful:
                        reuse[n]=successful['id']; notice=f'Reuse requested: {n} job {successful["id"]}; plan verifies matching spec.'
                    else: notice='No reusable successful project run.'
            elif k==ord('P'):
                if future is not None: notice='Wait for synchronization before switching.'; continue
                new=project_picker(screen,project)
                if new is not None and new.root==project.root:
                    changed=new.raw!=project.raw
                    project=register(new); marked.intersection_update(project.experiments)
                    if changed: reuse.clear()
                    change_rows(reload()); notice='Project reloaded.' if changed else 'Returned to '+project.name
                elif new is not None:
                    if (marked or reuse) and not modal(screen,'Switch project?',['Discard current marked experiments and reuse selections?'],confirm=True): continue
                    save_run_cursor()
                    project_cursors[str(project.root)]=(row['name'] if row else None,dict(run_cursors))
                    project=register(new); remember(project); rows=status_rows(project)
                    name,run_cursors=project_cursors.get(str(project.root),(None,{}))
                    selected=next((i for i,r in enumerate(rows) if r['name']==name),0)
                    offset=focus=0; restore_run_cursor(); marked.clear(); reuse.clear(); sequential=False
                    notice='Project switched: '+project.name
            elif k==ord('m'): sequential=not sequential
            elif k==ord('r'): refresh_now()
            elif k==ord('I'):
                modal(screen,'Synchronization diagnostics',diagnostics(project))
            elif k==ord('c') and selected_run():
                if future is not None: notice='Wait for synchronization.'; continue
                target=selected_run(); jid=target['id']
                if modal(screen,'Cancel blocked job?',[f'Job {jid or "unconfirmed"}', 'Only a live pending job with DependencyNeverSatisfied can be cancelled.','No other job will be affected.'],confirm=True):
                    try: notice=cancel_blocked(project,target['record'])
                    except (ProjectError,OSError,ValueError) as e: modal(screen,'Cancellation unavailable',[str(e)])
            elif k==ord('J'):
                lines=[]
                for f,data in plan_journals(project):
                    results=data['results']; order=data['order']
                    count=sum(isinstance(v,dict) and v.get('state') in {'SUBMITTED','REUSED'} for v in results.values())
                    lines += [f'{f.stem}: {data["state"]} ({count}/{len(order)})']
                    for n in order:
                        value=results.get(n,{})
                        lines.append(f'  {n}: {value.get("state","NOT_SUBMITTED")} {value.get("id","")}')
                    if data.get('error'): lines.append('  Error: '+str(data['error']))
                    lines.append(str(f))
                modal(screen,'Recent submission journals',lines or ['No saved plans.'])
            elif k==ord('?'):
                modal(screen,'Project help',['h/Left: parent (details > runs > experiments > projects). l/Right/Enter: open selected item. P: project list. 1 experiments / 2 run history / 3 details. Tab: alternate pane shortcut. j/k: move or scroll. Space: mark experiments. v: preview selected plan. s/R: preview and explicitly submit selected/marked experiments. a: review/submit ALL experiments. J: recent submission journals. I: synchronization diagnostics. c: confirm cancellation of a blocked pending job. CLI archive/restore handles unresolved records. m: toggle sequential mode.','Selected experiments include prerequisites as NEW runs. u toggles reuse of the selected successful run in history/details, or latest successful run in the experiment pane (plan verifies configuration). CLI --reuse selects an exact job ID. No automatic retry.','e: edit experiments.toml using EDITOR. o/x: selected run stdout/stderr. H: full saved run details. E: edit the selected historical run in the original Bash editor. L: original Bash TUI. r: sync. q: quit.'])
            elif k in (ord('v'),ord('s'),ord('R'),ord('a')):
                if future is not None:
                    notice='Wait for current synchronization before planning.'; continue
                try:
                    names=[] if k==ord('a') else [n for n in project.experiments if n in marked] or ([row['name']] if row else [])
                    if not names and k!=ord('a'): raise ProjectError('Select an experiment first')
                    order=project.order(names,sequential)[0]
                    plan=Plan.build(project,names,sequential,reuse={n:jid for n,jid in reuse.items() if n in order})
                    scope='ALL experiments' if k==ord('a') else 'selected/marked experiments and prerequisites'
                    if modal(screen,'Review submission plan',[f'Scope: {scope}',*plan.lines()],confirm=k!=ord('v')):
                        # No hidden background submissions: show all scheduler acknowledgements.
                        screen.erase(); put(screen,0,0,'Submitting confirmed plan...'); screen.refresh()
                        messages=[]
                        try:
                            plan.submit(messages.append); notice=f'Plan submitted: {len(plan.order)-len(plan.reuse)} new, {len(plan.reuse)} reused. J for journals.'; marked.clear(); reuse.clear()
                        except (ProjectError,OSError,ValueError) as e:
                            notice='Plan stopped. Inspect history before retrying.'; messages.append(str(e))
                        modal(screen,'Submission result',messages)
                        change_rows(reload())
                except (ProjectError,OSError,ValueError) as e:
                    modal(screen,'Cannot build plan',[str(e)]); notice='No jobs submitted.'
            elif k==ord('e'):
                if future is not None: notice='Wait for current synchronization.'; continue
                try:
                    editor=shlex.split(os.environ.get('EDITOR') or 'vi'); rc=external(screen,[*editor,str(project.path)],project.root)
                    if rc: notice=f'Editor exited {rc}; reload attempted.'
                    new=Project.load(project.path); project=register(new); marked.intersection_update(new.experiments); reuse.clear(); change_rows(reload()); notice='Project definition reloaded.'
                except (ProjectError,OSError,ValueError) as e: modal(screen,'Configuration error; previous view kept',[str(e)]); notice='Fix experiments.toml before submitting.'
            elif k==ord('L'):
                if future is not None: notice='Wait for current synchronization.'; continue
                external(screen,[str(APP),'bash'],project.root); change_rows(reload())
            elif k in (ord('o'),ord('x'),ord('H'),ord('E')) and row:
                latest=selected_run()
                if not latest: notice='No recorded run for this experiment.'; continue
                try:
                    if k==ord('E'):
                        if future is not None: notice='Wait for current synchronization.'; continue
                        external(screen,[str(APP),'edit',latest['record']],project.root); change_rows(reload())
                    elif k in (ord('o'),ord('x')):
                        path=backend('log',latest['record'],'out' if k==ord('o') else 'err').strip()
                        from pathlib import Path
                        with Path(path).open('rb') as f:
                            # Keep UI memory bounded; last 64 KiB only.
                            f.seek(0,2); f.seek(max(0,f.tell()-65536)); text=f.read().decode(errors='replace')
                        modal(screen,'Log tail (up to 64 KiB)',text.splitlines())
                    else: modal(screen,'Selected saved run',backend('show',latest['record']).splitlines())
                except (ProjectError,OSError,ValueError) as e: modal(screen,'Operation unavailable',[str(e)])
            else: dirty=False
    finally:
        # No daemon; an in-flight sync is allowed to finish to preserve its lock.
        pool.shutdown(wait=True,cancel_futures=True)
