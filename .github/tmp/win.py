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

def acl(when):
    for d in (H, H/'Documents', other, other/'b.txt', H/'AppData', H/'.ssh'):
        r = subprocess.run(['icacls', str(d)], capture_output=True, text=True).stdout
        print('  acl', when, d.name, [l.strip()[-110:] for l in r.splitlines() if l.strip() and 'Success' not in l])
def quick(label, rules):
    fs = ', '.join("'%s' = '%s'" % kv for kv in rules.items()) + ", ':workspace_roots' = {'.' = 'write'}"
    a = ['-c', 'permissions.q = {filesystem = {%s}}' % fs, '-c', "default_permissions = 'q'", '-c', "windows.sandbox = 'elevated'"]
    for t in ('b.txt',): print('**', label, sh(B, 'sandbox', *a, '--', 'cmd', '/c', 'type', str(other/t), cwd=str(job)))
acl('start')
own('job', job); time.sleep(5); own('job', job); own('in other', other); time.sleep(3); acl('own')
base = {':root': 'read', ':tmpdir': 'write'}
quick('home', {**base, str(H): 'deny'}); acl('home denied')
quick('Documents', {**base, str(H/'Documents'): 'deny'}); acl('Documents denied')
quick('other alone', {**base, str(other): 'deny'}); acl('other denied')
quick('glob', {**base, str(other)+'\\**': 'deny'}); acl('glob')
quick('file', {**base, str(other/'b.txt'): 'deny'})
args = codex.sandbox_args(B, str(job), ())
print('dirs we can list', sh(B, 'sandbox', *args, '--', 'cmd', '/c', f'dir /b {H}\\AppData & dir /b {H}\\Documents & whoami /groups', cwd=str(job)))
import glob
for f in glob.glob(str(H/'.codex'/'**'/'*.log'), recursive=True): print('LOG', f, open(f, errors='replace').read()[-3500:])
