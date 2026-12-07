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
        put(screen,h-1,0,'j/k scroll | PgUp/PgDn | y confirm | q/Esc cancel' if confirm else 'j/k scroll | q/Esc/Enter back',curses.A_REVERSE)
        screen.refresh()
        # Input timeout is used by the main loop, not to repaint an idle modal.
        while True:
            k=keypress(screen)
            if k != -1: break
        if k in (ord('q'),27): return False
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
    pool=ThreadPoolExecutor(max_workers=1)
    future=None; last=time.monotonic(); refresh=max(15,int(os.environ.get('SLURM_TUI_REFRESH','30'))) if os.environ.get('SLURM_TUI_REFRESH','30').isdigit() else 30
    rows=status_rows(project); selected=0; offset=0; marked=set(); reuse={}; focus=0; detail_offset=0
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
    def change_rows(new):
        nonlocal rows, selected
        old=selected_row(); rows=new
        selected=next((i for i,r in enumerate(rows) if old and r['name']==old['name']),min(selected,max(0,len(rows)-1)))
    def draw():
        nonlocal offset
        h,w=screen.getmaxyx(); screen.erase()
        put(screen,0,0,f'slurm-tui 0.5.2 | Project: {project.name}',curses.A_BOLD)
        if h<10 or w<40:
            put(screen,2,0,'Terminal too small. Resize or q to quit.')
            screen.refresh(); return
        put(screen,1,0,str(project.root))
        count=sum(r['state']=='COMPLETED' for r in rows if r['name'] in project.experiments)
        put(screen,3,0,'Last successful sync: '+(read(state_dir()/'cache/sync.time') or 'never'))
        put(screen,2,0,f'{count}/{len(project.experiments)} completed | marked {len(marked)} | reuse {len(reuse)} | mode: {"sequential" if sequential else "Slurm dependencies"}')
        page=max(1,h-7); offset=max(0,min(offset,selected)); offset=max(offset,selected-page+1)
        split=w>=100; left=min(48,w//2) if split else w-1
        if split or focus==0:
            put(screen,4,0,'Experiments' + (' [focus]' if focus==0 else ''),curses.A_BOLD)
            for y,r in enumerate(rows[offset:offset+page],5):
                i=y-5+offset; label=f'{"=" if r["name"] in reuse else "*" if r["name"] in marked else " "} {r["name"]:20.20} {"Accounting pending" if r["display_state"]=="AWAITING_ACCOUNTING" else r["display_state"]}'
                kind='success' if r['state'] in {'COMPLETED','RUNNING'} else 'failure' if r['state'] in {'FAILED','TIMEOUT','OUT_OF_MEMORY','SUBMISSION_UNCERTAIN'} else 'waiting' if r['state'].startswith(('BLOCKED','PENDING','SUBMITTED','AWAITING_ACCOUNTING')) else ''
                put(screen,y,0,label[:left-1],colors.get(kind,0) | (curses.A_REVERSE if i==selected else 0))
        if split or focus==1:
            x=left+1 if split else 0
            if split:
                for y in range(4,h-2): put(screen,y,left,'|')
            put(screen,4,x,'Selected experiment' + (' [focus]' if focus else ''),curses.A_BOLD)
            r=selected_row(); lines=[]
            if r:
                n=r['name']; exp=project.experiments.get(n)
                lines=[n, r['display_state'], 'Prerequisites: '+(', '.join(exp.get('depends_on',[])) or 'none') if exp is not None else 'Definition removed']
                if exp is not None:
                    vals={**project.defaults,**exp}
                    lines += ['Command: '+str(vals.get('command','')), f'CPUs: {vals.get("cpus","default")} | Memory: {vals.get("memory","default")}', str(vals.get('description',''))]
                if r['latest']:
                    a=r['latest']; lines += [f'Job: {a["id"] or "unconfirmed"} | Elapsed: {a["elapsed"]}',f'Exit: {a["exit"]} | End: {a["end"]}']
                    lines += ['Status source: '+a['source'], 'Observed: '+(a['observed'] or '-')]
                    if a['archive']: lines += ['Archived: '+a['archive']['reason'], 'Scheduler evidence unchanged.']
                    if a['receipt']:
                        lines += ['Local: '+receipt_summary(a['receipt']), 'Receipt is not scheduler confirmation.']
                    if r['blocked']: lines += ['Blocking evidence: '+', '.join(r['blocked'])]
                    progress=progress_for(a)
                    if progress:
                        done,total,message=progress; lines += [f'Progress: {done}/{total} ({100*done/total:.1f}%)',message]
                    lines+=['Recent runs:']+[f'{a["id"] or "?"} {a["state"]} {a["submitted"]}' for a in r['runs'][:8]]
            for y,line in enumerate(lines[detail_offset:detail_offset+page],5): put(screen,y,x,line)
        put(screen,h-2,0,notice)
        put(screen,h-1,0,'Tab pane | jk move | Space mark | u reuse | v plan | s selected | a all | J plans | I diag | c cancel | r refresh | ? help | q',curses.A_REVERSE)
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
            if k in (9,curses.KEY_BTAB,ord('h'),ord('l')): focus=1-focus; detail_offset=0
            elif k in (ord('j'),curses.KEY_DOWN,ord('k'),curses.KEY_UP,curses.KEY_NPAGE,curses.KEY_PPAGE,curses.KEY_HOME,curses.KEY_END,ord('g'),ord('G')):
                delta={ord('j'):1,curses.KEY_DOWN:1,ord('k'):-1,curses.KEY_UP:-1,curses.KEY_NPAGE:max(1,h-7),curses.KEY_PPAGE:-max(1,h-7),ord('g'):-10**6,curses.KEY_HOME:-10**6,ord('G'):10**6,curses.KEY_END:10**6}[k]
                if focus==0: selected=max(0,min(max(0,len(rows)-1),selected+delta)); detail_offset=0
                else: detail_offset=max(0,min(20,detail_offset+delta))
            elif k==ord(' ') and row and row['name'] in project.experiments:
                n=row['name']; marked.symmetric_difference_update({n})
            elif k==ord('u') and row and row['name'] in project.experiments:
                n=row['name']
                if n in reuse: del reuse[n]; notice=f'Reuse removed: {n}'
                else:
                    successful=next((a for a in row['runs'] if a['state']=='COMPLETED' and a['exit']=='0:0' and a['hash'] and not a['archive']),None)
                    if successful:
                        reuse[n]=successful['id']; notice=f'Reuse requested: {n} job {successful["id"]}; plan verifies matching spec.'
                    else: notice='No reusable successful project run.'
            elif k==ord('m'): sequential=not sequential
            elif k==ord('r'): refresh_now()
            elif k==ord('I'):
                modal(screen,'Synchronization diagnostics',diagnostics(project))
            elif k==ord('c') and row and row['latest']:
                if future is not None: notice='Wait for synchronization.'; continue
                jid=row['latest']['id']
                if modal(screen,'Cancel blocked job?',[f'Job {jid or "unconfirmed"}', 'Only a live pending job with DependencyNeverSatisfied can be cancelled.','No other job will be affected.'],confirm=True):
                    try: notice=cancel_blocked(project,row['latest']['record'])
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
                modal(screen,'Project help',['Tab/h/l: change pane. j/k: move. Space: mark experiments. v: preview selected plan. s/R: preview and explicitly submit selected/marked experiments. a: review/submit ALL experiments. J: recent submission journals. I: synchronization diagnostics. c: confirm cancellation of a blocked pending job. CLI archive/restore handles unresolved records. m: toggle sequential mode.','Selected experiments include prerequisites as NEW runs. u toggles reuse of the latest successful run of the highlighted experiment (plan verifies configuration). CLI --reuse selects an exact job ID. No automatic retry.','e: edit experiments.toml using EDITOR. o/x: latest stdout/stderr. H/Enter: run details. E: edit the latest historical run in the original Bash editor. L: original Bash TUI. r: sync. q: quit.'])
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
                    new=Project.load(project.path); project=new; marked.intersection_update(new.experiments); reuse.clear(); change_rows(reload()); notice='Project definition reloaded.'
                except (ProjectError,OSError,ValueError) as e: modal(screen,'Configuration error; previous view kept',[str(e)]); notice='Fix experiments.toml before submitting.'
            elif k==ord('L'):
                if future is not None: notice='Wait for current synchronization.'; continue
                external(screen,[str(APP),'bash'],project.root); change_rows(reload())
            elif k in (ord('o'),ord('x'),ord('H'),10,13,ord('E')) and row:
                latest=row['latest']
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
                    else: modal(screen,'Latest saved run',backend('show',latest['record']).splitlines())
                except (ProjectError,OSError,ValueError) as e: modal(screen,'Operation unavailable',[str(e)])
            else: dirty=False
    finally:
        # No daemon; an in-flight sync is allowed to finish to preserve its lock.
        pool.shutdown(wait=True,cancel_futures=True)
