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
def siblings(keep):
    out, keep = [], [pathlib.Path(k) for k in keep]
    def walk(d):
        for x in d.iterdir():
            if any(x == k or k in x.parents for k in keep): continue
            if any(x in k.parents for k in keep): walk(x)
            else: out.append(x)
    walk(H); return out
def tryall(label, fs):
    rules = ', '.join("'%s' = '%s'" % kv for kv in fs.items()) + ", ':workspace_roots' = {'.' = 'write'}"
    args = ['-c', 'permissions.o = {filesystem = {%s}}' % rules, '-c', "default_permissions = 'o'", '-c', "windows.sandbox = 'elevated'"]
    print('==', label, len(rules), 'chars')
    for f in (job/'in.txt', H/'out.txt'): f.unlink(missing_ok=True)
    for c in (['cmd','/c','type','a.txt'], ['cmd','/c','type',str(H/'.ssh'/'id')], ['cmd','/c','type',str(H/'diary.txt')], ['cmd','/c','type',str(other/'b.txt')], ['cmd','/c','echo x> in.txt'], ['cmd','/c',f'echo x> {H}\\out.txt'],
              ['cmd','/c','mytool'], ['node','-v'], ['python','-V'], ['git','--version'], ['curl.exe','-sS','-m','5','https://example.com']):
        try: print('  ', c[:4], sh(B, 'sandbox', *args, '--', *c, cwd=str(job)))
        except Exception as e: print('  ', c, 'EXC', str(e)[:200])
    print('   in', (job/'in.txt').exists(), 'out', (H/'out.txt').exists())
base = {':root': 'read', ':tmpdir': 'write'}
tryall('A deny home', {**base, str(H): 'deny'})
tryall('B deny home, reopen tool', {**base, str(H): 'deny', str(tool): 'read'})
S = siblings([job, tool])
print(len(S), 'siblings', [str(s) for s in S][:60])
tryall('C deny siblings', {**base, **{str(s): 'deny' for s in S}})
print(sh('icacls', str(H/'.ssh'/'id')), sh('icacls', str(H)))
