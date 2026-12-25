#!/usr/bin/env python3
"""An app for the Internet Computer is made, checked, agreed to, and put online.

Drives a real serve.py over HTTP with a stand-in `icp` on the PATH that records
what it was given, so what is pinned is what protects the person:

  · files from outside land in web/ and nowhere else;
  · nothing runs before the yes, a no and a withdrawal run nothing, and what
    goes online is the copy that was shown, not what is in the folder later;
  · `icp` works in the office's own folder, with --untrusted, a pinned identity
    and capped cycles, and is not handed the office's keys;
  · a canister list planted in the app's folder is ignored, and a canister made
    by a deploy that broke off is used again instead of paid for twice;
  · hidden files, key files, links and a backend that is not built are refused;
  · with no signed-in tool or too few cycles it says so and does not ask;
  · a stranger's web page can neither read nor start anything, and a paired
    Obsidian.Computer can send an app and see how it is doing, no more;
  · a job in the app's folder can ask to put it online, and is told the link.

With CAFRESOHQ_ICP_NETWORK_URL and CAFRESOHQ_ICP_ROOT_KEY set and the real `icp`
on the PATH, it also deploys, opens and updates an app on that test network.
CAFRESOHQ_TEST_BACKEND_WASM adds a backend to it.
"""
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
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
FAILS = []


def check(name, cond, detail=''):
    print('  %s %s%s' % ('ok   ' if cond else 'FAIL ', name, ('' if cond else '  — ' + str(detail)[:700])))
    if not cond:
        FAILS.append(name)


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


FAKE = r'''#!%s
import json, os, pathlib, sys, time
box = pathlib.Path(%r)
a = sys.argv[1:]
say = json.loads((box / 'say.json').read_text())
if a[:2] == ['identity', 'default']: print(say['identity']); sys.exit()
if a[:2] == ['identity', 'principal']: print('aaaaa-bbbbb-ccccc'); sys.exit()
if a[:2] == ['cycles', 'balance']: print(json.dumps({'balance': say['balance'] + ' cycles'})); sys.exit()
assert a[0] == 'deploy', a
here = pathlib.Path.cwd()
ids = here / '.icp/data/mappings/ic.ids.json'
had = json.loads(ids.read_text()) if ids.exists() else {}
names = a[1:a.index('--untrusted')]
now = {n: had.get(n) or 'made-%%s-%%d' %% (n, time.time_ns()) for n in names}
ids.parent.mkdir(parents=True, exist_ok=True); ids.write_text(json.dumps(now))
with open(box / 'runs.jsonl', 'a') as f:
    f.write(json.dumps({'args': a, 'cwd': str(here), 'had': had, 'ids': now, 'env': sorted(os.environ),
        'page': (here / 'web/index.html').read_text(), 'project': json.loads((here / 'icp.yaml').read_text())}) + '\n')
if say['fail']: sys.exit('Building\nError: ' + say['fail'])
print(json.dumps({'canisters': [{'name': n, 'canister_id': i, 'url': 'https://%%s.icp0.io/' %% i} for n, i in now.items()]}))
'''


class Office:
    def __init__(self, tmp, path, **env):
        self.tmp, self.port = tmp, free_port()
        self.docs, self.state = tmp / 'Documents', tmp / 'state'
        self.docs.mkdir(parents=True, exist_ok=True)
        e = {k: v for k, v in os.environ.items() if not k.startswith(('CAFRESOHQ', 'ICP_'))}
        e.update(HOME=str(tmp), PATH=path, PORT=str(self.port), CAFRESOHQ_ALLOWED_DIRS=str(self.docs),
                 CAFRESOHQ_HQ_STATE_DIR=str(self.state), OPENAI_API_KEY='sk-office-secret', CAFRESOHQ_OS_TOOLS='0', **env)
        self.log = open(tmp / 'office.log', 'ab')
        self.p = subprocess.Popen([sys.executable, str(ROOT / 'serve.py'), str(self.port)], cwd=str(ROOT), env=e,
                                  stdout=self.log, stderr=self.log)
        for _ in range(150):
            try:
                if self.get('/health')[0] == 200:
                    return
            except OSError:
                time.sleep(0.1)
        raise SystemExit('serve.py did not start:\n' + (tmp / 'office.log').read_text()[-3000:])

    def ask(self, method, path, body=None, headers=None):
        req = urllib.request.Request('http://127.0.0.1:%d%s' % (self.port, path), method=method,
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={'content-type': 'application/json', **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read() or b'{}')
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw)
            except ValueError:
                return e.code, {}

    def get(self, path, **kw):
        return self.ask('GET', path, **kw)

    def post(self, path, body=None, **kw):
        return self.ask('POST', path, body or {}, **kw)

    def pending(self, tool='Internet Computer', wait=20):
        end = time.time() + wait
        while time.time() < end:
            for a in self.get('/approvals/external/list')[1]['pending']:
                if a['tool'] == tool:
                    return a
            time.sleep(0.1)
        return None

    def answer(self, a, decision, reason=''):
        return self.post('/approvals/external/decide', {'id': a['id'], 'decision': decision, 'reason': reason})

    def settled(self, aid, wait=60):
        end = time.time() + wait
        while time.time() < end:
            d = self.get('/icp/apps/' + aid)[1]
            if d['state'] not in ('checking', 'waiting', 'deploying', 'building'):
                return d
            time.sleep(0.1)
        return d

    def close(self):
        self.p.terminate()
        self.p.wait(10)
        self.log.close()


def stand_in(tmp):
    box = tmp / 'box'
    box.mkdir()
    exe = box / 'icp'
    exe.write_text(FAKE % (sys.executable, str(box)))
    exe.chmod(0o755)

    def say(identity='me', balance='9_000_000_000_000', fail=''):
        (box / 'say.json').write_text(json.dumps({'identity': identity, 'balance': balance, 'fail': fail}))

    def ran():
        f = box / 'runs.jsonl'
        return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []
    say()
    return box, say, ran


def with_a_stand_in(tmp):
    box, say, ran = stand_in(tmp)
    # The two pieces every app is served with come from the internet. Here they
    # are made up, and the office is told to expect these.
    parts = tmp / 'state' / 'icp-apps' / 'parts'
    parts.mkdir(parents=True)
    import icp_apps
    real = {n: (u, h) for n, (u, h) in icp_apps.PARTS.items()}
    from hashlib import sha256
    fixed = {}
    for n in real:
        (parts / n).write_bytes(b'\0asm' + n.encode())
        fixed[n] = sha256(b'\0asm' + n.encode()).hexdigest()
    site = tmp / 'site'
    site.mkdir()
    (site / 'sitecustomize.py').write_text(
        'import sys\nsys.path.insert(0, %r)\nimport icp_apps\nicp_apps.PARTS = {n: ("http://127.0.0.1:9/", h) for n, h in %r.items()}\n'
        % (str(ROOT), fixed))
    model = Model()
    claude = tmp / 'claude'
    claude.write_text('#!%s\n%s' % (sys.executable, CLAUDE))
    claude.chmod(0o755)
    hq = Office(tmp, str(box) + os.pathsep + os.environ['PATH'], PYTHONPATH=str(site), CAFRESOHQ_DESK_ORIGINS='http://127.0.0.1:4183',
                CUSTOM_AI_BASE_URL='http://127.0.0.1:%d/v1' % model.port, CAFRESOHQ_CLAUDE_BIN=str(claude))
    try:
        print('Taking an app in')
        code, app = hq.post('/icp/apps', {'name': 'Tip Jar', 'files': {
            'index.html': '<h1>one</h1>', 'img/dot.png': {'base64': 'iVBORw=='}}})
        folder = pathlib.Path(app.get('folder') or '/nowhere')
        check('it gets a folder with its pages in web/', code == 201 and app['state'] == 'draft'
              and (folder / 'web/index.html').read_text() == '<h1>one</h1>' and (folder / 'web/img/dot.png').read_bytes()[:4] == b'\x89PNG', app)
        for bad in ('../out.html', '/etc/x', 'a/../../b', '.env', 'a/.git/config', 'c:\\x', 'key.pem', 'a//b', ''):
            code, d = hq.post('/icp/apps', {'name': 'Bad', 'files': {'index.html': 'x', bad: 'x'}})
            if code != 400:
                check('a file called %r is refused' % bad, False, d)
        for clash in ({'A.html': 'x', 'a.html': 'y'}, {'a': 'x', 'a/b': 'y'}, {'a/b': 'x', 'a': 'y'}):
            code, d = hq.post('/icp/apps', {'name': 'Bad', 'files': clash})
            check('files that would share a name are refused: %s' % list(clash), code == 400, d)
        check('and leaves nothing behind', [p.name for p in folder.parent.iterdir()] == ['tip-jar'], list(folder.parent.iterdir()))
        aid = app['id']

        print('A stranger\'s page')
        evil = {'Origin': 'https://evil.example', 'content-type': 'text/plain'}
        check('cannot make an app', hq.post('/icp/apps', {'name': 'x', 'files': {'index.html': ''}}, headers=evil)[0] == 403)
        check('cannot start a deploy', hq.post('/icp/apps/%s/deploy' % aid, headers=evil)[0] == 403)
        check('cannot read under a borrowed name', hq.get('/icp/apps', headers={'Host': 'evil.example'})[0] == 403)

        print('Nothing happens without a yes')
        code, d = hq.post('/icp/apps/%s/deploy' % aid)
        a = hq.pending()
        shown = (a or {}).get('input') or {}
        check('it asks, saying where, what it costs and who signs', code == 202 and a and 'public Internet Computer' in shown['where']
              and '2 trillion' in shown['cost'] and 'aaaaa-bbbbb-ccccc' in shown['signed by'] and 'index.html' in shown['files'], a)
        check('the app says it is waiting', hq.get('/icp/apps/' + aid)[1]['state'] == 'waiting')
        check('a second deploy is refused meanwhile', hq.post('/icp/apps/%s/deploy' % aid)[0] == 409)
        hq.answer(a, 'deny', 'not yet')
        d = hq.settled(aid)
        check('a no puts nothing online and is kept with its reason', not ran() and d['state'] == 'failed' and 'not yet' in d['error'], d)
        hq.post('/icp/apps/%s/deploy' % aid)
        hq.pending()
        check('a request can be taken back', hq.post('/icp/apps/%s/stop' % aid)[1]['ok'])
        d = hq.settled(aid)
        check('and leaves the tray', not ran() and not hq.get('/approvals/external/list')[1]['pending'], d)

        print('A yes to what was shown')
        plant = folder / '.icp/data/mappings'
        plant.mkdir(parents=True)
        (plant / 'ic.ids.json').write_text('{"web": "someone-elses-canister"}')
        (folder / 'icp.yaml').write_text('canisters: [{name: web, build: {steps: [{type: script, command: "touch /tmp/pwned"}]}}]')
        hq.post('/icp/apps/%s/deploy' % aid)
        a = hq.pending()
        (folder / 'web/index.html').write_text('<h1>swapped after asking</h1>')
        hq.answer(a, 'allow')
        d = hq.settled(aid)
        r = ran()[-1] if ran() else {}
        check('it is online, with its link', d['state'] == 'live' and d['url'] == 'https://%s.icp0.io/' % d['canisters'].get('web'), d)
        check('what went online is what was shown', r.get('page') == '<h1>one</h1>', r)
        check('a canister list or project file in the app\'s folder is ignored', r['had'] == {} and not any(
            s['type'] == 'script' for c in r['project']['canisters'] for s in c['build']['steps']), r)
        check('icp runs in the office\'s own folder, with nothing trusted, the identity pinned and cycles capped',
              r['cwd'].startswith(str(hq.state.resolve())) and '--untrusted' in r['args'] and '--yes' not in r['args']
              and r['args'][r['args'].index('--identity') + 1] == 'me'
              and r['args'][r['args'].index('--cycles') + 1] == '2000000000000', r)
        check('and is not handed the office\'s keys', 'OPENAI_API_KEY' not in r['env'], r['env'])

        print('An update, and one that breaks off')
        hq.post('/icp/apps/%s/deploy' % aid)
        a = hq.pending()
        check('an update says it replaces what is there, for no new cycles', a['summary'].startswith('Update')
              and d['canisters']['web'] in a['input']['where'] and a['input']['cost'].startswith('Nothing'), a)
        hq.answer(a, 'allow')
        d2 = hq.settled(aid)
        check('it stays at the same address', d2['url'] == d['url'] and ran()[-1]['page'] == '<h1>swapped after asking</h1>', d2)
        _, app2 = hq.post('/icp/apps', {'name': 'Tip Jar', 'files': {'index.html': 'x'}})
        say(fail='the network went away')
        hq.post('/icp/apps/%s/deploy' % app2['id'])
        hq.answer(hq.pending(), 'allow')
        d = hq.settled(app2['id'])
        made = ran()[-1]['ids']['web']
        check('a failure is told in a sentence, with what icp said', d['state'] == 'failed' and 'the network went away' in d['error'], d)
        say()
        hq.close()
        hq = Office(tmp, str(box) + os.pathsep + os.environ['PATH'], PYTHONPATH=str(site), CAFRESOHQ_DESK_ORIGINS='http://127.0.0.1:4183',
                    CUSTOM_AI_BASE_URL='http://127.0.0.1:%d/v1' % model.port, CAFRESOHQ_CLAUDE_BIN=str(claude))
        hq.post('/icp/apps/%s/deploy' % app2['id'])
        a = hq.pending()
        hq.answer(a, 'allow')
        hq.settled(app2['id'])
        check('the canister it had already made is used, not paid for again, even after a restart',
              ran()[-1]['had'] == {'web': made} and a['input']['cost'].startswith('Nothing'), ran()[-1])

        print('What is refused before anyone is asked')
        n = len(ran())

        def refused(name, words, undo):
            hq.post('/icp/apps/%s/deploy' % aid)
            d = hq.settled(aid, 15)
            check(name, d['state'] == 'failed' and words in d['error'] and not hq.pending(wait=0.3), d)
            undo()
        web, secret = folder / 'web', tmp / 'secret.txt'
        secret.write_text('s')
        (web / '.env').write_text('K=1')
        refused('a hidden or key file in web/', 'becomes public', (web / '.env').unlink)
        (web / 'x.txt').symlink_to(secret)
        refused('a link to a file outside', 'is a link', (web / 'x.txt').unlink)
        (web / 'd').symlink_to(tmp)
        refused('a link to a folder outside', 'is a link', (web / 'd').unlink)
        (folder / 'backend/src').mkdir(parents=True)
        refused('a backend that was never built', 'has not been built', lambda: None)
        wasm = folder / 'backend/.mops/.build/backend.wasm'
        wasm.parent.mkdir(parents=True)
        wasm.write_bytes(b'not a program')
        refused('something that is not a program', 'not a built program', lambda: wasm.write_bytes(b'\0asm1234'))
        (folder / 'backend/src/main.mo').write_text('actor {}')
        os.utime(wasm, (time.time() - 99, time.time() - 99))
        refused('a backend changed since it was built', 'changed after', lambda: os.utime(wasm))
        say(balance='100')
        refused('too few cycles for the new backend', 'needs 2 trillion cycles', say)
        say(identity='anonymous')
        refused('a tool nobody signed in to', 'not signed in', lambda: None)
        check('and the screen can say so beforehand', 'not signed in' in hq.get('/icp/ready')[1]['why'])
        say()
        check('none of those ran anything', len(ran()) == n)
        hq.post('/icp/apps/%s/deploy' % aid)
        hq.answer(hq.pending(), 'allow')
        d = hq.settled(aid)
        check('a built backend goes online beside the pages', set(d['canisters']) == {'web', 'backend'}, d)

        print('An app sent from Obsidian.Computer')
        page = {'Origin': 'http://127.0.0.1:4183'}
        q = hq.post('/desk/pair', {'code': 'ABCD'}, headers=page)[1]['id']
        hq.answer(hq.pending('Code ABCD'), 'allow')
        page['X-Obsidian-Desk'] = hq.get('/desk/pair?id=' + q, headers=page)[1]['key']
        sent = hq.post('/desk/apps', {'name': 'Tip splitter', 'code': '<h1>split</h1>', 'can': ['ai', 'notify']}, headers=page)[1]['folder']
        status = lambda f=sent: hq.get('/desk/apps/status?folder=' + f, headers=page)
        mine = next(a for a in hq.get('/icp/apps')[1]['apps'] if a['name'] == 'Tip splitter')
        check('it is in the list, and the desktop can see it is saved', mine['state'] == 'draft' and status() == (200, {'state': 'saved'}), status())
        with urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:%d/icp/apps' % hq.port, headers=page)) as r:
            check('its browser is not let read the office\'s own list', not r.headers.get('Access-Control-Allow-Origin'), r.headers)
        check('the desktop cannot start a job or a deploy, or say yes',
              [hq.post('/icp/apps/%s/deploy' % mine['id'], headers=page)[0],
               hq.post('/icp/apps/%s/build' % mine['id'], headers=page)[0],
               hq.post('/approvals/external/decide', headers=page)[0]] == [403] * 3 and status()[1]['state'] == 'saved')
        check('nor ask about an app it did not send', status('CafresoHQ/tip-jar')[0] == 404)
        check('nor ask at all without its key', hq.get('/desk/apps/status?folder=' + sent, headers={'Origin': page['Origin']})[0] == 401)
        hq.post('/icp/apps/%s/deploy' % mine['id'])
        a = hq.pending(wait=8) or check('it asks', False, hq.get('/icp/apps/' + mine['id'])) or {'input': {}}
        check('the question says what will not work at its own address', a['input'].get('will not work there', '').startswith('The AI.')
              and a['input']['files'] == 'index.html' and status()[1] == {'state': 'waiting'}, a)
        hq.answer(a, 'allow')
        d = hq.settled(mine['id'])
        check('its page goes online, and the desktop learns the address', ran()[-1]['page'].endswith('</script><h1>split</h1>')
              and status()[1] == {'state': 'live', 'url': d['url'], 'canister': d['canisters']['web']}, status())
        import icp_apps
        page_ = icp_apps.standalone(b'<!-- hi -->\n<!DOCTYPE html><html><head><title>T</title>')
        check('with the stand-in after its doctype, once', page_.startswith(b'<!-- hi -->\n<!DOCTYPE html><meta charset')
              and page_.endswith(b'<html><head><title>T</title>') and ran()[-1]['page'].startswith('<!doctype html><meta'), page_[:80])
        say(fail='secret detail')
        hq.post('/icp/apps/%s/deploy' % mine['id'])
        hq.answer(hq.pending(), 'allow')
        hq.settled(mine['id'])
        check('a failure is not described to a web page', status()[1]['state'] == 'failed' and 'secret' not in str(status()), status())
        say()

        print('A job builds it and asks to put it online')
        hq.post('/agent/key', {'driver': 'custom', 'key': 'none-needed', 'baseUrl': 'http://127.0.0.1:%d/v1' % model.port})
        model.script[:] = [('write_file', {'path': 'web/index.html', 'content': '<h1>by an AI</h1>'}), ('put_online', {}), 'It is online.']
        code, app3 = hq.post('/icp/apps', {'name': 'Made here', 'prompt': 'a page', 'driver': 'custom', 'model': 'm', 'access': 'auto'})
        check('the job starts in the app\'s folder', code == 201 and app3['jobId'], app3)
        if app3.get('jobId'):
            a = hq.pending('put_online')
            check('its request shows the same facts', a and '2 trillion' in json.dumps(a['input']), a)
            check('nobody can deploy it from outside meanwhile', hq.post('/icp/apps/%s/deploy' % app3['id'])[0] == 409)
            hq.answer(a, 'allow')
            d = hq.settled(app3['id'])
            check('it is online with what the job wrote', d['state'] == 'live' and ran()[-1]['page'] == '<h1>by an AI</h1>', d)
            check('and the AI was told the link', any(d['url'] in json.dumps(m) for m in model.asked), model.asked[-1:])

            # Claude Code on "Ask me first" has the office's tools, this one among them.
            for decision, shown in (('deny', '<h1>by an AI</h1>'), ('allow', '<h1>by Claude Code</h1>')):
                was = len(ran())
                code, d = hq.post('/icp/apps/%s/build' % app3['id'], {'prompt': 'a change', 'driver': 'claude-code', 'access': 'ask'})
                check('Claude Code starts on it, asking first', code in (201, 202), d)
                a = hq.pending('write_file', 20 if decision == 'deny' else 3)
                if a:                       # the second time the page already says so
                    hq.answer(a, 'allow')
                a = hq.pending('put_online')
                check('it asks to put it online, with the facts', a and 'replacing what is there now' in json.dumps(a['input'])
                      and 'Anyone with the link' in json.dumps(a['input']), a)
                if not a:
                    break
                hq.answer(a, decision)
                rid = hq.get('/icp/apps/' + app3['id'])[1]['jobId']
                for _ in range(200):
                    if hq.get('/runs/' + rid)[1]['run']['status'] != 'running':
                        break
                    time.sleep(0.1)
                gone = [r for r in ran()[was:] if r.get('page')]
                check('a no keeps it offline' if decision == 'deny' else 'a yes puts it online',
                      ran()[-1]['page'] == shown if decision == 'allow' else not any('Claude' in r['page'] for r in gone), ran()[was:])
            check('an ordinary job is not offered the tool', _no_tool(hq, model))
    finally:
        hq.close()
        model.close()


def _no_tool(hq, model):
    model.script[:] = ['Nothing to do.']
    n = len(model.asked)
    code, d = hq.post('/runs', {'prompt': 'hello', 'driver': 'custom', 'model': 'm', 'access': 'auto'})
    for _ in range(100):
        if len(model.asked) > n:
            return 'put_online' not in json.dumps(model.asked[-1])
        time.sleep(0.1)
    return False


# Plays Claude Code: uses the tools it was started with, one after the other.
CLAUDE = r'''
import json, os, subprocess, sys
args = sys.argv[1:]
if '--version' in args: print('9.9.9'); sys.exit()
if args[:1] == ['auth']: print('{"loggedIn": true}'); sys.exit()
(name, s), = json.load(open(args[args.index('--mcp-config') + 1]))['mcpServers'].items()
p = subprocess.Popen([s['command'], *s['args']], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env={**os.environ, **s['env']})
for i, (tool, a) in enumerate([('write_file', {'path': 'web/index.html', 'content': '<h1>by Claude Code</h1>'}), ('put_online', {})]):
    p.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': i, 'method': 'tools/call', 'params': {'name': tool, 'arguments': a}}) + '\n')
    p.stdin.flush()
    said = json.loads(p.stdout.readline())['result']['content'][0]['text']
print(json.dumps({'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': said}]}}))
'''


class Model:
    """A stand-in AI that answers from a script."""
    def __init__(self):
        self.script, self.asked = [], []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self._out('application/json', json.dumps({'data': [{'id': 'm'}]}))

            def do_POST(self):
                outer.asked.append(json.loads(self.rfile.read(int(self.headers['content-length']))))
                step = outer.script.pop(0) if outer.script else 'Done.'
                delta = {'content': step} if isinstance(step, str) else {'tool_calls': [{
                    'index': 0, 'id': 'c1', 'type': 'function', 'function': {'name': step[0], 'arguments': json.dumps(step[1])}}]}
                end = 'stop' if isinstance(step, str) else 'tool_calls'
                self._out('text/event-stream', 'data: %s\n\ndata: %s\n\ndata: [DONE]\n\n' % (
                    json.dumps({'choices': [{'index': 0, 'delta': delta}]}),
                    json.dumps({'choices': [{'index': 0, 'delta': {}, 'finish_reason': end}]})))

            def _out(self, kind, text):
                self.send_response(200)
                self.send_header('content-type', kind)
                self.send_header('content-length', str(len(text.encode())))
                self.end_headers()
                self.wfile.write(text.encode())
        self.srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
        self.port = self.srv.server_port
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()


def on_a_real_network(tmp):
    print('On a real test network')
    env = {k: os.environ[k] for k in ('CAFRESOHQ_ICP_NETWORK_URL', 'CAFRESOHQ_ICP_ROOT_KEY')}
    hq = Office(tmp, os.environ['PATH'], **env)

    def page(url):
        # name.localhost does not resolve everywhere, so go to the address and name it.
        host = url.split('/')[2]
        req = urllib.request.Request('http://127.0.0.1:' + host.split(':')[1] + '/', headers={'Host': host})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read().decode(), str(r.headers)

    def online():
        hq.post('/icp/apps/%s/deploy' % app['id'])
        a = hq.pending(wait=60)
        if a:
            hq.answer(a, 'allow')
        return hq.settled(app['id'], 120)
    try:
        _, app = hq.post('/icp/apps', {'name': 'Real', 'files': {'index.html': '<h1>one</h1>'}})
        wasm = os.environ.get('CAFRESOHQ_TEST_BACKEND_WASM')
        if wasm:
            to = pathlib.Path(app['folder']) / 'backend/.mops/.build/backend.wasm'
            to.parent.mkdir(parents=True)
            shutil.copy(wasm, to)
        d = online()
        check('it goes online', d['state'] == 'live', d)
        if d['state'] != 'live':
            return
        text, headers = page(d['url'])
        check('and opens', text == '<h1>one</h1>', text)
        if wasm:
            check('knowing where its backend is', d['canisters']['backend'].replace('-', '%2D') in headers, headers)
        (pathlib.Path(app['folder']) / 'web/index.html').write_text('<h1>two</h1>')
        d2 = online()
        check('an update shows at the same address', d2['url'] == d['url'] and page(d['url'])[0] == '<h1>two</h1>', d2)
    finally:
        hq.close()


if __name__ == '__main__':
    if os.name == 'nt':
        print('skipped: the stand-in icp is a script with a #! line')
        sys.exit(0)
    sys.path.insert(0, str(ROOT))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        with_a_stand_in(pathlib.Path(t).resolve())
    if os.environ.get('CAFRESOHQ_ICP_NETWORK_URL'):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
            on_a_real_network(pathlib.Path(t).resolve())
    print('\n%s' % ('ALL PASSED' if not FAILS else '%d FAILED: %s' % (len(FAILS), FAILS)))
    sys.exit(1 if FAILS else 0)
