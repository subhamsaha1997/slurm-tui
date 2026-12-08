#!/usr/bin/env python3
"""Reproducible metadata benchmark; disposable files only, no Slurm calls."""
import argparse, os, sys, tempfile, time, statistics
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'lib/project'))
import model, registry

def fixture(root,n):
    os.environ['SLURM_TUI_STATE_DIR']=str(root/'state')
    projects=[]
    for i in range(20):
        p=root/f'project-{i}';p.mkdir();f=p/'experiments.toml'
        f.write_text('schema_version=1\n[project]\nname="Project '+str(i)+'"\n'+''.join(f'[experiments.exp{j}]\ncommand="echo test"\n' for j in range(10)))
        projects.append(registry.register(model.Project.load(f)))
    jobs=root/'state/jobs';jobs.mkdir()
    for i in range(n):
        d=jobs/f'run-{i:08d}';d.mkdir();(d/'spec').mkdir()
        for k,v in {'project_root':str(projects[i%20].root),'project_experiment':f'exp{(i//20)%10}','job_id':str(i+1),'submitted':f'{i:08d}','status.tsv':'COMPLETED\t-\t-\t00:00:01\t0:0','status_source':'sacct','spec/requeue':'no','spec/dependency':''}.items():(d/k).write_text(v+'\n')
    return projects

def measure(f,reps=5):
    a=[]
    for _ in range(reps):
        t=time.perf_counter();f();a.append((time.perf_counter()-t)*1000)
    return round(statistics.median(a),3)

def main():
    p=argparse.ArgumentParser();p.add_argument('--sizes',nargs='+',type=int,default=[100,1000,10000]);p.add_argument('--baseline-only',action='store_true');args=p.parse_args()
    print('runs legacy_project_ms legacy_registry_ms cold_index_ms warm_project_ms warm_registry_ms unchanged_refresh_ms',flush=True)
    for n in args.sizes:
        with tempfile.TemporaryDirectory(prefix='stui-bench-') as t:
            projects=fixture(Path(t),n);catalog=registry.entries()
            legacy=measure(lambda:model.status_rows(projects[0]));legacy_registry=measure(lambda:registry.summaries(registry.entries()))
            if args.baseline_only:print(n,legacy,legacy_registry,flush=True);continue
            from index import RunIndex
            start=time.perf_counter();idx=RunIndex.build();cold=(time.perf_counter()-start)*1000
            idx.rows(projects[0]);idx.summaries(catalog)
            print(n,legacy,legacy_registry,round(cold,3),measure(lambda:idx.rows(projects[0]),100),measure(lambda:idx.summaries(catalog),30),measure(lambda:RunIndex.build(idx),3),flush=True)
if __name__=='__main__':main()
