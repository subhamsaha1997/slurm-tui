"""Curses controls for local search, configuration and log viewing."""
from __future__ import annotations
import curses
import time
import tomllib
from pathlib import Path
from explorer import COLUMNS, candidate, literal, LogTail, save_definition, save_preferences
from model import KEYS, ProjectError
from surface import Dialog


def prompt(screen, title, initial, put, keypress, suggestions=None):
    value=initial; pos=len(value)
    while True:
        dialog=Dialog(screen,title);h,w=dialog.h,dialog.w
        start=max(0,pos-max(1,w-5)); put(screen,2,0,'> '+value[start:])
        if suggestions:
            for i,label in enumerate(suggestions(value,max(0,h-5)),4):
                put(screen,i,0,label)
        put(screen,h-1,0,'Enter accept | Esc cancel | Ctrl-U clear | arrows edit',curses.A_REVERSE)
        try: screen.move(2,min(w-1,2+pos-start)); curses.curs_set(1)
        except curses.error: pass
        screen.refresh()
        k=keypress(screen,text_input=True)
        while k==-1: k=keypress(screen,text_input=True)
        if isinstance(k,str):
            value=value[:pos]+k[:max(0,16384-len(value))]+value[pos:]; pos=min(len(value),pos+len(k)); continue
        if k==27: result=None; break
        if k in (10,13,curses.KEY_ENTER): result=value; break
        if k==12: screen.clear()
        elif k==21: value=''; pos=0
        elif k in (curses.KEY_BACKSPACE,127,8) and pos: value=value[:pos-1]+value[pos:]; pos-=1
        elif k==curses.KEY_DC: value=value[:pos]+value[pos+1:]
        elif k==curses.KEY_LEFT: pos=max(0,pos-1)
        elif k==curses.KEY_RIGHT: pos=min(len(value),pos+1)
        elif k==curses.KEY_HOME: pos=0
        elif k==curses.KEY_END: pos=len(value)
        elif 32<=k<=126 and len(value)<16384: value=value[:pos]+chr(k)+value[pos:]; pos+=1
    try: curses.curs_set(0)
    except curses.error: pass
    return result


def choose(screen,title,options,put,keypress):
    if not options: return None
    selected=0; offset=0
    while True:
        dialog=Dialog(screen,title);h,w=dialog.h,dialog.w
        page=max(1,h-3); offset=min(offset,selected); offset=max(offset,selected-page+1)
        for i,(label,value) in enumerate(options[offset:offset+page],offset): put(screen,i-offset+1,0,label,curses.A_REVERSE if i==selected else 0)
        dialog.finish('j/k move | l/Enter choose | h/Esc/q back')
        k=keypress(screen)
        while k==-1: k=keypress(screen)
        if k==12: screen.clear(); continue
        if k in (27,ord('q'),ord('h'),curses.KEY_LEFT): return None
        if k in (10,13,ord('l'),curses.KEY_RIGHT) and h>=10 and w>=40: return options[selected][1]
        if k in (ord('j'),curses.KEY_DOWN): selected=min(len(options)-1,selected+1)
        elif k in (ord('k'),curses.KEY_UP): selected=max(0,selected-1)


def editor(screen, project, name, create, put, keypress, modal):
    if create:
        name=prompt(screen,'New experiment name','',put,keypress)
        if name is None: return None
        if name in project.experiments: raise ProjectError('Experiment already exists')
    values={} if create else dict(project.experiments[name]); fields=['command','description','directory','partition','cpus','memory','time','gpus','environment','profile','depends_on','progress','requeue']
    fields+=sorted((KEYS|{'description','depends_on'})-set(fields)); selected=0; offset=0
    while True:
        dialog=Dialog(screen,'Experiment editor: '+name,'Override fields (blank = inherit). Values use TOML syntax.');h,w=dialog.h,dialog.w
        page=max(1,h-4); offset=min(offset,selected); offset=max(offset,selected-page+1)
        for i,field in enumerate(fields[offset:offset+page],offset):
            value=literal(values[field]) if field in values else '(inherit '+literal(project.defaults[field])+')' if field in project.defaults else '(unset)'
            put(screen,i-offset+2,0,f'{field:16} {value}',curses.A_REVERSE if i==selected else 0)
        dialog.finish('j/k field | l/Enter edit | S review/save | h/Esc discard')
        k=keypress(screen)
        while k==-1: k=keypress(screen)
        if k==12: screen.clear(); continue
        if k in (27,ord('h'),ord('q')): return None
        if h<10 or w<40: continue
        if k in (ord('j'),curses.KEY_DOWN): selected=min(len(fields)-1,selected+1)
        elif k in (ord('k'),curses.KEY_UP): selected=max(0,selected-1)
        elif k in (ord('l'),10,13,curses.KEY_RIGHT):
            field=fields[selected]; initial=literal(values[field]) if field in values else ''
            text=prompt(screen,'Edit '+field+' (TOML value; empty clears override)',initial,put,keypress)
            if text is None: continue
            if not text.strip(): values.pop(field,None); continue
            try:
                parsed=tomllib.loads('value='+text)
                if set(parsed)!={'value'}: raise ValueError('Enter one TOML value only')
                literal(parsed['value']); values[field]=parsed['value']
            except (ValueError,ProjectError) as exc: modal(screen,'Invalid value',[str(exc)])
        elif k==ord('S'):
            try:
                updated=candidate(project,name,values,create)
                updated.resolve(name)  # validate effective fields using the local backend (no scheduler calls)
                if modal(screen,'Save experiment definition?',[f'Project: {project.root}',f'Experiment: {name}','Only this definition is rewritten; comments inside its table may be replaced. No jobs submitted.',*[f'{k} = {literal(v)}' for k,v in values.items()]],confirm=True):
                    return save_definition(project,updated)
            except (ValueError,ProjectError,OSError) as exc: modal(screen,'Cannot save definition',[str(exc)])


def configure(screen,prefs,put,keypress,modal,save=save_preferences):
    options=[('Experiment columns','experiment_columns'),('Run columns','run_columns'),('Panel ratios','ratio'),('Toggle color','color')]
    key=choose(screen,'Workspace display settings',options,put,keypress)
    if key is None: return prefs
    new=dict(prefs)
    if key=='color': new[key]=not new[key]
    else:
        initial=','.join(map(str,prefs[key])); title='Comma-separated '+('parent,current,preview ratios (1-12)' if key=='ratio' else 'columns: '+', '.join(sorted(COLUMNS[key])))
        text=prompt(screen,title,initial,put,keypress)
        if text is None: return prefs
        parts=[v.strip() for v in text.split(',') if v.strip()]
        try:
            if key=='ratio':
                vals=list(map(int,parts)); assert len(vals)==3 and all(1<=v<=12 for v in vals); new[key]=vals
            else:
                assert len(set(parts))==len(parts) and set(parts)<=COLUMNS[key]; new[key]=parts
        except (ValueError,AssertionError): modal(screen,'Invalid display settings',[title]); return prefs
    try: save(new)
    except (OSError,ValueError,ProjectError) as exc: modal(screen,'Cannot save display settings',[str(exc)]); return prefs
    return new


def view_log(screen,path,put,keypress,limit=65536):
    """Read a bounded tail; follow polls only while explicitly enabled."""
    tail=LogTail(path,limit);lines=[]; start=size=0; pos=0; horizontal=0; follow=False; query=''; status=''; dirty=True; next_poll=0; need_read=True
    while True:
        h,w=screen.getmaxyx(); page=max(1,h-4)
        if need_read or (follow and time.monotonic()>=next_poll):
            first_read=need_read and size==0 and not lines; need_read=False; next_poll=time.monotonic()+1
            try:
                new,start_new,size_new=tail.read(); changed=(new,start_new,size_new)!=(lines,start,size)
                lines,start,size=new,start_new,size_new; status=''; dirty=dirty or changed
                if follow or first_read: pos=max(0,len(lines)-page)
            except (OSError,ProjectError) as exc:
                message=str(exc); dirty=dirty or status!=message; status=message; lines=[]; start=size=0
        if dirty:
            pos=max(0,min(pos,max(0,len(lines)-1))); dialog=Dialog(screen,'Log viewer: '+str(path),f'{"FOLLOW" if follow else "PAUSED"} | bytes {start}-{size} | bounded tail '+str(limit//1024)+' KiB'+(' | '+status if status else ''))
            for i,line in enumerate(lines[pos:pos+page],2): put(screen,i,0,line[horizontal:],curses.A_BOLD if query and query.casefold() in line.casefold() else 0)
            dialog.finish('jk scroll | HL horizontal | / find | n/N | F follow | r reload | h/q back',f'Line {pos+1 if lines else 0}/{len(lines)}'+(' | find: '+query if query else ''));dirty=False
        k=keypress(screen)
        if k==-1: continue
        if k in (ord('q'),ord('h'),27,curses.KEY_LEFT): return
        dirty=True
        if k==ord('F'): follow=not follow; need_read=follow
        elif k==ord('r'): tail.identity=None;need_read=True
        elif k in (ord('H'),ord('L')): horizontal=max(0,horizontal+(-20 if k==ord('H') else 20))
        elif k==12: screen.clear()
        elif k in (ord('j'),ord('k'),curses.KEY_DOWN,curses.KEY_UP,curses.KEY_NPAGE,curses.KEY_PPAGE,ord('g'),ord('G')):
            follow=False; pos+= {ord('j'):1,curses.KEY_DOWN:1,ord('k'):-1,curses.KEY_UP:-1,curses.KEY_NPAGE:page,curses.KEY_PPAGE:-page,ord('g'):-10**9,ord('G'):10**9}[k]
            pos=min(pos,max(0,len(lines)-page))
        elif k==ord('/'):
            value=prompt(screen,'Find in current log window',query,put,keypress)
            if value is not None: query=value; k=ord('n')
        if k in (ord('n'),ord('N')) and query and lines:
            follow=False; direction=1 if k==ord('n') else -1
            match=next(((pos+direction*i)%len(lines) for i in range(1,len(lines)+1) if query.casefold() in lines[(pos+direction*i)%len(lines)].casefold()),None)
            if match is not None: pos=match; horizontal=max(0,lines[match].casefold().find(query.casefold())-max(0,w//3))
