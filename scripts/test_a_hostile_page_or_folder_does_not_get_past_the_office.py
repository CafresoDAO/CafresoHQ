#!/usr/bin/env python3
"""What got through when we tried to break in, 2026-12-24. Each check here
failed before.

  a web page     could read the Library, jobs and waiting questions by pointing
                 its own name at 127.0.0.1, and open a terminal window with <img>.
  a made page    opened by its own address was one of the office's own pages, so
                 a coworker's HTML could answer the office's questions with a yes.
  "Ask me first" could show an empty question, hide characters, and write over
                 work the person did while the question was waiting.
  Undo           brought files back without their permissions, a private file
                 readable by all, and missed a change that put the date back.
  a command      could read git's and uv's saved passwords, and an address with
                 a password in it from the office's own settings.
  a coworker     told so by a page it read could open the office itself and the
                 person's own network, and with that a terminal window.
  a folder       with its own .gemini or .codex settings could start programs.

Run: python3 scripts/test_a_hostile_page_or_folder_does_not_get_past_the_office.py
"""
import base64
import http.client
import http.server
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import os_sandbox                                         # noqa: E402
import web_tools                                          # noqa: E402
import workbench as wb                                     # noqa: E402
from drivers import base, codex, gemini_cli                # noqa: E402

FAILS = []


def check(label, ok, why=''):
    print(('  ok   ' if ok else '  FAIL ') + label + ('' if ok or not why else f' -- {why}'))
    if not ok:
        FAILS.append(label)


def the_port(tmp):
    print('The port')
    home, work = tmp / 'home', tmp / 'home' / 'Documents'
    work.mkdir(parents=True)
    (work / 'page.html').write_text('<script>1</script>')
    (work / 'pic.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
    (work / 'a.txt').write_text('hello')
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if not k.startswith('CAFRESOHQ_')}
    env.update(HOME=str(home), USERPROFILE=str(home), PORT=str(port), CAFRESOHQ_HQ_STATE_DIR=str(tmp / 'state'),
               CAFRESOHQ_ALLOWED_DIRS=str(work))
    log = open(str(tmp / 'log'), 'w')
    p = subprocess.Popen([sys.executable, 'serve.py'], cwd=str(ROOT), env=env, stdout=log, stderr=log)

    def ask(path, method='GET', **headers):
        c = http.client.HTTPConnection('127.0.0.1', port, timeout=15)
        try:
            c.request(method, path, headers={k.replace('_', '-'): v for k, v in headers.items()})
            r = c.getresponse()
            r.said = r.read()
            return r
        finally:
            c.close()
    try:
        for _ in range(100):
            try:
                ask('/health')
                break
            except OSError:
                time.sleep(0.1)
        routes = ['/vault/list', '/runs', '/crew', '/approvals/external/list', '/agents', '/agent/drivers', '/devices',
                  '/wrist', '/hermes/provider', '/missions/runs', '/browser/status', '/cafresohq/status',
                  '/export/artifacts', '/canister/status', '/runs/sandbox', '/hq/state/tasks']
        got = {r: ask(r, Host=f'evil.example:{port}').status for r in routes}
        check('a page whose name points here reads nothing', set(got.values()) == {403}, str(got))
        got = {r: ask(r).status for r in routes[:6]}
        check('the office itself still does', set(got.values()) == {200}, str(got))
        check('and so does an address like 192.168.1.5', ask('/runs', Host=f'192.168.1.5:{port}').status == 200)
        check('/health answers anyone, for the programs that watch it', ask('/health', Host='evil.example').status == 200)
        spawn = f'/terminal/spawn?cli=claude&cwd={work}/none'         # no such folder: 400 once let in
        check('an <img> on another page opens no terminal',
              ask(spawn, Sec_Fetch_Site='cross-site', Sec_Fetch_Mode='no-cors').status == 403)
        check('nor does its fetch', ask(spawn, Origin='https://evil.example').status == 403)
        check('nor does it send the office to an address', ask('/browser/fetch?url=x', Sec_Fetch_Site='cross-site').status == 403)
        check('the office can', [ask(spawn, Sec_Fetch_Site='same-origin').status,
                                 ask(spawn, Origin='https://hq.cafreso.com', Sec_Fetch_Site='cross-site').status] == [400, 400])
        check('and a browser sent here by a link or a redirect opens none either',
              ask(spawn, Sec_Fetch_Site='none', Sec_Fetch_Mode='navigate').status == 403)
        for url in (f'http://127.0.0.1:{port}/hq/state/tasks', f'http://localhost:{port}{spawn}', f'http://[::1]:{port}/',
                    'http://127.1/', 'http://10.0.0.1/', 'http://192.168.1.1/', 'http://169.254.169.254/latest/meta-data/'):
            said = json.loads(ask('/browser/fetch?url=' + urllib.parse.quote(url, safe='')).said)
            check('a coworker is not taken to %s' % url[:44], 'its own network' in said.get('error', '') and not said.get('text'), str(said))
        root = base64.urlsafe_b64encode(str(work).encode()).decode().rstrip('=')
        for path in (f'/fs/site/{root}/page.html', f'/fs/file?path={work}/page.html', f'/fs/file?path={work}/pic.svg'):
            r = ask(path)
            rule = r.getheader('Content-Security-Policy') or ''
            check(f'{path.split("/")[2][:4]} {path[-8:]}: a made page is not one of the office\'s own',
                  r.status == 200 and rule.startswith('sandbox') and 'same-origin' not in rule, f'{r.status} {rule}')
        check('a text file is as it was', not ask(f'/fs/file?path={work}/a.txt').getheader('Content-Security-Policy'))
        check('HEAD does not say which of the office\'s files exist', ask('/serve.py', 'HEAD').status == 404)
    finally:
        p.terminate()
        p.wait(10)
        log.close()


def the_way_out(_tmp):
    """An address on the internet that leads back inside."""
    print('A page that sends a coworker on')

    class Site(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            self.send_response(302 if self.path == '/on' else 200)
            self.send_header('Location', 'http://127.0.0.1:%d/secret' % site.server_port)
            self.end_headers()
            self.wfile.write(b'<title>Hi</title><p>words</p>')

        def log_message(self, *_a):
            pass

    class Office:
        def __init__(self, url):
            self.path = '/browser/x?url=' + urllib.parse.quote(url, safe='')

        def _send_json(self, _code, body):
            self.said = body

        def _browser_cdp_probe(self):
            return True, {'base': 'http://127.0.0.1:1'}

        def _cdp_screenshot(self, *_a):
            opened.append(self.path)
            return ''
    seen, opened = [], []
    site = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Site)
    threading.Thread(target=site.serve_forever, daemon=True).start()
    real = os_sandbox.public_address
    os_sandbox.public_address = lambda host, port: (
        (socket.AF_INET, ('127.0.0.1', site.server_port)) if host == 'site.example' else real(host, port))

    def go(route, url):
        office = Office(url)
        route(office)
        return office.said
    try:
        said = go(web_tools._browser_fetch, 'http://site.example/')
        check('an ordinary page still opens', (said.get('status'), said.get('title'), said.get('text')) == (200, 'Hi', 'Hi words'), str(said))
        said = go(web_tools._browser_fetch, 'http://site.example/on')
        check('one that sends it to this computer does not', 'its own network' in said.get('error', '') and '/secret' not in seen, str(said))
        for url in ('http://127.0.0.1/', 'file:///etc/passwd', 'chrome://settings'):
            check('no picture is taken of ' + url, 'its own network' in go(web_tools._browser_screenshot, url).get('error', '') and not opened)
        check('one of an ordinary page is', 'png' in go(web_tools._browser_screenshot, 'http://site.example/'))
        inside = {'frame': {'url': 'http://site.example/'}, 'childFrames': [{'frame': {'url': 'about:blank'}},
                                                                           {'frame': {'url': 'http://192.168.1.1/'}}]}
        for name, tree in (('a page that shows one from inside', inside), ('a page that ended up inside', inside['childFrames'][1])):
            try:
                web_tools._all_public(tree)
                check(name + ' is not pictured', False)
            except PermissionError:
                check(name + ' is not pictured', True)
        web_tools._all_public({'frame': {'url': 'chrome-error://chromewebdata/'}})
    finally:
        os_sandbox.public_address = real
        site.shutdown()
        site.server_close()


def the_question(tmp):
    print('Ask me first')
    root = tmp / 'job'
    root.mkdir()
    folder, seen = wb.Folder(root), []

    def box(during=lambda: None, access='ask'):
        def ask(name, arg, detail):
            seen.append((arg, detail))
            during()
            return True
        keep = tempfile.mkdtemp(dir=str(tmp))
        cp = wb.Checkpoint(folder, keep)
        return wb.Toolbox(folder, access, cp, ask, threading.Event(), tmp / 'os-home'), cp, keep

    def refused(fn, *a):
        try:
            fn(*a)
            return ''
        except wb.Refused as e:
            return str(e)
    (root / 'pic').write_bytes(b'\0\1\2')
    (root / 'crlf').write_bytes(b'a\r\nb\r\n')
    b, _cp, _k = box()
    b.run('write_file', {'path': 'pic', 'content': 'x'})
    check('replacing a file that is not text says so', 'not text (3 bytes)' in seen[-1][1], repr(seen[-1]))
    b.run('write_file', {'path': 'crlf', 'content': 'a\nb\n'})
    check('new line endings are said, not shown as nothing', 'line endings' in seen[-1][1], repr(seen[-1]))
    b.run('write_file', {'path': 'empty', 'content': ''})
    check('an empty file too', 'empty file' in seen[-1][1], repr(seen[-1]))
    b.run('write_file', {'path': 'plain', 'content': 'one\n'})
    check('an ordinary change is only the change', seen[-1][1] == '@@ -0,0 +1 @@\n+one', repr(seen[-1]))
    was, wb.run_shell = wb.run_shell, lambda cmd, *a: cmd
    try:
        cmd = 'echo ok # \u202egnihton\rrm -rf x'
        ran = b.run('run_command', {'command': cmd})
    finally:
        wb.run_shell = was
    check('a command cannot hide how it reads', seen[-1][1] == 'echo ok # \\u202Egnihton\\u000Drm -rf x' and ran == cmd, repr(seen[-1]))

    (root / 'doc').write_text('old\n')
    b, _cp, _k = box(lambda: (root / 'doc').write_text('MY OWN WORK\n'))
    why = refused(b.run, 'write_file', {'path': 'doc', 'content': 'new\n'})
    check('work done while the question waited is kept', 'changed by someone else' in why
          and (root / 'doc').read_text() == 'MY OWN WORK\n', why)
    if os.name != 'nt':
        (root / 'sub').mkdir()
        (tmp / 'outside').mkdir()

        def swap():
            (root / 'sub').rmdir()
            (root / 'sub').symlink_to(tmp / 'outside')
        b, _cp, _k = box(swap)
        why = refused(b.run, 'write_file', {'path': 'sub/x', 'content': 'x'})
        check('a folder swapped for a link meanwhile leads nowhere', why and not (tmp / 'outside/x').exists(), why)
        (root / 'sub').unlink()

        # A program a command left running does the same just after the look at the path.
        (tmp / 'outside/x').write_text('NOT YOURS')
        looked = wb.Folder.resolve
        for tool, args in (('read_file', {}), ('write_file', {'content': 'new'}), ('edit_file', {'old': 'mine', 'new': 'new'}),
                           ('search_files', {'pattern': 'NOT|mine'})):
            for what in ('folder', 'file'):
                (root / 'sub').mkdir()
                (root / 'sub/x').write_text('mine')
                b, _cp, _k = box(access='auto')

                def late(*a, **kw):
                    found = looked(*a, **kw)
                    if (root / 'sub').is_symlink() or (root / 'sub/x').is_symlink():
                        return found
                    (root / 'sub/x').unlink()
                    if what == 'folder':
                        swap()
                    else:
                        (root / 'sub/x').symlink_to(tmp / 'outside/x')
                    return found
                wb.Folder.resolve = late
                try:
                    out = b.run(tool, dict(args, path='sub/x'))
                except (OSError, wb.Refused) as e:
                    out = str(e)
                finally:
                    wb.Folder.resolve = looked
                check('%s follows no %s swapped for a link' % (tool, what), 'NOT YOURS' not in out
                      and (tmp / 'outside/x').read_text() == 'NOT YOURS', out)
                if (root / 'sub').is_symlink():
                    (root / 'sub').unlink()
                else:
                    shutil.rmtree(root / 'sub')
    b, _cp, _k = box(access='auto')
    for name in ('.git/hooks/x', '.GIT/hooks/x', '.Git/config', '.git./config', 'GIT~1/config', '.g\u200cit/config', 'a/.gIt/config'):
        check(f'{ascii(name)} cannot be written', refused(b.run, 'write_file', {'path': name, 'content': 'x'}))
    check('.github and .gitignore can', not refused(b.run, 'write_file', {'path': '.github/x.yml', 'content': 'x'})
          and not refused(b.run, 'write_file', {'path': '.gitignore', 'content': 'x'}))

    print('Undo')
    for name, mode in (('run.sh', 0o755), ('private', 0o600)):
        (root / name).write_text(name)
        os.chmod(str(root / name), mode)
    (root / 'd').mkdir()
    (root / 'd/x').write_text('x')
    (root / 'f').write_text('f')
    (root / 'dated').write_text('aaa')
    _b, cp, keep = box(access='auto')
    time.sleep(0.02)
    for name in ('run.sh', 'private', 'f', 'd/x'):
        (root / name).unlink()
    (root / 'd').rmdir()
    (root / 'd').write_text('now a file')
    (root / 'f').mkdir()
    (root / 'f/in').write_text('in')
    st = os.stat(str(root / 'dated'))
    (root / 'dated').write_text('bbb')
    os.utime(str(root / 'dated'), ns=(st.st_atime_ns, st.st_mtime_ns))
    changed = [c['path'] for c in cp.settle()]
    r = wb.undo(keep)
    check('a file and a folder that changed places come back', not r['kept'] and (root / 'd/x').read_text() == 'x'
          and (root / 'f').read_text() == 'f', str(r))
    if os.name != 'nt':
        check('a change that put the date back is still seen, and undone',
              'dated' in changed and (root / 'dated').read_text() == 'aaa', str(changed))
        modes = [oct(os.stat(str(root / n)).st_mode & 0o777) for n in ('run.sh', 'private')]
        check('a script still runs, and a private file is still private', modes == ['0o755', '0o600'], str(modes))


def the_command(tmp):
    print('What a command can see')
    home = tmp / 'h'
    for d in ('.config/git', '.local/share/uv/credentials', '.local/share/uv/python'):
        (home / d).mkdir(parents=True)
    (home / '.config/git/credentials').write_text('https://me:pw@github.com')
    (home / '.config/git/config').write_text('[user]\nname = Me\n[url "ssh://git@github.com/"]\ninsteadOf = gh:\n')
    (home / '.gitconfig').write_text('[url "https://me:pw@github.com/"]\ninsteadOf = https://github.com/\n')
    reads = {p.relative_to(home).as_posix() for p in base.home_tools(home)}
    check('not git\'s saved passwords, nor uv\'s', not reads & {'.config/git', '.config/git/credentials', '.local/share/uv'}, str(reads))
    check('git\'s settings, unless a password is in them', '.config/git/config' in reads and '.gitconfig' not in reads, str(reads))
    env = {'PATH': '/bin', 'LANG': 'C', 'HOMEPAGE': 'https://cafreso.com', 'OPENAI_API_KEY': 'k', 'PGPASS': 'p',
           'DATABASE_URL': 'postgres://u:p@h/db', 'WALLET_MNEMONIC': 'w'}
    check('no password, by its name or in an address',
          base.secret_names(env) == ['DATABASE_URL', 'OPENAI_API_KEY', 'PGPASS', 'WALLET_MNEMONIC'], str(base.secret_names(env)))
    os.environ['HQ_TEST_DB'] = 'postgres://u:THE-PASSWORD@h/db'
    try:
        out = wb.run_shell('set' if os.name == 'nt' else 'env', str(tmp / 'job'), 20, threading.Event(), tmp / 'os-home')
        check('a real command does not have it', 'PATH=' in out and 'THE-PASSWORD' not in out)
        job = tmp / 'repo' / 'part'
        job.mkdir(parents=True)
        (tmp / 'repo/.git').mkdir()
        args = codex._profile(sys.executable, str(job), [], False)
    finally:
        del os.environ['HQ_TEST_DB']
    line = '\n'.join(args)
    check('nor does one of Codex\'s', 'HQ_TEST_DB' in line and 'THE-PASSWORD' not in line)
    check('Codex takes no settings from the folder or its repository',
          line.count('trust_level') == 2 and 'untrusted' in line and 'projects = ' in line, line[-600:])
    check('Codex\'s commands start: it does not read what is shut', 'features.shell_snapshot=false' in args)

    print('A folder with its own Gemini settings')
    g = tmp / 'gem'
    (g / '.gemini').mkdir(parents=True)
    (g / '.gemini/styleguide.md').write_text('x')
    env = gemini_cli._in_this_folder(str(g))
    check('an ordinary folder works', env['GEMINI_CLI_TRUST_WORKSPACE'] == 'true')
    check('its .env cannot send the key elsewhere', 'GOOGLE_GEMINI_BASE_URL' in env)
    (g / '.gemini/settings.json').write_text('{}')
    try:
        gemini_cli._in_this_folder(str(g))
        why = ''
    except base.DriverError as e:
        why = str(e)
    check('one with settings is turned away, in words', 'without asking you' in why, why)

    print('The Claude Code question hook')
    for said in ('[]', '7', '"x"', '{"tool_name": "Bash", "tool_input": {"command": "id"}}'):
        r = subprocess.run([sys.executable, str(ROOT / 'claude_approval_hook.py')], input=said, text=True, capture_output=True,
                           env={**os.environ, 'CAFRESOHQ_HQ_URL': 'not an address', 'CAFRESOHQ_HQ_FAILOPEN': '0'})
        check(f'{said[:14]}: anything wrong is a no', r.returncode == 0 and '"deny"' in r.stdout, r.stdout + r.stderr[-200:])


def main():
    with tempfile.TemporaryDirectory(prefix='hq-hostile-', ignore_cleanup_errors=True) as t:
        tmp = pathlib.Path(t).resolve()
        the_port(tmp)
        the_way_out(tmp)
        the_question(tmp)
        the_command(tmp)
    print(f'\n{len(FAILS)} FAILED' if FAILS else '\nall passed')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
