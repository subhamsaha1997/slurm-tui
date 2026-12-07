"""Validated explorer keymaps and local navigation persistence."""
from __future__ import annotations
import json
from pathlib import Path
import tomllib
from model import atomic_json, read, state_dir, ProjectError, require
from explorer import ui_path

# Each action has one internal dispatch key; menu and custom keymaps use action names.
ACTIONS={
 'submit_selected':('s','Submit selected experiments'), 'submit_all':('a','Submit all experiments'),
 'preview_plan':('v','Preview plan'), 'rerun':('E','Edit and rerun saved job'),
 'cancel_blocked':('c','Cancel blocked job'), 'job_time':('T','Job time management'),
 'edit_definition':('i','Edit experiment'), 'create_definition':('A','Create experiment'),
 'external_editor':('e','Edit TOML externally'), 'refresh':('r','Refresh Slurm'),
 'projects':('P','Projects'), 'stdout':('o','Open stdout'), 'stderr':('x','Open stderr'),
 'diagnostics':('I','Synchronization diagnostics'), 'journals':('J','Submission journals'),
 'settings':('C','Display settings'), 'tab_open':('O','Open project in tab'),
 'tab_next':('>','Next tab'), 'tab_previous':('<','Previous tab'), 'tab_close':('W','Close tab'),
 'bookmark_add':('B','Bookmark current project / experiment'), 'bookmark_jump':('b','Jump to bookmark'),
 'global_find':('z','Find project or experiment'), 'first':('g','First item'),
 'visual':('V','Visual selection'), 'visual_remove':('D','Visual deselection'),
 'research_notebook':('M','Research notebook'), 'research_report':('X','Research report'), 'resource_usage':('U','Resource usage'), 'compare_runs':('Q','Compare saved runs'), 'history_back':('(','Previous location in tab'), 'history_forward':(')','Next location in tab'), 'help':('?','Contextual help'), 'sort':(',','Sort current list'), 'filter':('f','Filter current list'),
 'search':('/','Find in current list'), 'copy_id':('Y','Show selected job ID / path / command')}
DEFAULT_KEYS={'ss':'submit_selected','sa':'submit_all','sp':'preview_plan','sr':'rerun','sc':'cancel_blocked','st':'job_time',
 'ee':'edit_definition','ex':'external_editor','a':'create_definition','A':'create_definition','i':'edit_definition',
 'tn':'tab_open','tl':'tab_next','th':'tab_previous','tc':'tab_close',
 'gg':'first','dc':'compare_runs','du':'resource_usage','dn':'research_notebook','de':'research_report','g[':'history_back','g]':'history_forward','gb':'bookmark_jump','gm':'bookmark_add','gp':'projects','yy':'copy_id',
 'v':'visual','V':'visual_remove','z':'global_find','r':'refresh','P':'projects','o':'stdout','x':'stderr','I':'diagnostics','J':'journals','C':'settings','?':'help',',':'sort','f':'filter','/':'search'}
RESERVED=set('hjklq nNuRmH123[]G:') # core traversal and legacy run actions cannot be rebound

def validate_keymap(mapping):
    require(isinstance(mapping,dict),'[keys] must be a table')
    result={}
    for seq,action in mapping.items():
        require(isinstance(seq,str) and 1<=len(seq)<=2 and all(33<=ord(c)<=126 for c in seq), 'Key sequences must be one or two printable ASCII keys')
        require(seq[0] not in RESERVED,'Reserved navigation key: '+seq)
        require(isinstance(action,str) and action in ACTIONS,'Unknown action: '+str(action))
        result[seq]=action
    require(not any(a!=b and b.startswith(a) for a in result for b in result),'Ambiguous key sequence prefix')
    return result

def keymap():
    p=ui_path().with_name('keymap.toml')
    if not p.exists(): return dict(DEFAULT_KEYS)
    data=tomllib.loads(p.read_text(encoding='utf-8'))
    require(set(data)=={'keys'},'keymap.toml requires [keys]')
    return validate_keymap(data['keys'])

def action_code(action): return ord(ACTIONS[action][0])

def navigation_path():return state_dir()/'workspace-navigation.json'
def load_navigation():
    try:
        data=json.loads(read(navigation_path()))
        if not isinstance(data,dict) or data.get('schema_version')!=1:return {}
        return data
    except (OSError,ValueError): return {}

def save_navigation(tabs,cursors,current):
    # Never persist pending mutations, marks, or reuse authorizations across sessions.
    atomic_json(navigation_path(),{'schema_version':1,'tabs':list(tabs),'cursors':cursors,'current':current})

def bookmarks_path():return ui_path().with_name('bookmarks.json')
def bookmarks():
    try:
        value=json.loads(read(bookmarks_path()))
        return {k:v for k,v in value.items() if isinstance(k,str) and isinstance(v,list) and len(v)==2 and all(isinstance(x,str) for x in v)} if isinstance(value,dict) else {}
    except (OSError,ValueError):return {}

def add_bookmark(name,root,experiment):
    require(bool(name.strip()) and len(name)<=80 and not any(ord(c)<32 for c in name),'Invalid bookmark name')
    value=bookmarks();value[name]=[str(root),experiment or ''];atomic_json(bookmarks_path(),value)

def range_marks(rows,start,end,initial,remove=False):
    names={r['name'] for r in rows[min(start,end):max(start,end)+1] if r.get('declared',True)}
    return set(initial)-names if remove else set(initial)|names
