"""Typed experiment controls and bounded local directory browsing."""
from __future__ import annotations
import curses
from difflib import unified_diff
from dataclasses import replace
import os,re,shlex
from pathlib import Path
from model import KEYS, ProjectError, require, backend, absolute, validate_layer
from explorer import candidate, save_definition, ui_path
from explorer_ui import prompt, choose
from surface import Dialog
from preview import seconds

FIELDS_ORDER=['command','description','directory','partition','cpus','nodes','tasks','memory','time','gpus','environment','profile','depends_on','progress','requeue']
RESET=object()
CANCEL=object()


def parse_field(field,text):
    if field in {'cpus','nodes','tasks'}:
        require(re.fullmatch(r'[1-9][0-9]{0,6}',text) is not None,'Enter a positive integer (1-9999999)');return int(text)
    if field=='memory':require(re.fullmatch(r'[1-9][0-9]*[KkMmGgTt]?',text) is not None,'Memory: positive amount, e.g. 4G or 4096')
    if field=='time':require(re.fullmatch(r'(?:[0-9]+-)?[0-9]+:[0-5][0-9]:[0-5][0-9]',text) is not None and (seconds(text) or 0)>0,'Use HH:MM:SS or D-HH:MM:SS')
    if field=='gpus':require(not text or re.fullmatch(r'(?:[A-Za-z0-9_.-]+:)?[1-9][0-9]*',text) is not None,'Use GPU count or type:count (blank means none)')
    if field=='depends_on':return list(dict.fromkeys(x.strip() for x in text.split(',') if x.strip()))
    if field in {'progress','requeue'}:require(text in ('true','false'),'Expected true or false');return text=='true'
    if field!='description':validate_layer({field:text},field)
    return text


def list_directory(path, files=False, limit=500):
    """No recursion. Bound enumeration, distinguish truncation rather than hide it."""
    rows=[];truncated=False
    with os.scandir(path) as iterator:
        for i,e in enumerate(iterator):
            if i>=limit:truncated=True;break
            try:
                if e.is_dir():rows.append((e.name+'/',Path(e.path),True))
                elif files and e.is_file():rows.append((e.name,Path(e.path),False))
            except OSError:continue
    return sorted(rows,key=lambda e:(not e[2],e[0].casefold(),e[0])),truncated


def browse(screen,start,files,put,keypress,modal):
    path=Path(start).expanduser().resolve()
    if not path.is_dir():path=path.parent if path.parent.is_dir() else Path.home()
    cursor=0;query=''
    while True:
        try:items,truncated=list_directory(path,files)
        except OSError as exc:modal(screen,'Directory unavailable',[str(exc)]);return CANCEL
        items=[x for x in items if query.casefold() in x[0].casefold()];cursor=min(cursor,max(0,len(items)-1));dialog=Dialog(screen,'File picker: '+str(path),('First 500 directory entries' if truncated else 'Local paths')+(' | filter: '+query if query else ''))
        page=max(1,dialog.h-5);start=max(0,min(cursor,max(0,len(items)-page)))
        for i,(name,_,isdir) in enumerate(items[start:start+page],start):put(screen,i-start+2,0,name,curses.A_REVERSE if i==cursor else 0)
        dialog.finish('jk move | h parent | l open | Enter choose | / filter | Tab path | Esc cancel')
        k=keypress(screen)
        while k==-1:k=keypress(screen)
        if k in (27,ord('q')):return CANCEL
        if k in (ord('h'),curses.KEY_LEFT):path=path.parent;cursor=0;query=''
        elif k in (ord('j'),curses.KEY_DOWN):cursor=min(max(0,len(items)-1),cursor+1)
        elif k in (ord('k'),curses.KEY_UP):cursor=max(0,cursor-1)
        elif k in (ord('l'),curses.KEY_RIGHT) and items and items[cursor][2]:path=items[cursor][1];cursor=0;query=''
        elif k in (10,13,curses.KEY_ENTER) and dialog.h>=10 and dialog.w>=40:
            if files:
                if items and not items[cursor][2]:return str(items[cursor][1])
                if items:path=items[cursor][1];cursor=0;query=''
            else:return str(path)
        elif k==ord('/'):
            text=prompt(screen,'Filter paths (empty clears)',query,put,keypress)
            if text is not None:query=text;cursor=0
        elif k==9:
            text=prompt(screen,'Enter directory or file path',str(path)+'/',put,keypress)
            if text:
                target=Path(absolute(path,text))
                if target.is_dir():path=target;cursor=0;query=''
                elif files and target.is_file():return str(target)
                else:modal(screen,'Path unavailable',[str(target)])


def dependency_picker(screen,project,name,initial,put,keypress):
    names=[n for n in project.experiments if n!=name];selected=set(initial);cursor=0
    while True:
        d=Dialog(screen,'Prerequisites: '+name);page=max(1,d.h-3);start=max(0,min(cursor,max(0,len(names)-page)))
        for i,n in enumerate(names[start:start+page],start):put(screen,i-start+1,0,('[x] ' if n in selected else '[ ] ')+n,curses.A_REVERSE if i==cursor else 0)
        d.finish('jk move | Space toggle | Enter accept | Esc cancel')
        k=keypress(screen)
        while k==-1:k=keypress(screen)
        if k==27:return CANCEL
        if k in (10,13,curses.KEY_ENTER):return [n for n in names if n in selected]
        if names and k==32:selected.symmetric_difference_update({names[cursor]})
        if k in (ord('j'),curses.KEY_DOWN):cursor=min(max(0,len(names)-1),cursor+1)
        elif k in (ord('k'),curses.KEY_UP):cursor=max(0,cursor-1)


def multiline(screen,field,initial,put,keypress):
    lines=initial.split('\n');cursor=0
    while True:
        d=Dialog(screen,'Multiline '+field);page=max(1,d.h-3);start=max(0,min(cursor,max(0,len(lines)-page)))
        for i,line in enumerate(lines[start:start+page],start):put(screen,i-start+1,0,f'{i+1}: '+line,curses.A_REVERSE if i==cursor else 0)
        d.finish('jk move | l edit line | a insert after | d delete | S accept | Esc cancel')
        k=keypress(screen)
        while k==-1:k=keypress(screen)
        if k==27:return CANCEL
        if d.h<10 or d.w<40:continue
        if k==ord('S'):return '\n'.join(lines)
        if k in (ord('j'),curses.KEY_DOWN):cursor=min(len(lines)-1,cursor+1)
        elif k in (ord('k'),curses.KEY_UP):cursor=max(0,cursor-1)
        elif k==ord('d'):lines.pop(cursor);lines=lines or [''];cursor=min(cursor,len(lines)-1)
        elif k in (ord('a'),ord('l'),10,13,curses.KEY_ENTER):
            text=prompt(screen,'Edit line','' if k==ord('a') else lines[cursor],put,keypress)
            if text is not None:
                if k==ord('a'):cursor+=1;lines.insert(cursor,text)
                else:lines[cursor]=text


def typed_editor(screen,project,name,create,put,keypress,modal):
    if create:
        name=prompt(screen,'New experiment name','',put,keypress)
        if not name:return None
        require(name not in project.experiments,'Experiment already exists')
    values={} if create else dict(project.experiments[name]); fields=FIELDS_ORDER+sorted((KEYS|{'description','depends_on'})-set(FIELDS_ORDER));cursor=0;effective=dict(project.defaults)
    # Resolving a definition validates shell syntax but does not execute the workload.
    try:
        baseline=replace(project,experiments={name:{'command':project.defaults.get('command','true')}})
        effective.update(baseline.resolve(name)['spec']);effective['command']=project.defaults.get('command','')
        effective['requeue']=effective.get('requeue')=='yes'
    except (ProjectError,OSError):pass
    while True:
        d=Dialog(screen,'Experiment editor: '+name,'Override or inherit | b browse/pick | m multiline command/setup');page=max(1,d.h-4);start=max(0,min(cursor,max(0,len(fields)-page)))
        for i,k in enumerate(fields[start:start+page],start):
            val=values.get(k,effective.get(k,''));label='override' if k in values else 'inherited/current' if k in effective else 'unset'
            put(screen,i-start+2,0,f'{k:16} {str(val):40.40} [{label}]',curses.A_REVERSE if i==cursor else 0)
        d.finish('jk field | Enter edit | b picker | Backspace inherit | Ctrl-S/S review | Esc discard')
        k=keypress(screen)
        while k==-1:k=keypress(screen)
        if k in (27,ord('h'),ord('q')):return None
        if d.h<10 or d.w<40:continue
        if k in (ord('j'),curses.KEY_DOWN):cursor=min(len(fields)-1,cursor+1);continue
        if k in (ord('k'),curses.KEY_UP):cursor=max(0,cursor-1);continue
        field=fields[cursor];initial=values.get(field,project.defaults.get(field,effective.get(field,'')))
        try:
            if k in (127,8,curses.KEY_BACKSPACE):values.pop(field,None)
            elif k==ord('m') and field in ('command','setup'):
                val=multiline(screen,field,str(initial),put,keypress)
                if val is not CANCEL:values[field]=val
            elif k in (ord('b'),10,13,ord('l'),curses.KEY_RIGHT):
                val=CANCEL
                if field in {'progress','requeue'}:
                    opt=choose(screen,'Set '+field,[('Enabled',True),('Disabled',False),('Inherit',RESET)],put,keypress);val=CANCEL if opt is None else opt
                elif field=='depends_on':val=dependency_picker(screen,project,name,values.get(field,[]),put,keypress)
                elif field in ('directory','output','env_target') and k==ord('b'):val=browse(screen,absolute(project.root,str(initial or '.')),field=='env_target',put,keypress,modal)
                elif field=='command' and k==ord('b'):
                    found=browse(screen,absolute(project.root,str(values.get('directory',project.defaults.get('directory','.')))),True,put,keypress,modal)
                    if found is not CANCEL:val=(str(initial)+' ' if initial else 'python ')+shlex.quote(found)
                elif field=='environment' and k==ord('b'):
                    base=ui_path().parent/'environments';profiles=sorted(x.name for x in base.glob('*') if x.is_dir() and not x.name.startswith('.'))
                    val=choose(screen,'Environment profile',[('Inherit defaults',RESET),('Auto (opt-in)','auto'),*[(n,n) for n in profiles]],put,keypress);val=CANCEL if val is None else val
                elif field=='profile' and k==ord('b'):
                    val=choose(screen,'Resource profile',[(n,n) for n in ('cpu','gpu','quick','preemptable')],put,keypress) or CANCEL
                elif field=='partition' and k==ord('b'):
                    output=backend('resources');names=sorted({line.split('|')[0].rstrip('*') for line in output.splitlines() if '|' in line})
                    val=choose(screen,'Visible partitions (not proof of access)',[(n,n) for n in names],put,keypress) if names else CANCEL
                    if val is None:val=CANCEL
                else:
                    text=prompt(screen,'Edit '+field+' (plain value)',str(initial) if initial is not None else '',put,keypress)
                    if text is not None:val=parse_field(field,text)
                if val is RESET:values.pop(field,None)
                elif val is not CANCEL:values[field]=val
            elif k in (ord('S'),19):
                updated=candidate(project,name,values,create);updated.resolve(name)
                diff=list(unified_diff(project.raw.splitlines(),updated.raw.splitlines(),fromfile='current',tofile='proposed',lineterm=''))
                if modal(screen,'Save experiment definition?', ['No jobs submitted. Comments inside rewritten table may change.',*diff],confirm=True):return save_definition(project,updated)
        except (ProjectError,OSError,ValueError) as exc:modal(screen,'Cannot edit definition',[str(exc)])
