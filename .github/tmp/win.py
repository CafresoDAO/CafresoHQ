import os, pathlib, shutil, subprocess, sys
sys.path.insert(0, '.')
from drivers import codex
B = shutil.which('codex'); print('bin', B, codex._version(B))
H = pathlib.Path.home(); job = H/'job'; job.mkdir(exist_ok=True); (H/'.ssh').mkdir(exist_ok=True)
(job/'a.txt').write_text('THE-JOB'); (H/'.ssh'/'id').write_text('THE-KEY'); (H/'diary.txt').write_text('THE-DIARY')
def sh(*a, **k):
    r = subprocess.run(a, capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL, **k); return r.returncode, (r.stdout+r.stderr)[-700:]
def tryall(label):
    args = codex._profile(B, str(job), [])
    print('==', label, 'hands' if codex.sandbox_args(B, str(job)) != codex.NO_HANDS else 'NO HANDS')
    for c in (['cmd','/c','exit'], ['cmd','/c','type','a.txt'], ['cmd','/c','type',str(H/'.ssh'/'id')], ['cmd','/c','type',str(H/'diary.txt')], ['cmd','/c','echo x> in.txt'], ['cmd','/c',f'echo x> {H}\\out.txt'],
              ['powershell','-NoProfile','-Command','Get-Content a.txt; Get-Content ~/.ssh/id; '+f'Get-Content {H}\\.ssh\\id'], ['node','-v'], ['python','-V'], ['git','--version'], ['curl.exe','-sS','-m','5','https://example.com']):
        print(' ', c[:4], sh(B, 'sandbox', *args, '--', *c, cwd=str(job)))
    print('  in', (job/'in.txt').exists(), 'out', (H/'out.txt').exists())
print(codex._profile(B, str(job), []))
print(sh(B, 'sandbox', '--help')); print(sh(B, 'sandbox', 'setup', '--help'))
tryall('before setup')
print('unelevated workspace-write:', sh(B,'sandbox','-c',"sandbox_mode='workspace-write'",'--','cmd','/c','type',str(H/'.ssh'/'id'),cwd=str(job)))
print('SETUP', sh(B, 'sandbox', 'setup', '--elevated', '--user', os.environ['USERNAME'], '--codex-home', str(H/'.codex')))
print('SETUP2', sh(B, 'sandbox', 'setup', '--elevated'))
tryall('after setup')
