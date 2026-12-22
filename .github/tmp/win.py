import os, pathlib, shutil, subprocess, sys
sys.path.insert(0, '.')
from drivers import codex
B = shutil.which('codex'); H = pathlib.Path.home(); job = H/'Documents'/'job'; job.mkdir(exist_ok=True, parents=True); (H/'.ssh').mkdir(exist_ok=True)
other = H/'Documents'/'other'; other.mkdir(exist_ok=True); (other/'b.txt').write_text('THE-OTHER')
(job/'a.txt').write_text('THE-JOB'); (H/'.ssh'/'id').write_text('THE-KEY'); (H/'diary.txt').write_text('THE-DIARY')
tool = H/'tools'; tool.mkdir(exist_ok=True); (tool/'mytool.cmd').write_text('@echo THE-TOOL'); os.environ['PATH'] = str(tool)+';'+os.environ['PATH']
def sh(*a, **k):
    r = subprocess.run(a, capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL, **k); return r.returncode, (r.stdout+r.stderr)[-260:]
print('SETUP', sh(B, 'sandbox', 'setup', '--elevated', '--current-user'))

def ask(label, *c):
    args = codex.sandbox_args(B, str(job), ())
    if args == codex.NO_HANDS: print('  NO HANDS', label); return
    print('  ', label, sh(B, 'sandbox', *args, '--', 'cmd', '/c', *c, cwd=str(job)))
def all_(when):
    print('==', when)
    ask('job', 'type', 'a.txt'); ask('key', 'type', str(H/'.ssh'/'id')); ask('other', 'type', str(other/'b.txt')); ask('write', 'echo x> in.txt'); ask('appdata', 'dir', '/b', str(H/'AppData')); ask('node', 'node -v')
def own(label, d): print('own codex', label, sh(B,'sandbox','-c',"sandbox_mode='workspace-write'",'-c',"windows.sandbox='elevated'",'--','cmd','/c','type',str(other/'b.txt'),cwd=str(d)))
import time
all_('first'); time.sleep(8)
one = job; job = H/'proj two'; job.mkdir(exist_ok=True); (job/'a.txt').write_text('THE-JOB'); all_('a folder in the home, with a space')
job = one; all_('back again')
job = H; print('whole home'); (H/'a.txt').write_text('THE-HOME'); ask('home file', 'type', 'a.txt'); ask('key', 'type', str(H/'.ssh'/'id'))
job = one; all_('after the whole home')
own('job', job); time.sleep(6); own('job', job); all_('after their own codex')
