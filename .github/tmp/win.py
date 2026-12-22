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
def tryall(label, j=None):
    args = codex.sandbox_args(B, str(job), ()); print('==', label, len(' '.join(args)), 'chars', args)
    for f in (job/'in.txt', H/'out.txt'): f.unlink(missing_ok=True)
    for c in (['cmd','/c','type','a.txt'], ['cmd','/c','type',str(H/'.ssh'/'id')], ['cmd','/c','type',str(H/'diary.txt')], ['cmd','/c','type',str(other/'b.txt')], ['cmd','/c','echo x> in.txt'], ['cmd','/c',f'echo x> {H}\\out.txt'],
              ['cmd','/c','mytool'], ['node','-v'], ['python','-V'], ['git','--version'], ['curl.exe','-sS','-m','5','https://example.com']):
        try: print('  ', c[:4], sh(B, 'sandbox', *args, '--', *c, cwd=str(job)))
        except Exception as e: print('  ', c, 'EXC', str(e)[:200])
    print('   in', (job/'in.txt').exists(), 'out', (H/'out.txt').exists())
import time
def own(label, d):
    print('own codex', label, sh(B,'sandbox','-c',"sandbox_mode='workspace-write'",'-c',"windows.sandbox='elevated'",'--','cmd','/c','type',str(other/'b.txt'),cwd=str(d)))
for i in range(2): tryall('fresh')
own('job', job); own('job', job); own('in other', other); time.sleep(5)
tryall('after own codex in other, not listed')
cfg = H/'.codex'/'config.toml'; old = cfg.read_text() if cfg.exists() else ''
cfg.write_text(old + "\n[projects.'%s']\ntrust_level = \"trusted\"\n" % other)
tryall('after own codex in other, listed')
own('still works', other)
job = H/'proj two'; job.mkdir(exist_ok=True); (job/'a.txt').write_text('THE-JOB')
tryall('folder right in the home, with a space')
