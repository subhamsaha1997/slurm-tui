"""Curses frontend. Scheduler refresh runs in a session-local worker only."""
from __future__ import annotations

import curses
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import shlex
import signal
import sys
import subprocess
import time
import unicodedata

from registry import register, unregister_root, entries, remember, last_root
from explorer import preferences, visible, matches
from explorer_ui import prompt, choose, editor as edit_definition, configure, view_log
from recovery import cancel_blocked, diagnostics
from model import APP, Plan, Project, ProjectError, backend, state_dir, read, receipt_summary, plan_journals


from surface import Dialog, Surface, Region, clean, put, panel_widths, LazyLabels
from preview import PreviewWorker
from index import RunIndex
from artifacts import ARTIFACTS, artifact_path, artifact_preview
from config import load_config, save_manager, theme, DEFAULT_THEME
from jobtime import inspect_limit, proposed_limit, extend
from typed_editor import typed_editor
from preview import duration
from interactions import (ACTIONS, DEFAULT_KEYS, keymap, action_code, load_navigation, save_navigation, bookmarks, add_bookmark, range_marks)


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
        dialog=Dialog(screen,title); h,w=dialog.h,dialog.w
        # Wrap lines, including commands, instead of hiding arguments.
        from textwrap import wrap
        display=[part for line in lines for part in (wrap(clean(line), max(1,w-2),replace_whitespace=False) or [''])]
        page=max(1,h-3); pos=max(0,min(pos,max(0,len(display)-page)))
        for y,line in enumerate(display[pos:pos+page],1):
            put(screen,y,0,line)
        dialog.finish('j/k scroll | PgUp/PgDn | y confirm | h/q/Esc cancel' if confirm else 'j/k scroll | h/q/Esc/Enter back')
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


def search_preview(items):
    # Incremental, local-only suggestions. No scheduler or filesystem calls.
    from itertools import islice
    return lambda query, limit: list(islice((str(item.get("name") or item.get("id") or "?")+ (" | "+str(item.get("id")) if item.get("name") and item.get("id") else "") for item in items if not query or matches(item,query)),limit))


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


def which_key(screen,prefix,mapping):
    choices={seq[1]:action for seq,action in mapping.items() if len(seq)==2 and seq[0]==prefix}
    while True:
        dialog=Dialog(screen,'Which-key: '+prefix)
        for i,(key,action) in enumerate(sorted(choices.items()),1):
            if i>=dialog.h-2: break
            put(screen,i,0,key+'  '+ACTIONS[action][1])
        dialog.finish('Choose next key | Esc/q cancel')
        k=keypress(screen)
        while k==-1:k=keypress(screen)
        if k==curses.KEY_RESIZE:continue
        if 0<=k<128 and chr(k) in choices and dialog.h>=10 and dialog.w>=40:return action_code(choices[chr(k)])
        return -1


def palette(screen):
    query=prompt(screen,'Command palette (search action)', '',put,keypress)
    if query is None:return -1
    options=[(label,action_code(name)) for name,(_,label) in ACTIONS.items() if all(w in (name+' '+label).casefold() for w in query.casefold().split())]
    return choose(screen,'Commands',options,put,keypress) if options else -1


def global_finder(screen, catalog=None):
    query=prompt(screen,'Find project or experiment','',put,keypress)
    if query is None:return None
    options=[]
    for entry in (entries() if catalog is None else catalog):
        project=entry['project']
        if not project:continue
        for exp in ('',*project.experiments):
            label=project.name+(' / '+exp if exp else '')+' | '+str(project.root)
            if all(w in label.casefold() for w in query.casefold().split()): options.append((label,(project,exp)))
    return choose(screen,'Global finder',options[:500],put,keypress) if options else None


def project_picker(screen, current=None, removed=None, catalog=None, index=None, reload_index=None, poll_index=None):
    catalog=entries() if catalog is None else catalog
    index=RunIndex.refresh() if index is None else index
    all_items=index.summaries(catalog); items=all_items; selected=0; offset=0; prefs=preferences()
    if os.environ.get('SLURM_TUI_KEYMAP')!='legacy':
        try:prefs=load_config()['manager']
        except (ProjectError,OSError,ValueError):pass
    query=search=""; order=("default",False); message=""
    preferred=str(current.root) if current else last_root()
    selected=next((i for i,e in enumerate(items) if str(e['root'])==preferred),0)
    while True:
        if poll_index is not None:
            updated=poll_index()
            if updated is not None and updated is not index:
                root=items[selected]['root'] if items else None
                index=updated;all_items=index.summaries(catalog);items=visible(all_items,query,*order)
                selected=next((i for i,e in enumerate(items) if e['root']==root),min(selected,max(0,len(items)-1)))
        frame=Surface(screen,prefs['ratio'],borders=prefs.get('show_borders',True)); h,w=frame.h,frame.w
        if frame.begin('slurm-tui 0.11.0 | Projects','Projects /',
                       ('Cached completion and active counts' if index.ready else 'Loading local run index...')+(' | filter: '+query if query else ''),
                       message or 'Register: slurm-tui project register PATH'):
            labels=LazyLabels(items,lambda e:((f'{e["name"]}  {e["completed"]}/{e["total"]}  active:{e["running"]}' if index.ready else f'{e["name"]}  loading') if not e['error'] else f'{e["name"]}  UNAVAILABLE',''))
            frame.list(frame.parent,'Workspace',[('Projects','')],0)
            frame.list(frame.current,'Projects [focus] >',labels,selected,True,
                       'No matching projects' if all_items else 'No registered projects')
            if frame.parent: frame.boundary(frame.parent.width)
            if frame.preview:
                frame.boundary(frame.preview.x-1)
                preview=items[selected]['project'] if items else None
                frame.content(frame.preview,'Experiments (preview)',list(preview.experiments) if preview else ['Configuration unavailable'] if items else ['Register or import saved projects from the CLI.'])
            frame.finish((items[selected]['error'] or str(items[selected]['root'])) if items else 'slurm-tui project import-history',
                         'j/k move | l/Enter open | d remove | / find | f filter | , sort | r reload | q/Esc back')
        else: frame.finish()
        while True:
            k=keypress(screen)
            if k!=-1: break
            if poll_index is not None:
                updated=poll_index()
                if updated is not None and updated is not index:
                    root=items[selected]['root'] if items else None
                    index=updated;all_items=index.summaries(catalog);items=visible(all_items,query,*order)
                    selected=next((i for i,e in enumerate(items) if e['root']==root),min(selected,max(0,len(items)-1)))
                    break
        if k==-1:continue
        if k in (ord('q'),27): return None
        if k==12: screen.clear(); continue
        if k==curses.KEY_RESIZE or h<10 or w<40: continue
        if k in (ord('j'),curses.KEY_DOWN): selected=min(max(0,len(items)-1),selected+1)
        elif k in (ord('k'),curses.KEY_UP): selected=max(0,selected-1)
        elif k in (ord('g'),curses.KEY_HOME): selected=0
        elif k in (ord('G'),curses.KEY_END): selected=max(0,len(items)-1)
        elif k==ord('d') and items:
            entry=items[selected]; root=entry['root']
            lines=[entry['name'],str(root),
                   'Remove this project from the workspace registry?',
                   'Project files, logs, history, notes and results are preserved.',
                   'Queued and running jobs are NOT cancelled.',
                   'Any open tab for this project will be closed.']
            if entry['running']:lines.append(f'Cached active experiments: {entry["running"]}')
            if modal(screen,'Remove project?',lines,confirm=True):
                try:
                    unregister_root(root)
                    if removed is not None:removed.add(str(root))
                    catalog[:]=[e for e in catalog if e['root']!=root]
                    all_items=index.summaries(catalog);items=visible(all_items,query,*order)
                    selected=min(selected,max(0,len(items)-1))
                    message='Removed from workspace: '+entry['name']
                except (ProjectError,OSError,ValueError) as exc:modal(screen,'Removal unavailable',[str(exc)])
        elif k==ord('?'):
            modal(screen,'Project list help',['q/Esc: back or quit | j/k: move | l/Enter: open','d: remove selected project from registry (confirm with y).','No files or jobs are deleted or cancelled.','/: find | f: filter | comma: sort | r: reload'])
        elif k==ord('r'):
            root=items[selected]['root'] if items else None
            catalog[:]=entries()
            if reload_index is not None:index=reload_index()
            else:index=RunIndex.refresh(index,force=True)
            all_items=index.summaries(catalog); items=visible(all_items,query,*order); selected=next((i for i,e in enumerate(items) if e['root']==root),0)
        elif k in (ord('f'),ord(','),ord('/'),ord('n'),ord('N')):
            root=items[selected]['root'] if items else None
            if k==ord('f'):
                value=prompt(screen,'Filter projects (empty clears)',query,put,keypress,search_preview(all_items))
                if value is not None: query=value
            elif k==ord(','):
                value=sort_picker(screen,True)
                if value is not None: order=value
            elif k==ord('/'):
                value=prompt(screen,'Find project',search,put,keypress,search_preview(items))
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
    prefs=preferences(); colors={}; legacy=os.environ.get('SLURM_TUI_KEYMAP')=='legacy'; mapping=DEFAULT_KEYS; key_error=''
    if not legacy:
        try: mapping=keymap()
        except (ProjectError,OSError,ValueError) as exc: key_error='Invalid keymap; using defaults: '+str(exc)
    settings={'manager':prefs,'scheduler':{'refresh_interval':30},'ui':{'remember_tabs':True,'remember_selection':True},'preview':{'max_bytes':65536}}; palette_colors=DEFAULT_THEME
    if not legacy:
        try:
            settings=load_config(migrate=True);prefs=settings['manager'];palette_colors=theme()
        except (ProjectError,OSError,ValueError) as exc:key_error='Invalid configuration; using defaults: '+str(exc)
    if curses.has_colors():
        try:
            curses.use_default_colors()
            for i,(name,color) in enumerate(palette_colors.items(),1):
                curses.init_pair(i,-1 if color=='default' else getattr(curses,'COLOR_'+color.upper()),-1); colors[name]=curses.color_pair(i)
        except curses.error: pass
    if project is not None:register(project)
    parent_entries=entries()
    loaded=RunIndex.load();index=loaded if loaded is not None else RunIndex.empty()
    pool=ThreadPoolExecutor(max_workers=1)
    def verify_start(previous):
        return RunIndex.refresh(previous), '',read(state_dir()/'cache/sync.time') or 'never',True,False
    check=pool.submit(verify_start,loaded)
    def poll_start():
        nonlocal index,check
        if check is not None and check.done():
            try:index=check.result()[0]
            except (OSError,ValueError):pass  # main refresh can retry
            check=None
        return index
    def reload_start():
        nonlocal index
        if check is not None and not check.done():return index
        poll_start();index=RunIndex.refresh(index,force=True);return index
    if project is None:
        project=project_picker(screen,catalog=parent_entries,index=index,reload_index=reload_start,poll_index=poll_start)
        if project is None:
            pool.shutdown(wait=True,cancel_futures=True);return
        poll_start()
    register(project); remember(project)
    previews=PreviewWorker(); artifact_worker=PreviewWorker(lambda arg:artifact_preview(arg,settings['preview']['max_bytes'])); artifact_index=0; generation=0; sync_stamp=read(state_dir()/'cache/sync.time') or 'never'
    future=check; pending_force=False; last=time.monotonic(); refresh_value=os.environ.get('SLURM_TUI_REFRESH',str(settings['scheduler']['refresh_interval'])); refresh=max(15,int(refresh_value)) if refresh_value.isdigit() and len(refresh_value)<=6 else 30
    all_rows=index.rows(project); rows=all_rows; selected=0; offset=0; marked=set(); reuse={}; focus=0; detail_offset=0
    filters={0:'',2:''}; searches={0:'',2:''}; orders={0:('default',False),2:('default',False)}
    run_cache=(None,None,None,[],{}); count_cache=(None,0)
    run_key=None; run_offset=0
    run_cursors={}; project_cursors={}
    sequential=False; notice=key_error or ('Loading/verifying local run index...' if future is not None else 'Cached state; r refreshes Slurm. No automatic retries.'); dirty=True
    tab_states={}; saved_nav=load_navigation() if not legacy and settings['ui']['remember_tabs'] else {}; roots={str(e['root']):e for e in parent_entries if e['project']}
    tabs=[r for r in saved_nav.get('tabs',[]) if isinstance(r,str) and r in roots][:20] if isinstance(saved_nav.get('tabs'),list) else []
    tabs=list(dict.fromkeys(tabs+[str(project.root)])); saved_cursors=saved_nav.get('cursors',{}) if settings['ui']['remember_selection'] else {}
    if not isinstance(saved_cursors,dict):saved_cursors={}
    visual=None
    from polish import LocationHistory
    navigation_history={}
    def location():
        row=selected_row(); active=selected_run()
        return (row["name"] if row else "",active["record"] if active else "",focus,artifact_index)
    def snapshot():
        row=selected_row(); active=selected_run()
        return {'name':row['name'] if row else '', 'run':active['record'] if active else '', 'run_cursors':dict(run_cursors), 'filters':dict(filters), 'searches':dict(searches), 'orders':dict(orders), 'focus':focus, 'detail':detail_offset,'artifact':artifact_index, 'marked':set(marked), 'reuse':dict(reuse),'sequential':sequential, 'raw':project.raw}
    def persist():
        if legacy or not settings['ui']['remember_tabs']:return
        cursors={r:v for r,v in saved_cursors.items() if r in tabs and isinstance(v,dict)}; cursors.update({r:{'name':v.get('name',''),'run':v.get('run','')} for r,v in tab_states.items() if r in tabs})
        current=str(project.root) if str(project.root) in tabs else ''
        if current:
            snap=snapshot();cursors[current]={'name':snap['name'],'run':snap['run']}
        try: save_navigation(tabs,cursors if settings['ui']['remember_selection'] else {},current)
        except OSError:pass
    def update_catalog(new):
        parent_entries[:]=sorted([e for e in parent_entries if e['root']!=new.root]+[{'root':new.root,'name':new.name,'project':new,'error':''}],key=lambda e:(e['name'].casefold(),str(e['root'])))
    def switch_tab(new,experiment=None):
        nonlocal project, all_rows, rows, selected, offset, focus, detail_offset, marked, reuse, sequential, filters, searches, orders, run_cursors, run_key, run_offset, parent_entries, generation, notice, artifact_index,visual
        target=str(new.root)
        if str(project.root) in tabs:tab_states[str(project.root)]=snapshot()
        if target not in tabs:
            if len(tabs)>=20:raise ProjectError('Close an existing tab before opening another (maximum 20).')
            tabs.append(target)
        old=tab_states.get(target,{}); saved=saved_cursors.get(target,{})
        if not isinstance(saved,dict):saved={}
        project=register(new); remember(project); update_catalog(project); generation+=1; all_rows=index.rows(project)
        filters=old.get('filters',{0:'',2:''}); searches=old.get('searches',{0:'',2:''}); orders=old.get('orders',{0:('default',False),2:('default',False)})
        if experiment is not None:filters={0:'',2:''}
        rows=visible(all_rows,filters[0],*orders[0]); name=experiment if experiment is not None else old.get('name',saved.get('name',''))
        selected=next((i for i,r in enumerate(rows) if r['name']==name),0); run_cursors=old.get('run_cursors',{}); run_key=None
        focus=old.get('focus',0) if experiment is None else 0; offset=run_offset=0; restore_run_cursor()
        rid=old.get('run',saved.get('run',''))
        if any(a['record']==rid for a in run_items()):run_key=rid
        if focus in (1,2) and not selected_run():focus=0
        detail_offset=old.get('detail',0); artifact_index=old.get('artifact',0); visual=None
        marked=old.get('marked',set()) & set(project.experiments); reuse=old.get('reuse',{}) if old.get('raw')==project.raw else {}; sequential=old.get('sequential',False)
        notice='Tab: '+project.name

    def choose_project():
        nonlocal parent_entries
        removed=set();new=project_picker(screen,project,removed,parent_entries,index,reload_picker,poll_picker)
        if removed:
            tabs[:]=[r for r in tabs if r not in removed]
            for root in removed:
                for cache in (tab_states,saved_cursors,project_cursors,navigation_history):cache.pop(root,None)
            persist()
        return new,str(project.root) in removed

    def poll_picker():
        # Use the completed immutable snapshot in the project list; the main loop
        # applies it to the currently selected project once the picker closes.
        if future is not None and future.done():
            try:return future.result()[0]
            except (ProjectError,OSError,ValueError):pass
        return index
    def reload_picker():
        nonlocal index
        # Explicit local reload; do not race the in-flight worker.
        if future is None:index=RunIndex.refresh(index,force=True)
        return poll_picker()
    def reload():
        nonlocal index
        # Called only after explicit edits/submissions, not normal navigation.
        index=RunIndex.refresh(index);update_catalog(project)
        return index.rows(project)
    def sync(previous,force,verify_only=False):
        error=''
        if not verify_only:
            try:
                backend('sync',env=dict(os.environ,SLURM_TUI_BACKGROUND_SYNC='0' if force else '1'))
            except ProjectError as e:error=str(e)
        return RunIndex.refresh(previous,force),error,read(state_dir()/'cache/sync.time') or 'never',verify_only,force
    def refresh_now(force=True):
        nonlocal future,last,notice,pending_force
        if future is None:
            future=pool.submit(sync,index,force); last=time.monotonic(); notice='Refreshing Slurm in this session...'
        elif force:pending_force=True;notice='Full refresh queued after current refresh.'
    def selected_row():
        return rows[selected] if rows and 0<=selected<len(rows) else None
    def run_items():
        nonlocal run_cache
        row=selected_row()
        if not row: return []
        source=row['runs']; prior,query,order,result,indexes=run_cache
        if source is not prior or query!=filters[2] or order!=orders[2]:
            result=visible(source,filters[2],*orders[2]); run_cache=(source,filters[2],orders[2],result,{a['record']:i for i,a in enumerate(result)})
        return result
    def selected_run():
        runs=run_items()
        ix=run_cache[4].get(run_key) if run_key else 0
        return runs[ix] if runs and ix is not None else None
    def save_run_cursor():
        row=selected_row(); active=selected_run()
        if row and active and run_key: run_cursors[row['name']]=active['record']
    def restore_run_cursor():
        nonlocal run_key,run_offset,detail_offset
        row=selected_row(); saved=run_cursors.get(row['name']) if row else None
        run_key=saved if row and any(a['record']==saved for a in run_items()) else None
        run_offset=detail_offset=0
    def change_rows(new):
        nonlocal all_rows, rows, selected, run_key, generation
        if new is not all_rows: generation+=1
        old=selected_row(); old_run=selected_run(); all_rows=new; rows=visible(all_rows,filters[0],*orders[0])
        selected=next((i for i,r in enumerate(rows) if old and r['name']==old['name']),min(selected,max(0,len(rows)-1)))
        if not old or not selected_row() or old['name']!=selected_row()['name']: restore_run_cursor()
        elif old_run and (run_key or focus in (1,2)):
            run_key=old_run['record'] if any(a['record']==old_run['record'] for a in selected_row()['runs']) else None
    if not legacy:
        saved=saved_cursors.get(str(project.root),{})
        if isinstance(saved,dict):
            selected=next((i for i,r in enumerate(rows) if r['name']==saved.get('name')),0)
            if any(a['record']==saved.get('run') for a in run_items()):run_key=saved['run']
    def draw():
        nonlocal count_cache
        def color(state): return colors.get(kind_for(state),0) if prefs['color'] else 0
        frame=Surface(screen,prefs['ratio'],color,borders=prefs.get('show_borders',True)); h,w=frame.h,frame.w
        crumbs=['Projects',project.name]
        row=selected_row(); active=selected_run()
        if focus in (2,1) and row: crumbs.append(row['name'])
        if focus==1 and active: crumbs.append('Run '+(active['id'] or active['record']))
        if count_cache[0] is not all_rows:count_cache=(all_rows,sum(r['state']=='COMPLETED' for r in all_rows if r['name'] in project.experiments))
        count=count_cache[1]
        tab_names={str(e['root']):e['name'] for e in parent_entries}; tab_strip=' '.join(('[' if root==str(project.root) else '')+str(i+1)+':'+tab_names.get(root,Path(root).name)+(']' if root==str(project.root) else '') for i,root in enumerate(tabs))
        summary=f'{count}/{len(project.experiments)} completed | marked {len(marked)} | reuse {len(reuse)} | mode: {"sequential" if sequential else "Slurm dependencies"}'+(' | filter: '+filters.get(focus,'') if filters.get(focus) else '')+(' | VISUAL' if visual else '')
        if not frame.begin(f'slurm-tui 0.11.0 | Project: {project.name}',' / '.join(crumbs),summary,str(project.root)+' | Sync: '+sync_stamp+(' | Tabs '+tab_strip if not legacy else '')):
            frame.finish(); return
        key=(generation,str(project.root),active['record']) if active else None
        previews.request(key,active)
        data=previews.value if previews.ready==key else {}
        spec=data.get('spec',{}); pending=bool(active and previews.ready!=key)
        runs=run_items(); ix=run_cache[4].get(active['record'],0) if active else 0
        exp_list=LazyLabels(rows,lambda r:(exp_label(r,marked,reuse,prefs['experiment_columns'],frame.current.width),r['display_state']))
        run_list=LazyLabels(runs,lambda a:(run_label(a,prefs['run_columns']),a['state']))
        if frame.parent:
            if focus==0:
                frame.list(frame.parent,'Projects',LazyLabels(parent_entries,lambda e:(e['name'],'')),next((i for i,e in enumerate(parent_entries) if e['root']==project.root),0))
            elif focus==2: frame.list(frame.parent,'Experiments',LazyLabels(rows,lambda r:(r['name'],r['display_state'])),selected)
            else: frame.list(frame.parent,'Run history',LazyLabels(runs,lambda a:(a['id'] or '?',a['state'])),ix)
            frame.boundary(frame.parent.width)
        if frame.preview: frame.boundary(frame.preview.x-1)
        if focus==0:
            frame.list(frame.current,'Experiments [focus] >',exp_list,selected,True)
            preview=[]
            if row:
                vals={**project.defaults,**project.experiments.get(row['name'],{})}
                preview=[row['name'],'Definition: '+str(vals.get('command','')),'Runs: '+str(len(row['runs']))]
                if active:
                    preview += [('Selected run: '+(active['id'] or active['record']),active['state'])]
                    if pending: preview+=['Loading preview...']
                    elif previews.error: preview+=['Preview unavailable: '+previews.error]
                    else: preview += [*data.get('time',[]),'Saved command: '+spec.get('command','')]
                preview+=run_list[:100]
                if len(run_list)>100:preview+=[f'{len(run_list)-100} more runs; open the run list to browse all.']
            frame.content(frame.preview,'Run history / Selected experiment',preview,detail_offset)
        elif focus==2:
            frame.list(frame.current,'Run history [focus] >',run_list,ix,True,'No recorded runs' if not row or not row['runs'] else 'No matching runs')
        if focus==1 or (focus==2 and frame.preview):
            region=frame.preview
            lines=[]
            if row:
                n=row['name']; exp=project.experiments.get(n)
                lines=[n,'Latest: '+row['display_state'],'Prerequisites: '+(', '.join(exp.get('depends_on',[])) or 'none') if exp is not None else 'Definition removed']
                if active:
                    a=active; lines += [f'Job: {a["id"] or "unconfirmed"} | {a["state"]}']
                    lines += data.get('time', [f'Elapsed: {a["elapsed"]} | Exit: {a["exit"]}'])
                    if pending: lines+=['Loading preview...']
                    elif previews.error: lines+=['Preview unavailable: '+previews.error]
                    else: lines+=['Saved command: '+spec.get('command',''),'Saved CPUs: '+spec.get('cpus','')+' | Memory: '+spec.get('memory','')]
                    lines += ['End: '+a['end'],'Status source: '+a['source'],'Observed: '+(a['observed'] or '-')]
                    if a['archive']: lines += ['Archived: '+a['archive']['reason'], 'Scheduler evidence unchanged.']
                    if a['receipt']: lines += ['Local: '+receipt_summary(a['receipt']), 'Receipt is not scheduler confirmation.']
                    if a==row['latest'] and row['blocked']: lines += ['Blocking evidence: '+', '.join(row['blocked'])]
                    progress=data.get('progress')
                    if progress:
                        done,total,message=progress; lines += [f'Progress: {done}/{total} ({100*done/total:.1f}%)',message]
                    lines+=['Selected run: '+a['record'],'Submitted: '+a['submitted']]
                if exp is not None:
                    vals={**project.defaults,**exp}
                    lines += ['Definition: '+str(vals.get('command','')), f'Defined CPUs: {vals.get("cpus","default")} | Memory: {vals.get("memory","default")}']
            if focus==1:
                frame.list(frame.current,'Run artifacts [focus] >',[(n,'') for n in ARTIFACTS],artifact_index,True)
                akey=(generation,str(project.root),active['record'],ARTIFACTS[artifact_index]) if active else None
                artifact_worker.request(akey,(active,ARTIFACTS[artifact_index]))
                if ARTIFACTS[artifact_index]!='Overview':
                    lines=artifact_worker.value if artifact_worker.ready==akey else ['Loading preview...']
                    if artifact_worker.error: lines=['Preview unavailable: '+artifact_worker.error]
                frame.content(frame.preview,'Selected experiment / Run details',lines,detail_offset)
            else:
                artifact_worker.request(None,None)
                frame.content(region,'Selected experiment / Run details',lines,detail_offset)
        context=(' | Run '+(active['id'] or active['record'])) if active and focus==0 else ''
        frame.finish(notice+context,(({0:'h Projects | l Runs | jk | / find | f filter | v visual | s jobs | t tabs | : commands | ?',2:'h Experiments | l Artifacts | jk | / find | o/x logs | s jobs | d data | t tabs | : commands | ?',1:'h Runs | l Open | jk | [/] preview | o/x logs | s jobs | d data | : commands | ?'}[focus]) if not legacy else 'h Projects | l Runs | jk | / find | f filter | , sort | i edit | A add | s submit | ? help | q' if focus==0 else 'h Experiments | l Details | jk | / find | f filter | , sort | o/x logs | ? help | q' if focus==2 else 'h Runs | l Open artifact | jk move | o/x logs | H saved run | ? help | q'))
    try:
        while True:
            if previews.poll(): dirty=True
            if artifact_worker.poll(): dirty=True
            if future is not None and future.done():
                try:
                    was_loading=not index.ready
                    index,error,sync_stamp,verify_only,force=future.result(); visual=None; change_rows(index.rows(project))
                    if was_loading and not legacy and focus==0:
                        saved=saved_cursors.get(str(project.root),{})
                        if isinstance(saved,dict) and selected_row() and selected_row()['name']==saved.get('name') and any(a['record']==saved.get('run') for a in run_items()):run_key=saved['run']
                    notice='Refresh incomplete; available evidence updated: '+error if error else 'Local index verified.' if verify_only else 'Slurm synchronized.' if force else 'Active jobs refreshed; historical accounting rate-limited.'
                except (ProjectError,OSError,ValueError) as e: notice='Refresh failed; cached state kept: '+str(e)
                future=None; dirty=True
                if pending_force:pending_force=False;refresh_now(True)
            if future is None and time.monotonic()-last>=refresh:
                refresh_now(False); dirty=True
            if dirty:
                navigation_history.setdefault(str(project.root),LocationHistory()).visit(location()); draw(); dirty=False
            k=keypress(screen)
            if k==-1: continue
            if k==27 and visual is not None: visual=None; dirty=True; notice='Visual selection ended.'; continue
            if k in (ord('q'),27): break
            if k==12: screen.clear(); dirty=True; continue
            if k==curses.KEY_RESIZE: dirty=True; continue
            h,w=screen.getmaxyx()
            if h<10 or w<40: continue
            dirty=True
            row=selected_row()
            if not legacy:
                if k==ord(':'):
                    k=palette(screen)
                    if k is None or k==-1:continue
                elif 0<=k<128:
                    char=chr(k)
                    if char in mapping:k=action_code(mapping[char])
                    elif any(seq.startswith(char) for seq in mapping):
                        k=which_key(screen,char,mapping)
                        if k==-1:continue
                    elif char in 'saevcERTOWBbzDY<>QUMX()':
                        # No hidden legacy scheduler actions in a custom keymap.
                        continue
            if k in (ord('('),ord(')')) and not legacy:
                history=navigation_history.setdefault(str(project.root),LocationHistory()); target=history.move(-1 if k==ord('(') else 1)
                if target:
                    name,rid,level,artifact=target
                    idx=next((i for i,r in enumerate(rows) if r['name']==name),None)
                    if idx is None:
                        filters[0]='';change_rows(all_rows);idx=next((i for i,r in enumerate(rows) if r['name']==name),None)
                    if idx is not None:
                        selected=idx;filters[2]='';run_key=rid if any(a['record']==rid for a in run_items()) else None;focus=level if selected_run() or level==0 else 0;artifact_index=artifact;detail_offset=0
                    else:notice='History item no longer available.'
                continue
            if k in (ord('V'),ord('D')) and not legacy:
                if focus!=0 or not row:notice='Visual mode selects declared experiments.'; continue
                if visual is not None:visual=None;notice='Visual selection ended.'
                else:
                    visual=(selected,set(marked),k==ord('D')); marked=range_marks(rows,selected,selected,marked,k==ord('D')) & set(project.experiments);notice='VISUAL: j/k extend range; Esc ends selection.'
                continue
            if k==1 and not legacy:
                if focus==0:marked.update(r['name'] for r in rows if r['name'] in project.experiments); notice=f'{len(marked)} marked (visible items added)'
                continue
            if k in (ord('O'),ord('>'),ord('<'),ord('W'),ord('z'),ord('B'),ord('b'),ord('Y')) and not legacy:
                try:
                    if k==ord('O'):
                        new,discarded=choose_project()
                        if new:switch_tab(new)
                        elif discarded:break
                    elif k in (ord('>'),ord('<'),ord('W')):
                        if len(tabs)<=1:notice='Only one project tab is open.';continue
                        current=str(project.root);idx=tabs.index(current);target=tabs[(idx+(-1 if k==ord('<') else 1))%len(tabs)]
                        if k==ord('W') and (marked or reuse) and not modal(screen,'Close tab?',['Discard marks and reuse selections in this tab?'],confirm=True):continue
                        new=next((e['project'] for e in parent_entries if str(e['root'])==target),None)
                        if new is None:raise ProjectError('Tab project unavailable; reload Projects.')
                        switch_tab(new)
                        if k==ord('W'):tabs.remove(current);tab_states.pop(current,None);persist()
                    elif k==ord('B'):
                        label=prompt(screen,'Bookmark name',project.name+(' / '+row['name'] if row else ''),put,keypress)
                        if label:
                            if label in bookmarks() and not modal(screen,'Replace bookmark?',[label],confirm=True):continue
                            add_bookmark(label,project.root,row['name'] if row else '');notice='Bookmark saved.'
                    elif k==ord('b'):
                        choices=[(n+' | '+v[0]+' / '+v[1],v) for n,v in sorted(bookmarks().items())]
                        target=choose(screen,'Bookmarks',choices,put,keypress) if choices else None
                        if target:switch_tab(Project.load(Path(target[0])/'experiments.toml'),target[1] or None)
                        elif not choices:notice='No bookmarks. gm adds one.'
                    elif k==ord('z'):
                        found=global_finder(screen,parent_entries)
                        if found:switch_tab(*found)
                    else:
                        active=selected_run(); values=[('Project directory',str(project.root)),('Experiment',row['name'] if row else ''),('Job ID',active['id'] if active else ''),('Run directory',str(active['path']) if active else ''),('Saved command',read(active['path']/'spec/command') if active else '')]
                        if os.environ.get('SLURM_TUI_OSC52')=='1':
                            value=choose(screen,'Copy selected object',[(label,value) for label,value in values if value],put,keypress)
                            if value is not None:
                                from polish import clipboard_sequence
                                sys.stdout.write(clipboard_sequence(value));sys.stdout.flush();notice='Clipboard request sent (terminal support required).'
                        else:modal(screen,'Selected object',[value for label,value in values])
                except (ProjectError,OSError,ValueError) as exc:modal(screen,'Action unavailable',[str(exc)])
                continue
            if visual is not None and k not in (ord('j'),ord('k'),curses.KEY_DOWN,curses.KEY_UP,ord('g'),ord('G'),curses.KEY_HOME,curses.KEY_END,curses.KEY_NPAGE,curses.KEY_PPAGE,4,21):visual=None
            # h/l traverse hierarchy without wrapping. At experiment level h opens the parent project list.
            if k in (ord('h'),curses.KEY_LEFT) and focus==0: k=ord('P')
            if k in (ord('l'),curses.KEY_RIGHT,10,13,curses.KEY_ENTER):
                if focus==0 and row:
                    active=selected_run(); run_key=active['record'] if active else None
                    save_run_cursor(); focus=2; detail_offset=0
                elif focus==2 and selected_run():
                    run_key=selected_run()['record']; save_run_cursor(); focus=1; artifact_index=0; detail_offset=0
                elif focus==2: notice='No matching runs to inspect.' if row and row['runs'] else 'No recorded runs to inspect.'
                elif focus==1 and selected_run():
                    target=selected_run(); name=ARTIFACTS[artifact_index]
                    try:
                        if name in ('stdout','stderr','Batch script','Execution receipt','Run history'):
                            path=artifact_path(target,name)
                            if path is None: raise ProjectError('Artifact path unavailable')
                            view_log(screen,path,put,keypress,settings['preview']['max_bytes'])
                        elif name=='Overview': modal(screen,'Selected saved run',backend('show',target['record']).splitlines())
                        else: modal(screen,'Saved configuration' if name=='Configuration' else name,artifact_preview((target,name)))
                    except (ProjectError,OSError,ValueError) as exc: modal(screen,'Artifact unavailable',[str(exc)])
            elif k in (ord('h'),curses.KEY_LEFT):
                focus=2 if focus==1 else 0; detail_offset=0
            elif k in (9,curses.KEY_BTAB):
                focus=(0,2,1)[((0,2,1).index(focus)+(1 if k==9 else -1))%3]; detail_offset=0
                if focus==1 and not selected_run(): focus=2
            elif k in (ord('1'),ord('2'),ord('3')):
                focus={ord('1'):0,ord('2'):2,ord('3'):1}[k]; detail_offset=0
                if focus==1 and not selected_run(): focus=2
            elif k in (ord('j'),curses.KEY_DOWN,ord('k'),curses.KEY_UP,curses.KEY_NPAGE,curses.KEY_PPAGE,curses.KEY_HOME,curses.KEY_END,ord('g'),ord('G'),4,21):
                delta={4:max(1,(h-7)//2),21:-max(1,(h-7)//2),ord('j'):1,curses.KEY_DOWN:1,ord('k'):-1,curses.KEY_UP:-1,curses.KEY_NPAGE:max(1,h-7),curses.KEY_PPAGE:-max(1,h-7),ord('g'):-10**6,curses.KEY_HOME:-10**6,ord('G'):10**6,curses.KEY_END:10**6}[k]
                if focus==0:
                    new=max(0,min(max(0,len(rows)-1),selected+delta))
                    if new!=selected:
                        save_run_cursor(); selected=new; restore_run_cursor()
                    if visual: marked=range_marks(rows,visual[0],selected,visual[1],visual[2]) & set(project.experiments)
                    detail_offset=0
                elif focus==2 and run_items():
                    runs=run_items(); active=selected_run(); ix=run_cache[4].get(active['record'],0) if active else 0
                    run_key=runs[max(0,min(len(runs)-1,ix+delta))]['record']; save_run_cursor(); detail_offset=0
                elif focus==1: artifact_index=max(0,min(len(ARTIFACTS)-1,artifact_index+delta)); detail_offset=0
            elif k in (ord('/'),ord('f'),ord(','),ord('n'),ord('N')) and focus in (0,2):
                old=selected_run() if focus==2 else row
                if k==ord('f'):
                    value=prompt(screen,'Filter current list (state:failed, name, ID; empty clears)',filters[focus],put,keypress,search_preview(all_rows if focus==0 else (row['runs'] if row else [])))
                    if value is not None: filters[focus]=value
                elif k==ord(','):
                    value=sort_picker(screen)
                    if value is not None: orders[focus]=value
                elif k==ord('/'):
                    value=prompt(screen,'Find in current list',searches[focus],put,keypress,search_preview(rows if focus==0 else run_items()))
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
                prefs=configure(screen,prefs,put,keypress,modal,save=save_manager) if not legacy else configure(screen,prefs,put,keypress,modal); notice='Display settings updated.'
            elif k in (ord('i'),ord('A')):
                if future is not None: notice='Wait for synchronization.'; continue
                if k==ord('i') and (focus!=0 or not row or row['name'] not in project.experiments): notice='Select a declared experiment first.'; continue
                try:
                    updated=(edit_definition if legacy else typed_editor)(screen,project,row['name'] if row else '',k==ord('A'),put,keypress,modal)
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
                new,discarded=choose_project()
                if new is None and discarded:break
                if new is not None and not legacy:
                    switch_tab(new)
                elif new is not None and new.root==project.root:
                    changed=new.raw!=project.raw
                    project=register(new); marked.intersection_update(project.experiments)
                    if changed: reuse.clear()
                    update_catalog(project)
                    change_rows(index.rows(project)); notice='Project reloaded.' if changed else 'Returned to '+project.name
                elif new is not None:
                    if not discarded and (marked or reuse) and not modal(screen,'Switch project?',['Discard current marked experiments and reuse selections?'],confirm=True): continue
                    save_run_cursor()
                    if not discarded:project_cursors[str(project.root)]=(row['name'] if row else None,dict(run_cursors))
                    project=register(new); remember(project); update_catalog(project); all_rows=index.rows(project); rows=all_rows; generation+=1
                    filters={0:'',2:''}; searches={0:'',2:''}; orders={0:('default',False),2:('default',False)}
                    name,run_cursors=project_cursors.get(str(project.root),(None,{}))
                    selected=next((i for i,r in enumerate(rows) if r['name']==name),0)
                    offset=focus=0; restore_run_cursor(); marked.clear(); reuse.clear(); sequential=False
                    notice='Project switched: '+project.name
            elif k==ord('m'): sequential=not sequential
            elif k==ord('r'): refresh_now()
            elif k in (ord('M'),ord('X')) and not legacy:
                active=selected_run()
                if not active:notice='Select a saved run first.';continue
                try:
                    from notebook import load,update,lines,report
                    if k==ord('X'):modal(screen,'Research report (Markdown)',report(project,[active['record']]).splitlines())
                    else:
                        data=load(project,active);modal(screen,'Research notebook',lines(data))
                        action=choose(screen,'Notebook action',[('Append note','note'),('Add tag','add-tag'),('Remove tag','remove-tag'),('Attach project file reference','artifact'),('Remove artifact reference','remove-artifact'),('Toggle paper result','paper-result')],put,keypress)
                        if action:
                            if action=='paper-result':value=not data['paper_result']
                            elif action=='remove-artifact':value=choose(screen,'Remove reference only',[(a['path'],a['path']) for a in data['artifacts']],put,keypress)
                            elif action=='remove-tag':value=choose(screen,'Remove tag',[(t,t) for t in data['tags']],put,keypress)
                            else:value=prompt(screen,{'note':'Append research note','add-tag':'Add tag','artifact':'Existing file within project'}[action],'',put,keypress)
                            if value is not None and modal(screen,'Save research annotation?',[action,str(value),'Saved job specification and scheduler state are unchanged.'],confirm=True):
                                update(project,active['record'],action,value);generation+=1;notice='Research annotation saved.'
                except (ProjectError,OSError,ValueError) as exc:modal(screen,'Research notebook unavailable',[str(exc)])
            elif k==ord('U') and not legacy:
                active=selected_run()
                if not active:notice='Select a saved run first.';continue
                try:
                    from resources import query,cached,render
                    data=cached(project,active)
                    if modal(screen,'Resource usage',render(data).splitlines()+['','y: request fresh resource statistics (read-only Slurm query).'],confirm=True):
                        modal(screen,'Resource usage',render(query(project,active['record'])).splitlines());generation+=1
                except (ProjectError,OSError,ValueError) as exc:modal(screen,'Usage unavailable',[str(exc)])
            elif k==ord('Q') and not legacy:
                active=selected_run()
                if not active:notice='Select a saved run first.';continue
                try:
                    from comparison import compare,render
                    candidates=[(f'{a["name"]} | {a["id"] or a["record"]} | {a["state"]}',a['record']) for r in all_rows for a in r['runs'] if a['record']!=active['record']]
                    key=choose(screen,'Compare with saved run',candidates,put,keypress)
                    if key:modal(screen,'Run comparison',render(compare(project,active['record'],key)).splitlines())
                except (ProjectError,OSError,ValueError) as exc:modal(screen,'Comparison unavailable',[str(exc)])
            elif k==ord('T'):
                active=selected_run()
                if active:
                    from preview import load_preview
                    time_info=load_preview(active)['time']
                    if modal(screen,'Job time management',time_info+['Inspect live limits and prepare an increase?', 'Running or suspended job extensions may require administrator permission. No change is made during inspection.'],confirm=True):
                        if future is not None:notice='Wait for synchronization.';continue
                        try:
                            info=inspect_limit(project,active['record']);text=prompt(screen,'Additional minutes (current limit '+duration(info['limit'])+')','60',put,keypress)
                            if text is not None:
                                if not text.isascii() or not text.isdigit() or len(text)>6:raise ProjectError('Enter a positive number of minutes')
                                extra=int(text);target=proposed_limit(info,extra)
                                if modal(screen,'Request wall-time increase?',[f'Job {info["job_id"]}: {info["state"]}',f'Current: {duration(info["limit"])} | Proposed: {duration(target)}','Partition maximum: '+(duration(info['max']) if info['max'] is not None else 'UNLIMITED'),'Slurm enforces permissions and limits. No retries.'],confirm=True):
                                    result=extend(project,info,extra);refresh_now();modal(screen,'Time-limit request result',[result])
                        except (ProjectError,OSError,ValueError) as exc:modal(screen,'Time-limit request unavailable',[str(exc)])
                else: notice='Select a recorded run first.'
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
            elif k==ord('?') and not legacy:
                modal(screen,'Project help',['h/l parent/open | j/k move | Space mark | Ctrl-a mark visible | Esc end visual mode','In Projects, d removes the highlighted registry entry without deleting files or cancelling jobs.','All scheduler mutations require confirmation. No automatic retries.',*[seq+'  '+ACTIONS[action][1] for seq,action in sorted(mapping.items())]])
            elif k==ord('?'):
                modal(screen,'Project help',['Explorer: / find, n/N next/previous, f filter (state:failed), comma sort, [/] scroll preview, C display settings, i edit selected definition, A add definition. o/x log viewer: / search, F follow, r reload. Marks remain active when hidden; review submission scope carefully.','h/Left: parent (details > runs > experiments > projects). l/Right/Enter: open selected item. P: project list. 1 experiments / 2 run history / 3 details. Tab: alternate pane shortcut. j/k: move or scroll. Space: mark experiments. v: preview selected plan. s/R: preview and explicitly submit selected/marked experiments. a: review/submit ALL experiments. J: recent submission journals. I: synchronization diagnostics. c: confirm cancellation of a blocked pending job. CLI archive/restore handles unresolved records. m: toggle sequential mode.','Selected experiments include prerequisites as NEW runs. u toggles reuse of the selected successful run in history/details, or latest successful run in the experiment pane (plan verifies configuration). CLI --reuse selects an exact job ID. No automatic retry.','e: edit experiments.toml using EDITOR. o/x: selected run stdout/stderr. H: full saved run details. E: edit the selected historical run in the original Bash editor. L: original Bash TUI. r: sync. q: quit.'])
            elif k in (ord('v'),ord('s'),ord('R'),ord('a')):
                if not legacy and focus!=0:notice='Return to experiment definitions before planning or submitting.';continue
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
                        view_log(screen,path,put,keypress,settings['preview']['max_bytes'])
                    else: modal(screen,'Selected saved run',backend('show',latest['record']).splitlines())
                except (ProjectError,OSError,ValueError) as e: modal(screen,'Operation unavailable',[str(e)])
            else: dirty=False
    finally:
        # No daemon; an in-flight sync is allowed to finish to preserve its lock.
        persist(); previews.close(); artifact_worker.close()
        pool.shutdown(wait=True,cancel_futures=True)
