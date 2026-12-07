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
from explorer import preferences, visible, matches
from explorer_ui import prompt, choose, editor as edit_definition, configure, view_log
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


def keypress(screen, text_input=False):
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
            end=list(b'\x1b[201~'); recent=[]; payload=bytearray(); overflow=False
            screen.timeout(200)
            deadline=time.monotonic()+2
            while time.monotonic()<deadline:
                c=screen.getch()
                if c==-1: continue
                deadline=time.monotonic()+2
                if 0<=c<=255 and len(payload)<16390: payload.append(c)
                else: overflow=True
                recent=(recent+[c])[-6:]
                if recent==end:
                    if text_input and not overflow:
                        value=payload[:-6].decode('utf-8',errors='replace')
                        if all(unicodedata.category(ch)[0]!='C' for ch in value): return value
                    break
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
        if k==12: screen.clear(); continue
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



def find_index(items, selected, query, direction=1):
    if not items or not query: return selected
    return next(((selected+direction*i)%len(items) for i in range(1,len(items)+1) if matches(items[(selected+direction*i)%len(items)],query)),selected)


def sort_picker(screen, project_list=False):
    opts=[('Default order','default'),('Name / job ID','name'),('State','state')]
    if not project_list: opts.append(('Submission time','time'))
    return choose(screen,'Sort current list',[(label+' (ascending)',(key,False)) for label,key in opts]+[(label+' (descending)',(key,True)) for label,key in opts],put,keypress)


def kind_for(state):
    state=state or ''
    if state=='COMPLETED': return 'success'
    if state in {'FAILED','TIMEOUT','OUT_OF_MEMORY','NODE_FAIL','CANCELLED','SUBMISSION_UNCERTAIN','BOOT_FAIL','DEADLINE'}: return 'failure'
    if state=='RUNNING': return 'running'
    if state.startswith(('BLOCKED','PENDING','SUBMITTED','AWAITING','EXITED','CONFIGURING','COMPLETING')): return 'waiting'
    return ''


def panel_widths(w,ratio):
    available=w-3
    parent=max(16,round(available*ratio[0]/sum(ratio)))
    current=max(26,round(available*ratio[1]/sum(ratio)))
    # Keep all three usable even for extreme custom ratios.
    parent=min(parent,available-26-28); current=min(current,available-parent-28)
    return parent,current,available-parent-current


def exp_label(row,marked,reuse,columns,width):
    latest=row['latest'] or {}; mapping={'state':row['display_state'],'runs':str(len(row['runs']))+' runs','job':latest.get('id') or '-', 'elapsed':latest.get('elapsed') or '-'}
    tail='  '.join(mapping[c] for c in columns)
    prefix='=' if row['name'] in reuse else '*' if row['name'] in marked else ' '
    if not tail: return prefix+' '+row['name']
    name_width=max(8,min(24,width-len(tail)-4))
    return f'{prefix} {row["name"]:<{name_width}.{name_width}} {tail}'


def run_label(a,columns):
    mapping={'state':a['state'],'elapsed':a['elapsed'],'submitted':a['submitted'],'source':a['source'],'exit':a['exit']}
    return ' '.join([a['id'] or '?',*[str(mapping[c] or '-') for c in columns]])+(' [archived]' if a['archive'] else '')


def project_picker(screen, current=None):
    all_items=summaries(entries()); items=all_items; selected=0; offset=0
    query=search=""; order=("default",False)
    preferred=str(current.root) if current else last_root()
    selected=next((i for i,e in enumerate(items) if str(e['root'])==preferred),0)
    while True:
        h,w=screen.getmaxyx(); screen.erase()
        put(screen,0,0,'slurm-tui 0.6.2 | Projects',curses.A_BOLD)
        if h<10 or w<40:
            put(screen,2,0,'Terminal too small. Resize or q to quit.')
        else:
            put(screen,1,0,'Projects /  |  cached completion and active counts'+(' | filter: '+query if query else ''))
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
                put(screen,3,0,'No matching projects' if all_items else 'No registered projects. Run slurm-tui project register PATH')
                put(screen,4,0,'or slurm-tui project import-history to find saved projects.')
            put(screen,h-2,0,'Register from CLI: slurm-tui project register PATH')
            put(screen,h-1,0,'j/k move | l/Enter open | / find | f filter | , sort | r reload | q/Esc back',curses.A_REVERSE)
        screen.refresh()
        while True:
            k=keypress(screen)
            if k!=-1: break
        if k in (ord('q'),27): return None
        if k==12: screen.clear(); continue
        if k==curses.KEY_RESIZE or h<10 or w<40: continue
        if k in (ord('j'),curses.KEY_DOWN): selected=min(max(0,len(items)-1),selected+1)
        elif k in (ord('k'),curses.KEY_UP): selected=max(0,selected-1)
        elif k in (ord('g'),curses.KEY_HOME): selected=0
        elif k in (ord('G'),curses.KEY_END): selected=max(0,len(items)-1)
        elif k==ord('r'):
            root=items[selected]['root'] if items else None
            all_items=summaries(entries()); items=visible(all_items,query,*order); selected=next((i for i,e in enumerate(items) if e['root']==root),0)
        elif k in (ord('f'),ord(','),ord('/'),ord('n'),ord('N')):
            root=items[selected]['root'] if items else None
            if k==ord('f'):
                value=prompt(screen,'Filter projects (empty clears)',query,put,keypress)
                if value is not None: query=value
            elif k==ord(','):
                value=sort_picker(screen,True)
                if value is not None: order=value
            elif k==ord('/'):
                value=prompt(screen,'Find project',search,put,keypress)
                if value is not None: search=value; k=ord('n')
            items=visible(all_items,query,*order); selected=next((i for i,e in enumerate(items) if e['root']==root),0)
            if k in (ord('n'),ord('N')): selected=find_index(items,selected,search,1 if k==ord('n') else -1)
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
    prefs=preferences(); colors={}
    if curses.has_colors():
        try:
            curses.use_default_colors()
            for i,(name,color) in enumerate([('success',curses.COLOR_GREEN),('failure',curses.COLOR_RED),('waiting',curses.COLOR_YELLOW),('running',curses.COLOR_CYAN)],1):
                curses.init_pair(i,color,-1); colors[name]=curses.color_pair(i)
        except curses.error: pass
    if project is None:
        project=project_picker(screen)
        if project is None: return
    register(project); remember(project)
    pool=ThreadPoolExecutor(max_workers=1)
    future=None; last=time.monotonic(); refresh=max(15,int(os.environ.get('SLURM_TUI_REFRESH','30'))) if os.environ.get('SLURM_TUI_REFRESH','30').isdigit() else 30
    all_rows=status_rows(project); rows=all_rows; selected=0; offset=0; marked=set(); reuse={}; focus=0; detail_offset=0
    filters={0:'',2:''}; searches={0:'',2:''}; orders={0:('default',False),2:('default',False)}
    parent_entries=entries()
    run_cache=(None,None,None,[])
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
    def run_items():
        nonlocal run_cache
        row=selected_row()
        if not row: return []
        source=row['runs']; prior,query,order,result=run_cache
        if source is not prior or query!=filters[2] or order!=orders[2]:
            result=visible(source,filters[2],*orders[2]); run_cache=(source,filters[2],orders[2],result)
        return result
    def selected_run():
        runs=run_items()
        return next((r for r in runs if r['record']==run_key),None) if run_key else (runs[0] if runs else None)
    def save_run_cursor():
        row=selected_row(); active=selected_run()
        if row and active and run_key: run_cursors[row['name']]=active['record']
    def restore_run_cursor():
        nonlocal run_key,run_offset,detail_offset
        row=selected_row(); saved=run_cursors.get(row['name']) if row else None
        run_key=saved if row and any(a['record']==saved for a in run_items()) else None
        run_offset=detail_offset=0
    def change_rows(new):
        nonlocal all_rows, rows, selected, run_key
        old=selected_row(); old_run=selected_run(); all_rows=new; rows=visible(all_rows,filters[0],*orders[0])
        selected=next((i for i,r in enumerate(rows) if old and r['name']==old['name']),min(selected,max(0,len(rows)-1)))
        if not old or not selected_row() or old['name']!=selected_row()['name']: restore_run_cursor()
        elif old_run and (run_key or focus in (1,2)):
            run_key=old_run['record'] if any(a['record']==old_run['record'] for a in selected_row()['runs']) else None
    def draw():
        h,w=screen.getmaxyx(); screen.erase()
        put(screen,0,0,f'slurm-tui 0.6.2 | Project: {project.name}',curses.A_BOLD)
        if h<10 or w<40:
            put(screen,2,0,'Terminal too small. Resize or q to quit.')
            screen.refresh(); return
        crumbs=['Projects',project.name]
        row=selected_row(); active=selected_run()
        if focus in (2,1) and row: crumbs.append(row['name'])
        if focus==1 and active: crumbs.append('Run '+(active['id'] or active['record']))
        put(screen,1,0,' / '.join(crumbs),curses.A_BOLD)
        put(screen,3,0,str(project.root)+' | Sync: '+(read(state_dir()/'cache/sync.time') or 'never'))
        count=sum(r['state']=='COMPLETED' for r in all_rows if r['name'] in project.experiments)
        put(screen,2,0,f'{count}/{len(project.experiments)} completed | marked {len(marked)} | reuse {len(reuse)} | mode: {"sequential" if sequential else "Slurm dependencies"}'+(' | filter: '+filters.get(focus,'') if filters.get(focus) else ''))
        page=max(1,h-7)
        wide=w>=100; medium=76<=w<100
        pw,cw,vw=panel_widths(w,prefs['ratio']) if wide else (0,w//2-1,w-w//2-1) if medium else (0,w-1,0)
        xcur=pw+1 if wide else 0; xpreview=xcur+cw+1
        def color(state): return colors.get(kind_for(state),0) if prefs['color'] else 0
        def panel(x,width,title,labels,ix,active):
            put(screen,4,x,title[:max(1,width-1)],curses.A_BOLD)
            start=max(0,min(ix-page//2,max(0,len(labels)-page)))
            for y,(label,state) in enumerate(labels[start:start+page],5):
                attr=(curses.A_REVERSE if active else curses.A_BOLD) if y-5+start==ix else 0
                put(screen,y,x,label[:max(1,width-1)],attr|color(state))
            if not labels: put(screen,5,x,'No matching items'[:max(1,width-1)])
        def boundary(x):
            for y in range(4,h-2): put(screen,y,x,'|')
        active=selected_run(); runs=run_items(); ix=next((i for i,a in enumerate(runs) if active and a['record']==active['record']),0)
        exp_list=[(exp_label(r,marked,reuse,prefs['experiment_columns'],cw if focus==0 else pw or cw),r['display_state']) for r in rows]
        run_list=[(run_label(a,prefs['run_columns']),a['state']) for a in runs]
        if wide:
            if focus==0:
                panel(0,pw,'Projects',[(e['name'],'') for e in parent_entries],next((i for i,e in enumerate(parent_entries) if e['root']==project.root),0),False)
            elif focus==2: panel(0,pw,'Experiments',[(r['name'],r['display_state']) for r in rows],selected,False)
            else: panel(0,pw,'Run history',[(a['id'] or '?',a['state']) for a in runs],ix,False)
            boundary(pw)
            if focus!=1: boundary(xpreview-1)
        if focus==0:
            panel(xcur,cw,'Experiments [focus] >',exp_list,selected,True)
            if wide or medium:
                if medium: boundary(xpreview-1)
                # The preview contains the next level and the current definition.
                put(screen,4,xpreview,'Run history / Selected experiment',curses.A_BOLD)
                preview=[(row['name'],'')] if row else []
                if row:
                    vals={**project.defaults,**project.experiments.get(row['name'],{})}
                    preview += [('Definition: '+str(vals.get('command','')),''),('Runs: '+str(len(row['runs'])),'')]
                    if active: preview += [('Selected run: '+(active['id'] or active['record']),active['state']),('Saved command: '+read(active['path']/'spec/command'),'')]
                    preview += run_list
                for y,(label,state) in enumerate(preview[detail_offset:detail_offset+page],5): put(screen,y,xpreview,label[:max(1,vw-1)],color(state))
        elif focus==2:
            panel(xcur,cw,'Run history [focus] >',run_list,ix,True)
            if not runs: put(screen,5,xcur,'No recorded runs' if not row or not row['runs'] else 'No matching runs')
        if focus==1 or (focus==2 and (wide or medium)):
            x=xcur if focus==1 else xpreview
            if medium and focus==2: boundary(x-1)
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
            for y,line in enumerate(lines[detail_offset:detail_offset+page],5): put(screen,y,x,line[:max(1,(w-x-1)-1)])
        active=selected_run()
        context=(' | Run '+(active['id'] or active['record'])) if active and focus==0 else ''
        put(screen,h-2,0,notice+context)
        put(screen,h-1,0,('h Projects | l Runs | jk | / find | f filter | , sort | i edit | A add | s submit | ? help | q' if focus==0 else 'h Experiments | l Details | jk | / find | f filter | , sort | o/x logs | ? help | q' if focus==2 else 'h Runs | jk scroll | o/x logs | H saved run | ? help | q'),curses.A_REVERSE)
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
            if k==12: screen.clear(); dirty=True; continue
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
                elif focus==2: notice='No matching runs to inspect.' if row and row['runs'] else 'No recorded runs to inspect.'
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
                elif focus==2 and run_items():
                    runs=run_items(); active=selected_run(); ix=next((i for i,a in enumerate(runs) if active and a['record']==active['record']),0)
                    run_key=runs[max(0,min(len(runs)-1,ix+delta))]['record']; save_run_cursor(); detail_offset=0
                elif focus==1: detail_offset=max(0,min(1000,detail_offset+delta))
            elif k in (ord('/'),ord('f'),ord(','),ord('n'),ord('N')) and focus in (0,2):
                old=selected_run() if focus==2 else row
                if k==ord('f'):
                    value=prompt(screen,'Filter current list (state:failed, name, ID; empty clears)',filters[focus],put,keypress)
                    if value is not None: filters[focus]=value
                elif k==ord(','):
                    value=sort_picker(screen)
                    if value is not None: orders[focus]=value
                elif k==ord('/'):
                    value=prompt(screen,'Find in current list',searches[focus],put,keypress)
                    if value is not None: searches[focus]=value; k=ord('n')
                if focus==0:
                    change_rows(all_rows)
                    if k in (ord('n'),ord('N')):
                        save_run_cursor(); selected=find_index(rows,selected,searches[0],1 if k==ord('n') else -1); restore_run_cursor()
                    notice=f'{len(rows)}/{len(all_rows)} experiments visible | {len(marked)} marked (including hidden)'
                else:
                    runs=run_items(); ix=next((i for i,a in enumerate(runs) if old and a['record']==old['record']),0)
                    if k in (ord('n'),ord('N')): ix=find_index(runs,ix,searches[2],1 if k==ord('n') else -1)
                    run_key=runs[ix]['record'] if runs else None; save_run_cursor(); notice=f'{len(runs)}/{len(row["runs"]) if row else 0} runs visible'
                detail_offset=0
            elif k in (ord('['),ord(']')): detail_offset=max(0,min(1000,detail_offset+(-5 if k==ord('[') else 5)))
            elif k==ord('C'):
                prefs=configure(screen,prefs,put,keypress,modal); notice='Display settings updated.'
            elif k in (ord('i'),ord('A')):
                if future is not None: notice='Wait for synchronization.'; continue
                if k==ord('i') and (focus!=0 or not row or row['name'] not in project.experiments): notice='Select a declared experiment first.'; continue
                try:
                    updated=edit_definition(screen,project,row['name'] if row else '',k==ord('A'),put,keypress,modal)
                    if updated:
                        project=register(updated); reuse.clear(); change_rows(reload()); notice='Experiment definition saved. No jobs submitted.'
                    else: notice='Definition unchanged.'
                except (ProjectError,OSError,ValueError) as exc: modal(screen,'Definition edit unavailable',[str(exc)])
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
                    parent_entries=entries()
                    change_rows(reload()); notice='Project reloaded.' if changed else 'Returned to '+project.name
                elif new is not None:
                    if (marked or reuse) and not modal(screen,'Switch project?',['Discard current marked experiments and reuse selections?'],confirm=True): continue
                    save_run_cursor()
                    project_cursors[str(project.root)]=(row['name'] if row else None,dict(run_cursors))
                    project=register(new); remember(project); all_rows=status_rows(project); rows=all_rows
                    filters={0:'',2:''}; searches={0:'',2:''}; orders={0:('default',False),2:('default',False)}; parent_entries=entries()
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
                modal(screen,'Project help',['Explorer: / find, n/N next/previous, f filter (state:failed), comma sort, [/] scroll preview, C display settings, i edit selected definition, A add definition. o/x log viewer: / search, F follow, r reload. Marks remain active when hidden; review submission scope carefully.','h/Left: parent (details > runs > experiments > projects). l/Right/Enter: open selected item. P: project list. 1 experiments / 2 run history / 3 details. Tab: alternate pane shortcut. j/k: move or scroll. Space: mark experiments. v: preview selected plan. s/R: preview and explicitly submit selected/marked experiments. a: review/submit ALL experiments. J: recent submission journals. I: synchronization diagnostics. c: confirm cancellation of a blocked pending job. CLI archive/restore handles unresolved records. m: toggle sequential mode.','Selected experiments include prerequisites as NEW runs. u toggles reuse of the selected successful run in history/details, or latest successful run in the experiment pane (plan verifies configuration). CLI --reuse selects an exact job ID. No automatic retry.','e: edit experiments.toml using EDITOR. o/x: selected run stdout/stderr. H: full saved run details. E: edit the selected historical run in the original Bash editor. L: original Bash TUI. r: sync. q: quit.'])
            elif k in (ord('v'),ord('s'),ord('R'),ord('a')):
                if future is not None:
                    notice='Wait for current synchronization before planning.'; continue
                try:
                    names=[] if k==ord('a') else [n for n in project.experiments if n in marked] or ([row['name']] if row else [])
                    if not names and k!=ord('a'): raise ProjectError('Select an experiment first')
                    order=project.order(names,sequential)[0]
                    plan=Plan.build(project,names,sequential,reuse={n:jid for n,jid in reuse.items() if n in order})
                    scope='ALL experiments' if k==ord('a') else 'selected/marked experiments and prerequisites'
                    hidden=marked-{r['name'] for r in rows}
                    if modal(screen,'Review submission plan',[f'Scope: {scope}',*(['Marked but hidden by filter: '+', '.join(sorted(hidden))] if hidden and k!=ord('a') else []),*plan.lines()],confirm=k!=ord('v')):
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
                        view_log(screen,path,put,keypress)
                    else: modal(screen,'Selected saved run',backend('show',latest['record']).splitlines())
                except (ProjectError,OSError,ValueError) as e: modal(screen,'Operation unavailable',[str(e)])
            else: dirty=False
    finally:
        # No daemon; an in-flight sync is allowed to finish to preserve its lock.
        pool.shutdown(wait=True,cancel_futures=True)
