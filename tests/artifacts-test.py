from pathlib import Path
import tempfile,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'lib/project'))
from artifacts import artifact_path,artifact_preview
with tempfile.TemporaryDirectory() as temp:
 p=Path(temp); (p/'spec').mkdir(); (p/'spec/command').write_text('echo exact'); (p/'output_dir').write_text(str(p)); (p/'slurm-123.out').write_text('unique log'); (p/'job.sh').write_text('script'); r={'path':p,'id':'123'}
 assert artifact_path(r,'stdout')==p/'slurm-123.out'
 assert artifact_preview((r,'stdout'))[-1]=='unique log'
 assert 'command = echo exact' in artifact_preview((r,'Configuration'))
 assert artifact_preview((r,'Batch script'))[-1]=='script'
 assert artifact_path(dict(r,id='../x'),'stdout') is None
 print('PASS: artifacts resolve selected run only, bounded preview, configuration, invalid job ID')
