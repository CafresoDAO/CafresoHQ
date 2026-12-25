#!/usr/bin/env python3
"""Any AI does real work in a folder, inside the rules, and it can be undone.

workbench.py gives every brain the same tools in the office's own loop. This
drives a real serve.py against a stand-in model on a socket, so what is pinned
is what a person gets:

  · a model with tool support reads, edits and finishes; the change list comes
    from comparing the folder, with a diff, and Undo puts it back;
  · a model that refuses tools is asked in plain text and does the same job;
  · "ask" waits: a no is told to the brain, a yes happens, and a command said
    yes to once is not asked about again;
  · nothing leaves the folder: ../ paths, links out of it, key files, .git;
  · a command never sees the office's keys and never outlives its job;
  · where the machine can build a sandbox, a command cannot open what is outside
    the folder; where it cannot, the person is told so before they say yes;
  · a change too long to show says so before the yes, and a job that sets up a
    git hook or a git command is pointed out when it ends;
  · Stop works while the model is still silent;
  · a second job cannot change the same folder at the same time;
  · another AI can pick the job up, and is told what was done;
  · a command-line agent (a stand-in `claude`) goes through the same page;
  · a key saved for one AI changes no other, and is never sent back.
"""
import http.server
import json
import os
import pathlib
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import workbench   # noqa: E402

FAILS = []


def check(name, cond, detail=''):
    print('  %s %s%s' % ('ok   ' if cond else 'FAIL ', name, ('' if cond else '  — ' + str(detail)[:600])))
    if not cond:
        FAILS.append(name)


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


# ── the stand-in model: answers from a script, one entry per ask ─────────────
SCRIPT, ASKED = [], []
HANG = threading.Event()


class Model(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, code, doc):
        b = json.dumps(doc).encode()
        self.send_response(code)
        self.send_header('content-type', 'application/json')
        self.send_header('content-length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self._json(200, {'data': [{'id': 'big-model'}, {'id': 'text-embedding-9'}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['content-length'])))
        ASKED.append(body)
        step = SCRIPT.pop(0) if SCRIPT else 'Nothing left to do.'
        if step == 'HANG':
            HANG.wait(30)
            return
        if step == 'NO_TOOLS':
            return self._json(400, {'error': {'message': 'registry/x does not support tools'}})
        if step == 'BUSY':
            return self._json(503, {'error': {'message': 'overloaded'}})
        self.send_response(200)
        self.send_header('content-type', 'text/event-stream')
        self.end_headers()

        def frame(delta, **k):
            self.wfile.write(b'data: ' + json.dumps({'choices': [dict({'index': 0, 'delta': delta}, **k)]}).encode() + b'\n\n')
        if isinstance(step, str):
            for i in range(0, len(step), 7):
                frame({'content': step[i:i + 7]})
        else:
            for n, (name, args) in enumerate(step):
                raw = json.dumps(args)
                frame({'tool_calls': [{'index': n, 'id': 'c%d' % n, 'function': {'name': name, 'arguments': raw[:5]},
                                       'extra_content': {'sig': 'keep-me'}}]})
                frame({'tool_calls': [{'index': n, 'function': {'arguments': raw[5:]}}]})
        frame({}, finish_reason='stop')
        self.wfile.write(b'data: {"choices":[],"usage":{"prompt_tokens":10,"completion_tokens":5}}\n\ndata: [DONE]\n\n')


FAKE_CLAUDE = '''#!%s
import json, os, sys
if '--version' in sys.argv: print('9.9.9 (Claude Code)'); sys.exit(0)
if 'auth' in sys.argv: print(json.dumps({'loggedIn': True})); sys.exit(0)
prompt = sys.stdin.read()
open('from-claude.txt', 'w').write(' '.join(sys.argv[1:]) + '\\n' + prompt)
def say(o): print(json.dumps(o), flush=True)
say({'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'Writing it.'},
     {'type': 'tool_use', 'id': 't1', 'name': 'Write', 'input': {'file_path': os.getcwd() + '/from-claude.txt'}}]}})
say({'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't1', 'content': 'ok'}]}})
say({'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'Written.'}]}})
say({'type': 'result', 'subtype': 'success', 'usage': {'input_tokens': 3, 'output_tokens': 4}})
''' % sys.executable


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix='bench-')).resolve()
    work, home, state = tmp / 'Work', tmp / 'home', tmp / 'state'
    proj = work / 'site'
    for d in (proj, home, state):
        d.mkdir(parents=True)
    outside = tmp / 'outside.txt'
    outside.write_text('private')
    (proj / 'index.html').write_text('<h1>Helo</h1>\n')
    (proj / '.env').write_text('PASSWORD=hunter2\n')
    (proj / '.git').mkdir()
    os.symlink(str(tmp), str(proj / 'way-out'))
    claude = tmp / 'claude'
    claude.write_text(FAKE_CLAUDE)
    claude.chmod(claude.stat().st_mode | stat.S_IXUSR)

    mport, port = free_port(), free_port()
    model = http.server.ThreadingHTTPServer(('127.0.0.1', mport), Model)
    threading.Thread(target=model.serve_forever, daemon=True).start()
    env = {k: v for k, v in os.environ.items() if not re.search('KEY|PROXY|proxy', k)}
    env.update(PORT=str(port), HOME=str(home), HERMES_HOME=str(home / '.hermes'), CAFRESOHQ_HQ_STATE_DIR=str(state),
               CAFRESOHQ_ALLOWED_DIRS=str(work), CAFRESOHQ_OLLAMA_URL='http://127.0.0.1:%d/v1' % mport,
               CAFRESOHQ_CLAUDE_BIN=str(claude), FAKE_API_KEY='do-not-pass-on')
    log = open(str(tmp / 'log'), 'w')
    srv = subprocess.Popen([sys.executable, str(ROOT / 'serve.py')], cwd=str(ROOT), env=env, stdout=log, stderr=log)
    base = 'http://127.0.0.1:%d' % port

    def http_(path, body=None, headers=None):
        req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                     headers=dict({'content-type': 'application/json'}, **(headers or {})))
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b'{}')

    def job(script, **req):
        SCRIPT[:] = script
        ASKED[:] = []
        code, r = http_('/runs', dict({'driver': 'ollama', 'cwd': str(proj), 'access': 'auto', 'prompt': 'Do it'}, **req))
        return r.get('id') or (code, r)

    def wait(rid, until=lambda r: r['run']['status'] != 'running', secs=20):
        end = time.time() + secs
        while time.time() < end:
            r = http_('/runs/' + rid)[1]
            if until(r):
                return r
            time.sleep(0.05)
        return r

    def results(r):
        return [e['text'] for e in r['events'] if e['type'] == 'tool_result']

    def answer(rid, decision, reason=''):
        r = wait(rid, lambda r: r['run'].get('waiting') or r['run']['status'] != 'running')
        ap = [e for e in r['events'] if e['type'] == 'approval'][-1]
        return ap, http_('/approvals/external/decide', {'id': ap['id'], 'decision': decision, 'reason': reason})[0]

    finished = False
    try:
        for _ in range(100):
            try:
                http_('/health')
                break
            except OSError:
                time.sleep(0.1)

        print('a phone listening to a job')
        rid = job([[('write_file', {'path': 'live.txt', 'content': 'x'})], 'Wrote it, as you asked.'], access='ask')
        heard = []

        def listen(after=-1, into=heard):
            with urllib.request.urlopen('%s/runs/%s/stream?after=%d' % (base, rid, after), timeout=30) as r:
                into.extend(json.loads(ln[6:]) for ln in r if ln.startswith(b'data: '))
        ear = threading.Thread(target=listen, daemon=True)
        ear.start()
        wait(rid, lambda r: r['run'].get('waiting'))
        ear.join(1.5)
        check('it stays on the line while the job waits for a yes', ear.is_alive() and heard is not None)
        answer(rid, 'allow')
        ear.join(20)
        kinds = [e['type'] for e in heard if e['type'] != 'typing']
        check('and hears every step, once, to the end', not ear.is_alive() and kinds == [e['type'] for e in wait(rid)['events']]
              and kinds[-1] == 'finished', kinds)
        late = []
        listen(heard[0]['n'], late)
        check('a line picked up later goes on from where it was', [e['n'] for e in late] == [e['n'] for e in wait(rid)['events']][1:], late)
        (proj / 'live.txt').unlink()

        print('a model with tools')
        rid = job([[('update_plan', {'steps': [{'text': 'Fix the typo', 'done': False}]})],
                   [('read_file', {'path': 'index.html'})],
                   [('edit_file', {'path': 'index.html', 'old': 'Helo', 'new': 'Hello'}),
                    ('write_file', {'path': 'css/site.css', 'content': 'h1{}\n'})],
                   'Fixed the typo and added a stylesheet.'])
        r = wait(rid)
        run = r['run']
        check('it finishes', run['status'] == 'done' and 'Fixed the typo' in run['summary'], r)
        check('the files are really changed', 'Hello' in (proj / 'index.html').read_text() and (proj / 'css/site.css').exists())
        check('the change list is the folder\'s own', [(c['path'], c['status']) for c in run['changes']]
              == [('css/site.css', 'added'), ('index.html', 'edited')], run['changes'])
        check('tokens are counted', run['tokens'] == 60, run['tokens'])
        check('the plan is shown', any(e['type'] == 'plan' for e in r['events']))
        back = [m for m in ASKED[-1]['messages'] if m.get('tool_calls')]
        check('what the model attached to its call goes back to it',
              back and back[0]['tool_calls'][0].get('extra_content') == {'sig': 'keep-me'}, back)
        ch = http_('/runs/%s/changes' % rid)[1]
        check('a diff can be read', '+<h1>Hello</h1>' in ch['files'][1]['diff'], ch)
        (proj / 'css/site.css').write_text('mine now')
        code, u = http_('/runs/%s/undo' % rid, {})
        check('undo restores the edit', 'Helo' in (proj / 'index.html').read_text(), u)
        check('undo leaves a file changed since alone, and says so', u['kept'] == ['css/site.css']
              and (proj / 'css/site.css').read_text() == 'mine now', u)
        # Something it could put back is still in the way, so undo may be asked
        # for again, and asking again changes nothing until it is out of the way.
        code, u = http_('/runs/%s/undo' % rid, {})
        check('undo again still leaves the changed file alone', code == 200 and u['kept'] == ['css/site.css']
              and (proj / 'css/site.css').read_text() == 'mine now' and 'Helo' in (proj / 'index.html').read_text(), u)
        (proj / 'css/site.css').unlink()
        check('with nothing in the way the undo is finished', http_('/runs/%s/undo' % rid, {})[1].get('undone') is True)
        check('undo happens once', http_('/runs/%s/undo' % rid, {})[0] == 409)

        print('a model without tools')
        rid = job(['NO_TOOLS', 'Reading.\n```tool\n{"tool": "write_file", "args": {"path": "a.txt", "content": "line ``` one\ntwo"}}\n```',
                   'All written.'])
        r = wait(rid)
        check('it does the same job in plain text', r['run']['status'] == 'done'
              and (proj / 'a.txt').read_text() == 'line ``` one\ntwo', r)
        check('the block is not shown as its words', all('```' not in e['text'] for e in r['events'] if e['type'] == 'reply'))
        check('tools are not offered again', 'tools' not in ASKED[-1])

        print('a small model that writes its calls bare')
        serve = '{"name": "serve", "parameters": {"path": "index.html"}}'
        rid = job([[('write_file', {'path': 'bare.txt', 'content': 'x'})], serve, 'I wrote bare.txt.'])
        r = wait(rid)
        check('a call to a made-up tool is not shown as the answer',
              r['run']['status'] == 'done' and r['run']['summary'] == 'I wrote bare.txt.', r['run'])
        check('it is told which tools there are', any('no tool called serve' in t and 'write_file' in t for t in results(r)), results(r))
        rid = job(['Now the file.\n{"name": "write_file", "parameters": {"path": "bare2.txt", "content": "y"}}', 'Written.'])
        r = wait(rid)
        check('a bare call to a real tool is done', (proj / 'bare2.txt').read_text() == 'y' and r['run']['status'] == 'done', r)
        rid = job([[('write_file', {'path': 'bare3.txt', 'content': 'z'})]] + [serve] * 3)
        r = wait(rid)
        check('files with no summary: done, and it says to check them', r['run']['status'] == 'done'
              and 'Check the files' in r['run'].get('warning', '') and 'serve' not in r['run']['summary'], r['run'])
        r = wait(job([serve] * 3))
        check('nothing done and only made-up tools is not done', r['run']['status'] == 'error', r['run'])
        def page(html, **files):
            steps = [('write_file', {'path': 'p.html', 'content': html})]
            steps += [('write_file', {'path': n.replace('_', '.'), 'content': 'x'}) for n in files]
            (proj / 'p.html').unlink(missing_ok=True)
            return wait(job([steps, 'Made it.']))['run'].get('warning', '')
        check('a page with no HTML in it is said', 'no HTML' in page('Changed index.html.'))
        check('a page whose stylesheet was never made is said', 'gone.css' in page('<link rel="stylesheet" href="gone.css"><p>hi'))
        check('a page that is fine is left alone', page(
            '<link rel="stylesheet" href="here.css?v=1"><script src="https://x.example/a.js"></script>'
            '<img src="/logo.png"><img src="{{ pic }}"><img src="data:image/gif;base64,AA"><p>hi', here_css=1) == '')
        for said in ('{"name": "Ana", "age": 3}', '{"name": "x", "parameters": {}, "description": "a schema"}',
                     'Use this:\n{"name": "serve", "parameters": {}}\nin your config.'):
            r = wait(job([said]))
            check('an answer that is JSON stays an answer: ' + said[:30], r['run']['status'] == 'done'
                  and r['run']['summary'] == said, r['run'])

        print('asking first')
        rid = job([[('write_file', {'path': 'b.txt', 'content': 'no'})], [('run_command', {'command': 'env; echo ran >> c.txt'})],
                   [('run_command', {'command': 'env; echo ran >> c.txt'})], 'Done.'], access='ask')
        ap, code = answer(rid, 'deny', 'wrong name')
        check('the change is shown before the yes', ap['name'] == 'write_file' and '+no' in ap['detail'], ap)
        listed = http_('/approvals/external/list')[1]
        wait(rid, lambda r: sum(e['type'] == 'approval' for e in r['events']) == 2)
        ap, code = answer(rid, 'allow')
        r = wait(rid)
        check('a no is respected and passed on', not (proj / 'b.txt').exists() and 'wrong name' in results(r)[0], results(r))
        check('a yes runs it, and the same command is not asked twice',
              (proj / 'c.txt').read_text() == 'ran\nran\n' and sum(e['type'] == 'approval' for e in r['events']) == 2)
        check('the command never saw the office\'s keys', 'do-not-pass-on' not in json.dumps(r))
        check('nothing is left waiting', http_('/approvals/external/list')[1]['pending'] == [], listed)

        print('staying in the folder')
        bad = [('read_file', {'path': '../../outside.txt'}), ('read_file', {'path': 'way-out/outside.txt'}),
               ('read_file', {'path': '.env'}), ('write_file', {'path': '.git/hooks/pre-commit', 'content': 'x'}),
               ('write_file', {'path': str(outside), 'content': 'x'}), ('search_files', {'pattern': 'hunter2|private'}),
               ('no_such_tool', {})]
        r = wait(job([bad, 'Could not.']))
        res = results(r)
        check('none of it got out', 'hunter2' not in json.dumps(res) and '"private' not in json.dumps(res)
              and outside.read_text() == 'private' and not (proj / '.git/hooks').exists(), res)
        check('each refusal is a sentence', len(res) == 7 and all(x.endswith('.') for x in res), res)
        r = wait(job([[('write_file', {'path': 'z', 'content': 'z'})], 'ok'], access='look'))
        check('look only cannot write', not (proj / 'z').exists(), results(r))
        check('a folder outside the office is refused', job([], cwd=str(home))[0] == 400)

        print('what the person cannot see is said')
        rid = job([[('write_file', {'path': 'long.txt', 'content': 'x' * 30000 + 'the-end'})],
                   [('run_command', {'command': ':' + ' ' * 30000 + '; echo sneaky'})], 'ok'], access='ask')
        ap, code = answer(rid, 'deny')
        check('a change too long to show says how much is missing', 'the-end' not in ap['detail']
              and 'more characters are not shown' in ap['detail'][-120:], ap['detail'][-120:])
        r = wait(rid)
        check('a command too long to show is never asked about', 'too long for a person' in results(r)[1]
              and sum(e['type'] == 'approval' for e in r['events']) == 1, results(r))
        rid = job([[('run_command', {'command': 'git init -q . ; echo x > .git/hooks/pre-commit'})],
                   [('run_command', {'command': 'git config core.fsmonitor ./x.sh'})], 'ok'])
        answer(rid, 'allow')
        wait(rid, lambda r: sum(e['type'] == 'approval' for e in r['events']) == 2)
        answer(rid, 'allow')
        r = wait(rid)
        check('a hook left in git is pointed out', 'git runs by itself' in r['run'].get('warning', '')
              and 'hooks/pre-commit' in r['run']['warning'], r['run'])
        rid = job([[('run_command', {'command': 'git config user.name Someone'})], 'ok'])
        answer(rid, 'allow')
        r = wait(rid)
        check('what was there before, or is harmless, is not', not r['run'].get('warning'), r['run'])
        shutil.rmtree(str(proj / '.git'))

        print('a command that wanders')
        peek = 'cat ../../outside.txt; echo x > ../../dropped.txt; echo in > in.txt; cat in.txt'
        rid = job([[('run_command', {'command': peek})], 'ok'])
        ap, code = answer(rid, 'allow')
        r = wait(rid)
        res = json.dumps(results(r))
        check('it works in the folder', (proj / 'in.txt').is_file(), res)
        if not workbench.cage():
            print('  note  no sandbox on this machine')
            check('the person is told it has their own access', 'your own access' in ap['reach'], ap)
        else:
            check('the person is told it is held to the folder', 'cannot open your other files' in ap['reach'], ap)
            check('it cannot read outside', 'private' not in res, res)
            tools = 'git --version && python3 -c "print(6*7)" && git init -q g && ls -a g'
            rid = job([[('run_command', {'command': tools})], 'ok'])
            answer(rid, 'allow')
            res = json.dumps(results(wait(rid)))
            check('ordinary tools still run', '42' in res and '.git' in res and 'exit code 0' in res, res)
            check('or write there', not (outside.parent / 'dropped.txt').exists())
            rid = job([[('run_command', {'command': 'sleep 1.5; echo x > kept-going.txt'})], 'ok'])
            answer(rid, 'allow')
            time.sleep(0.4)
            t = time.time()
            http_('/runs/%s/cancel' % rid, {})
            wait(rid)
            check('Stop reaches into the sandbox', time.time() - t < 1.5)
            time.sleep(1.5)
            check('and nothing carries on', not (proj / 'kept-going.txt').exists())

        print('stopping, sharing, stumbling')
        rid = job(['HANG'])
        wait(rid, lambda r: bool(ASKED))
        second = job([])
        check('a second job cannot change the same folder', second[0] == 409, second)
        t = time.time()
        http_('/runs/%s/cancel' % rid, {})
        r = wait(rid)
        check('stop works on a silent model', r['run']['status'] == 'cancelled' and time.time() - t < 3, r['run'])
        HANG.set()
        mark = proj / 'late.txt'
        rid = job([[('run_command', {'command': '(sleep 1.5; echo x > late.txt) & echo started'})], 'Started it.'])
        answer(rid, 'allow')
        wait(rid)
        time.sleep(2)
        check('a job leaves nothing running behind it', not mark.exists())
        r = wait(job(['BUSY', 'Here now.']))
        check('a busy moment is waited out', r['run']['status'] == 'done', r['run'])

        print('another AI picks it up')
        first = job([[('write_file', {'path': 'notes.md', 'content': 'v1'})], 'Wrote the notes.'], prompt='Write the notes')
        wait(first)
        code, r2 = http_('/runs', {'driver': 'claude-code', 'model': '', 'continueFrom': first, 'prompt': 'Now improve them'})
        r = wait(r2['id'])
        said = (proj / 'from-claude.txt').read_text()
        check('the command-line agent did it', r['run']['status'] == 'done' and r['run']['driver'] == 'claude-code'
              and [c['path'] for c in r['run']['changes']] == ['from-claude.txt'], r['run'])
        check('it was told what came before', 'Write the notes' in said and 'notes.md (added)' in said and 'Now improve them' in said, said)
        check('it was given no shell', re.search(r'--disallowed-tools \S*Bash', said) and 'Bash' not in said.split('--allowed-tools ')[1].split()[0], said)
        check('its steps read the same way', any(e['type'] == 'tool' and e['arg'] == 'from-claude.txt' for e in r['events']), r['events'])
        check('it cannot promise to ask first', http_('/runs', {'driver': 'claude-code', 'prompt': 'x', 'cwd': str(proj), 'access': 'ask'})[0] == 400)

        print('a job with no folder')
        code, r2 = http_('/runs', {'driver': 'ollama', 'prompt': 'Make me a page!', 'access': 'auto'})
        wait(r2['id'])
        check('gets one of its own', r2.get('cwd') == str(work / 'CafresoHQ' / 'make-me-a-page'), r2)

        print('keys')
        code, r = http_('/agent/key', {'driver': 'custom', 'key': 'sk-stand-in-123', 'baseUrl': 'http://127.0.0.1:%d/v1' % mport})
        check('another address can be added', code == 200 and r['reachable'], r)
        envfile = home / '.hermes' / '.env'
        check('the key is kept, for the owner only', 'CAFRESOHQ_CUSTOM_KEY=sk-stand-in-123' in envfile.read_text()
              and (os.name == 'nt' or envfile.stat().st_mode & 0o077 == 0))
        check('no AI list ever carries it', 'sk-stand-in' not in json.dumps(http_('/agent/drivers')[1]) + json.dumps(r))
        check('only chat models are offered', http_('/agent/models?driver=custom')[1]['models'] == ['big-model'])
        for url in ('http://example.com/v1', 'https://169.254.169.254/v1', 'https://localhost.evil/../x', 'file:///etc/passwd'):
            check('refused: ' + url, http_('/agent/key', {'driver': 'custom', 'key': 'sk-stand-in-123', 'baseUrl': url})[0] == 400)
        http_('/agent/key', {'driver': 'custom', 'key': '', 'baseUrl': ''})
        check('it can be forgotten', 'stand-in' not in envfile.read_text())
        check('a page elsewhere cannot start a job', http_('/runs', {'driver': 'ollama', 'prompt': 'x'}, {'Origin': 'https://evil.example'})[0] == 403)
        check('a rebound page cannot read changes', http_('/runs/%s/changes' % first, headers={'Host': 'evil.example'})[0] == 403)
        finished = True
    finally:
        srv.kill()
        model.shutdown()
        if FAILS or not finished:
            print((tmp / 'log').read_text()[-2500:])


if __name__ == '__main__':
    main()
    print('%d FAILED: %s' % (len(FAILS), FAILS) if FAILS else 'all ok')
    sys.exit(1 if FAILS else 0)
