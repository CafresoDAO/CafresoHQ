"""Home commands on Windows run as a limited account, and stay in their folder.

Runs for real, so it needs Windows and an administrator, and makes and removes
the account. GitHub's Windows machines are both. Anywhere else it checks only
that nothing pretends to be a sandbox.

    python scripts/test_windows_commands_run_as_a_limited_account.py
"""
import http.server
import os
import pathlib
import shutil
import subprocess
import sys
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import os_sandbox_win as sw     # noqa: E402
import workbench                # noqa: E402

fails = []


def check(name, ok, why=''):
    print('    %s  %s' % ('ok  ' if ok else 'FAIL', name) + ('' if ok else '\n          ' + str(why)[-900:]), flush=True)
    if not ok:
        fails.append(name)


def done():
    print('\n' + ('all checks passed' if not fails else '%d FAILED: %s' % (len(fails), ', '.join(fails))))
    sys.exit(1 if fails else 0)


if sys.platform != 'win32':
    check('off Windows it never says it is ready', not sw.supported() and not sw.ready())
    try:
        sw.set_up()
        check('off Windows it cannot be set up', False)
    except sw.SandboxError:
        check('off Windows it cannot be set up', True)
    print('    (the rest needs Windows)')
    done()

base = pathlib.Path.home() / 'cafreso sandbox test'
if sys.argv[1:2] == ['--ordinary']:
    try:
        said = workbench.run_shell('whoami', str(base / 'Documents' / 'site'), 40, threading.Event(), base / 'office' / 'home')
    except Exception as e:                              # noqa: BLE001
        said = repr(e)
    pathlib.Path(sys.argv[2]).write_text('admin=%d %s' % (sw._is_admin(), said))
    sys.exit()
shutil.rmtree(base, ignore_errors=True)
proj, other, own = base / 'Documents' / 'site', base / 'other', base / 'office' / 'home'
proj.mkdir(parents=True)
other.mkdir()
(base / 'secret.txt').write_text('hunter2')
(other / 'o.txt').write_text('hunter2')
subprocess.run(['cmd', '/c', 'mklink', '/J', str(proj / 'link'), str(other)], capture_output=True)
(proj / 'a.js').write_text('const r=require("child_process").execFileSync("node",["-e","console.log(6*7)"],{stdio:"pipe"});'
                           'console.log("node",require("fs").realpathSync("."),String(r))')
(proj / 'server.py').write_text(
    'import http.server,threading,urllib.request as u\n'
    's=http.server.HTTPServer(("127.0.0.1",0),http.server.SimpleHTTPRequestHandler)\n'
    'threading.Thread(target=s.serve_forever,daemon=True).start()\n'
    'print("own", u.urlopen("http://127.0.0.1:%d/"%s.server_port,timeout=5).status)')


PEEK = """
import ctypes, sys
u = ctypes.WinDLL('user32')
for f in (u.OpenWindowStationW, u.OpenDesktopW, u.OpenInputDesktop):
    f.restype = ctypes.c_void_p
u.SetProcessWindowStation.argtypes = [ctypes.c_void_p]
if u.OpenWindowStationW(sys.argv[1], False, 0x37F):
    print('OPEN: the whole station')
for part in (0x1, 0x2, 0x100, 0x200, 0x20000):
    s = u.OpenWindowStationW(sys.argv[1], False, part)
    if s and u.SetProcessWindowStation(s):
        for right in (0x1, 0x2, 0x4, 0x8, 0x10, 0x20, 0x40, 0x80, 0x100, 0x20000):
            if u.OpenDesktopW(sys.argv[2], 0, False, right) or u.OpenInputDesktop(0, False, right):
                print('OPEN: %x through %x' % (right, part))
print('looked')
"""


def run(cmd, secs=40, stop=None):
    """→ (it worked, what it said)"""
    t = time.time()
    try:
        r = (True, workbench.run_shell(cmd, str(proj), secs, stop or threading.Event(), own))
    except workbench.Refused as e:
        r = (False, str(e))
    print('      · %s (%.1fs)' % (cmd[:90], time.time() - t), flush=True)
    return r


def as_ordinary_person():
    """One command from an office with no administrator rights, like most."""
    c, out, small, pi = sw.ctypes, base / 'said.txt', sw._H(), sw._ProcessInfo()
    admins, me = sw._SidAttr(sw._sid('S-1-5-32-544'), 0), sw._sid(sw._my_sid())
    sw._need(sw._restrict(sw._own_token(), 0x1, 1, c.byref(admins), 0, None, 0, None, c.byref(small)), 'no token')
    has, dacl, usual = sw._B(), sw._P(), sw._B()
    sw._sd_dacl(sw._descriptor('D:(A;;GA;;;%s)(A;;GA;;;SY)' % sw._my_sid()), c.byref(has), c.byref(dacl), c.byref(usual))
    for what, value in ((4, me), (6, dacl)):        # what it makes is its own, not the administrators'
        sw._need(sw._token_set(small, what, c.byref(value), c.sizeof(value)), 'no token')
    desktop, _hold = sw._hidden_desktop()
    line = subprocess.list2cmdline([sys.executable, os.path.abspath(__file__), '--ordinary', str(out)])
    si = sw._StartupInfo(cb=c.sizeof(sw._StartupInfo), desktop=desktop)
    sw._need(sw._start_as(small, None, c.create_unicode_buffer(line), None, None, False, 0x08000000, None,
                          str(ROOT), c.byref(si), c.byref(pi)), 'no process')
    sw._wait(pi.process, 60000)
    code = sw._D()
    sw._code(pi.process, c.byref(code))
    return out.read_text() if out.exists() else 'nothing was written (0x%x)' % code.value


def works(name, cmd, want, secs=40):
    ok, said = run(cmd, secs)
    check(name, ok and want in said, said)


def refused(name, cmd, never='hunter2', secs=30):
    ok, said = run(cmd, secs)
    check(name, not ok and never not in said and 'could not start' not in said, said)


check('before setup there is no sandbox, and the question says so',
      not workbench.cage() and 'your own access' in workbench.command_reach(), workbench.command_reach())
t = time.time()
sw.set_up()
print('      · setup (%.1fs)' % (time.time() - t))
try:
    check('after setup the question says so', workbench.cage() == 'windows' and 'sandbox' in workbench.command_reach())
    name = sw._config()['account']
    works('a command runs, as the limited account', 'whoami', name.lower())
    works('and with none of its privileges', 'whoami /priv', 'SeChangeNotifyPrivilege')

    print('  work')
    works('it writes in the folder', 'echo hello> new.txt && type new.txt && echo gone> nul', 'hello')
    try:
        text = (proj / 'new.txt').read_text().strip()
        (proj / 'new.txt').unlink()
    except OSError as e:
        text = e
    check('and the person can read and delete it', text == 'hello', text)
    works('git makes a repository and a commit',
          'git init -q . && git add a.js && git -c user.name=a -c user.email=a@b.c commit -qm first && git log --oneline', 'first')
    r = subprocess.run(['git', '-C', str(proj), 'status', '--short'], capture_output=True, text=True)
    check("the person's own git works there afterwards", r.returncode == 0, r.stderr)
    works('git copies a repository', 'git clone -q https://github.com/octocat/Hello-World hw && dir /b hw', 'README')
    r = subprocess.run(['git', '-C', str(proj / 'hw'), 'status', '--short'], capture_output=True, text=True)
    check("the person's own git works in that too", r.returncode == 0, r.stderr)
    works('node runs, and programs from it', 'node a.js', '42')
    works('npm installs a package', 'npm init -y && npm install is-odd && node -e "console.log(require(\'is-odd\')(3))"', 'true', 90)
    works('npx runs one', 'npx --yes esbuild --version', '0.', 90)
    works('python makes an environment and installs into it',
          'python -m venv v && v\\Scripts\\python -m pip install -q six && v\\Scripts\\python -c "import six;print(6*7)"', '42', 120)
    works('it prints any alphabet', 'echo Ünï 日本 é', 'Ünï 日本 é')
    works('PowerShell runs', 'powershell -NoProfile -Command "6*7"', '42')
    works('a program can talk to its own server', 'python server.py', 'own 200')
    works('git reaches the internet', 'git ls-remote https://github.com/octocat/Hello-World HEAD', 'HEAD')
    works('Python does', 'python -c "import urllib.request as u;print(u.urlopen(\'https://example.com\',timeout=20).status)"', '200')
    works('curl does, without https', 'curl -sS -m 20 -o nul -w %{http_code} http://example.com', '200')
    ok, said = run('curl -sS -m 20 https://example.com')
    check('with https it says what to use instead', not ok and 'npm, Python and git can' in said, said)
    said = as_ordinary_person()
    check('an office without administrator rights can use it', said.startswith('admin=0') and name.lower() in said, said)

    print('  what it may not do')
    refused("read the person's files", 'type "%s"' % (base / 'secret.txt'))
    refused('list their home folder', 'dir "%s"' % pathlib.Path.home(), 'Documents')
    refused('follow a link out of the folder', 'type link\\o.txt')
    refused('make its own way out', 'mklink /J mine "%s" && type mine\\o.txt' % other)
    refused('write beside the folder', 'echo x> ..\\dropped.txt')
    refused('write to the top of the drive', 'echo x> C:\\zz-cafreso.txt')
    refused('write where every account usually can', 'echo x> C:\\ProgramData\\zz-cafreso.txt')
    (other / 'old job').mkdir()
    old = other / 'old job'
    workbench.run_shell('echo mine> a.txt', str(old), 40, threading.Event(), own)
    refused("write in another job's folder", 'echo x> "%s"' % (old / 'dropped.txt'))
    refused('write to a public folder', 'echo x> C:\\Users\\Public\\zz-cafreso.txt')
    refused('start with Windows', 'reg add HKLM\\Software\\Microsoft\\Windows\\CurrentVersion\\Run /v zz /d calc /f')
    refused('leave a scheduled task', 'schtasks /create /f /tn zz-cafreso /tr calc /sc once /st 23:59')
    refused('end the office', 'taskkill /F /PID %d' % os.getpid())
    subprocess.run('clip', input='hunter2', text=True, shell=True)
    held = subprocess.run(['powershell', '-NoProfile', '-Command', 'Get-Clipboard'], capture_output=True, text=True).stdout
    ok, said = run('powershell -NoProfile -Command "Get-Clipboard"')
    check('read what the person copied', 'hunter2' in held and 'hunter2' not in said, held + said)
    # Copying the screen, reading keys and pressing them all need the person's
    # desktop open first. The office's own names, because a build machine may
    # not be on WinSta0.
    station = sw.ctypes.create_unicode_buffer(256)
    sw._object_info(sw._station_now(), 2, station, 512, None)
    desktop = sw.ctypes.create_unicode_buffer(256)
    user32 = sw.ctypes.WinDLL('user32')
    user32.GetThreadDesktop.restype = sw._H
    sw._object_info(user32.GetThreadDesktop(sw.ctypes.WinDLL('kernel32').GetCurrentThreadId()), 2, desktop, 512, None)
    (proj / 'peek.py').write_text(PEEK)
    ok, said = run('python peek.py "%s" "%s"' % (station.value, desktop.value))
    check('open the desktop the person is looking at', ok and 'looked' in said and 'OPEN' not in said, said)
    ok, said = run('powershell -NoProfile -Command "(Invoke-CimMethod -ClassName Win32_Process -MethodName Create '
                   '-Arguments @{CommandLine=\'cmd /c ping -n 40 127.0.0.1\'}).ReturnValue"', 60)
    left = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq ping.exe'], capture_output=True, text=True).stdout
    check('have Windows start a program for it that outlives the job', 'ping' not in left.lower(), said + left)
    subprocess.run(['taskkill', '/F', '/IM', 'ping.exe'], capture_output=True)

    print('  the network')
    srv = http.server.ThreadingHTTPServer(('0.0.0.0', 8787), http.server.SimpleHTTPRequestHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    import socket
    mine = socket.gethostbyname(socket.gethostname())
    for where in ('127.0.0.1', '[::1]', mine):
        refused('reach the office at %s' % where, 'curl -sS -m 5 http://%s:8787/' % where, 'Directory listing')
    refused("reach a cloud machine's own details", 'curl -sS -m 5 http://169.254.169.254/metadata/instance', 'compute')
    me = subprocess.run(['curl', '-sS', '-m', '5', 'http://127.0.0.1:8787/'], capture_output=True, text=True)
    check('the person still reaches the office', 'Directory listing' in me.stdout, me.stderr)

    print('  ending it')
    t = time.time()
    ok, said = run('python -c "import time;time.sleep(60)"', 5)
    check('a command that takes too long is ended', not ok and 'stopped after' in said and time.time() - t < 25, said)
    run('start /b ping -n 60 127.0.0.1 > nul & echo started')
    time.sleep(1)
    left = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq ping.exe'], capture_output=True, text=True).stdout
    check('nothing it started is left running', 'ping' not in left.lower(), left)

    out = subprocess.run(['icacls', str(other / 'o.txt')], capture_output=True, text=True).stdout
    check('nothing outside the folder was opened to it', name not in out, out)
finally:
    sw.remove()
check('it can be taken away again', not sw.ready() and not sw._sid_of_account(sw.account_for(sw._my_sid())))


def writable_first(fn, path, _why):         # git marks its files read-only
    os.chmod(path, 0o600)
    fn(path)


try:
    shutil.rmtree(base, onerror=writable_first)
    left = ''
except OSError as e:
    left = e
check('the person can delete everything it made', not left, left)
done()
