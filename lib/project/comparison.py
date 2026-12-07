"""Read-only comparison of immutable submission snapshots and observed outcomes."""
import csv
import io
import json
from model import FIELDS, read, require
from preview import seconds
from recovery import select_run


def snapshot(run):
    p=run['path']; spec={k:read(p/'spec'/k) if (p/'spec'/k).is_file() else None for k in FIELDS}
    return {'record':run['record'],'job_id':run['id'],'experiment':run['name'],'state':run['state'],
            'elapsed':run['elapsed'],'exit':run['exit'],'source':run['source'],'observed':run['observed'],
            'submitted':run['submitted'],'git_commit':read(p/'project_git_commit') or None,
            'git_dirty':read(p/'project_git_dirty') or None,'spec_hash':run['hash'] or None,'spec':spec}


def compare(project, left, right):
    a,b=map(snapshot,(select_run(project,left),select_run(project,right)))
    require(a['record']!=b['record'],'Select two distinct runs')
    rows=[{'field':k,'a':a[k],'b':b[k],'changed':a[k]!=b[k]} for k in a if k!='spec']
    rows += [{'field':'spec.'+k,'a':a['spec'][k],'b':b['spec'][k],'changed':a['spec'][k]!=b['spec'][k]} for k in FIELDS]
    x,y=seconds(a['elapsed']),seconds(b['elapsed']);metrics=None
    # A failed/unfinished or unconfirmed job is not a comparable runtime outcome.
    if a['state']==b['state']=='COMPLETED' and a['exit']==b['exit']=='0:0' and a['source'] in ('sacct','scontrol') and b['source'] in ('sacct','scontrol') and x and y:
        metrics={'speedup_a_over_b':x/y,'runtime_change_percent':100*(y-x)/x}
    return {'schema_version':1,'a':a,'b':b,'rows':rows,'runtime':metrics,
            'caveat':'Observed wall-clock difference, not causal evidence; work, inputs, hardware and code may differ.'}


def plain(v):return 'unknown' if v is None else str(v).replace('\r','\\r').replace('\n','\\n').replace('\t','\\t')
def md(v):
    # Do not render arbitrary run commands as Markdown or HTML.
    import html
    return html.escape(plain(v)).replace('|','&#124;').replace('`','&#96;').replace('*','&#42;').replace('_','&#95;').replace('[','&#91;').replace(']','&#93;')

def safe_csv(v):
    s=plain(v)
    return "'"+s if s.lstrip().startswith(('=','+','-','@')) else s

def render(data, fmt='table', changed_only=False):
    rows=[r for r in data['rows'] if r['changed'] or not changed_only]
    if fmt=='json':return json.dumps({**data,'rows':rows},indent=2,ensure_ascii=True)
    if fmt=='csv':
        out=io.StringIO(newline='');w=csv.writer(out);w.writerow(['field','run_a','run_b','changed'])
        for r in rows:w.writerow([r['field'],safe_csv(r['a']),safe_csv(r['b']),str(r['changed']).lower()])
        return out.getvalue().rstrip('\r\n')
    if fmt=='markdown':lines=['| Field | Run A | Run B | Changed |','|---|---|---|---|']+[f'| {md(r["field"])} | {md(r["a"])} | {md(r["b"])} | {"yes" if r["changed"] else "no"} |' for r in rows]
    else:lines=['FIELD | RUN A | RUN B','-'*40]+[f'{"*" if r["changed"] else " "} {r["field"]}: {plain(r["a"])} | {plain(r["b"])}' for r in rows]
    if data['runtime']:
        m=data['runtime'];lines+=['',f'Observed speedup A/B: {m["speedup_a_over_b"]:.3f}x; runtime change (B vs A): {m["runtime_change_percent"]:+.1f}%']
    else:lines+=['','Runtime ratio unavailable: requires two confirmed successful runs with positive elapsed times.']
    return '\n'.join(lines+['',data['caveat']])
