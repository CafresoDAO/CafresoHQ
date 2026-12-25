#!/usr/bin/env python3
"""A job never costs you your own files, and one bad thing never stops the office.

Found on 2026-12-25 by five testers using the office as a person would. Each
check drives a real serve.py against a stand-in model:

  · Undo moves a renamed file back when it was too big to keep a copy of;
  · Undo leaves alone what you wrote in the folder while the job ran;
  · undoing two jobs in the wrong order does not lock the first one;
  · one slow search pattern does not freeze everybody's office;
  · steps that arrive garbled end the job after a few, not after two hundred;
  · half an emoji and an old file name with odd bytes do not end a job;
  · a run log cut short by a full disk does not stop the office starting;
  · a repeating job starts again once its folder is back, and can be paused
    while its folder is away;
  · a list of waiting jobs that cannot be read does not stop the office;
  · a link in a folder does not let the office publish what it points to;
  · a file name in any alphabet can be opened;
  · a visitor who connects and says nothing does not hold up an https office;
  · the Library stays where you put it, and never saves over a note that
    someone else changed while you had it open.
"""
import json
import os
import pathlib
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import http.server
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import test_any_ai_does_real_work_in_a_folder as kit   # noqa: E402  (the stand-in model)

FAILS = []


def check(name, cond, detail=''):
    print('  %s %s%s' % ('ok   ' if cond else 'FAIL ', name, ('' if cond else '  — ' + str(detail)[:500])))
    if not cond:
        FAILS.append(name)


class Office:
    def __init__(self, tmp, mport):
        self.tmp, self.port = tmp, kit.free_port()
        self.base = 'http://127.0.0.1:%d' % self.port
        self.state, self.work = tmp / 'state', tmp / 'Work'
        self.env = {k: v for k, v in os.environ.items() if not kit.re.search('KEY|PROXY|proxy', k)}
        self.env.update(PORT=str(self.port), HOME=str(tmp / 'home'), CAFRESOHQ_HQ_STATE_DIR=str(self.state),
                        HERMES_HOME=str(tmp / 'home/.hermes'), CAFRESOHQ_ALLOWED_DIRS=str(self.work),
                        CAFRESOHQ_OLLAMA_URL='http://127.0.0.1:%d/v1' % mport, CAFRESOHQ_CLAUDE_BIN=str(tmp / 'none'))
        self.proc = None

    def start(self, **env):
        log = open(str(self.tmp / 'log'), 'a')
        self.proc = subprocess.Popen([sys.executable, str(ROOT / 'serve.py')], cwd=str(ROOT), env=dict(self.env, **env),
                                     stdout=log, stderr=log)
        for _ in range(100):
            try:
                return self.ask('/health')[0] == 200
            except OSError:
                if self.proc.poll() is not None:
                    return False
                time.sleep(0.1)
        return False

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()

    def ask(self, path, body=None, method=None, raw=None, timeout=15):
        data = raw if raw is not None else None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method, headers={'content-type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                code, text, self.head = r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            code, text, self.head = e.code, e.read(), e.headers
        try:
            return code, json.loads(text)
        except ValueError:
            return code, text

    def job(self, script, cwd, **more):
        kit.SCRIPT[:] = script
        kit.ASKED[:] = []
        code, r = self.ask('/runs', dict({'driver': 'ollama', 'model': 'big-model', 'cwd': str(cwd), 'access': 'auto', 'prompt': 'Do it'}, **more))
        return r['id'] if code == 202 else (code, r)

    def wait(self, rid, until=None, secs=25):
        end = time.time() + secs
        while time.time() < end:
            r = self.ask('/runs/' + rid)[1]
            if until(r) if until else r['run']['status'] != 'running':
                return r
            time.sleep(0.05)
        return r

    def yes(self, rid):
        r = self.wait(rid, lambda r: r['run'].get('waiting') or r['run']['status'] != 'running')
        for e in r['events']:
            if e['type'] == 'approval':
                self.ask('/approvals/external/decide', {'id': e['id'], 'decision': 'allow'})

    def undo(self, rid):
        return self.ask('/runs/%s/undo' % rid, {})[1]


def undo(o):
    print('undo gives back what the job took, and only that')
    d = o.work / 'photos'
    d.mkdir()
    big = os.urandom(3_000_000)
    (d / 'IMG_1.jpg').write_bytes(big)
    (d / 'notes.txt').write_text('mine\n')
    rid = o.job([[('run_command', {'command': 'mv IMG_1.jpg beach.jpg'})], 'Renamed.'], d)
    o.yes(rid)
    o.wait(rid)
    check('the photo was renamed', not (d / 'IMG_1.jpg').exists() and (d / 'beach.jpg').exists())
    u = o.undo(rid)
    check('undo gives it its old name back', (d / 'IMG_1.jpg').is_file() and (d / 'IMG_1.jpg').read_bytes() == big
          and not (d / 'beach.jpg').exists(), (u, os.listdir(str(d))))

    slow = threading.Event()
    kit.HANG.clear()
    rid = o.job([[('write_file', {'path': 'made.txt', 'content': 'job\n'})], 'HANG', 'ok'], d)
    o.wait(rid, lambda r: any(e['type'] == 'tool_result' for e in r['events']))
    time.sleep(0.2)
    with open(str(d / 'notes.txt'), 'a') as f:
        f.write('an hour of my writing\n')
    (d / 'my-own.txt').write_text('new, by me\n')
    o.ask('/runs/%s/cancel' % rid, {})
    kit.HANG.set()
    slow.set()
    r = o.wait(rid)
    o.undo(rid)
    check('what you wrote meanwhile is still there', (d / 'notes.txt').read_text() == 'mine\nan hour of my writing\n'
          and (d / 'my-own.txt').exists(), (r['run'], os.listdir(str(d))))
    check('what the job made is gone', not (d / 'made.txt').exists())

    p = o.work / 'order'
    p.mkdir()
    a = o.job([[('write_file', {'path': 'page.html', 'content': 'one\n'})], 'made'], p)
    o.wait(a)
    b = o.job([[('edit_file', {'path': 'page.html', 'old': 'one', 'new': 'two'})], 'changed'], p, continueFrom=a)
    o.wait(b)
    u = o.undo(a)
    check('the older job waits for the newer one', u.get('kept') == ['page.html'] and u.get('undone') is False, u)
    o.undo(b)
    check('and can be undone after it', o.undo(a).get('undone') is True and not (p / 'page.html').exists())


def rough_input(o):
    print('one bad thing does not end the job, or the office')
    d = o.work / 'rough'
    d.mkdir()
    (d / 't.txt').write_text('a' * 34 + '!\n')
    rid = o.job([[('search_files', {'pattern': '(a+)+$'})], 'ok'], d, access='look')
    time.sleep(0.7)
    t = time.time()
    try:
        o.ask('/health', timeout=5)
        took = time.time() - t
    except OSError:
        took = 99
    check('a slow search does not freeze the office', took < 2, '%.1f s' % took)
    o.ask('/runs/%s/cancel' % rid, {})
    o.wait(rid)
    rid = o.job([[('read_file', 'cut of')]] * 30 + ['ok'], d)
    r = o.wait(rid)
    check('garbled steps end the job early, with a reason', r['run']['status'] == 'error' and len(kit.ASKED) < 8
          and 'garbled' in r['run']['error'], (len(kit.ASKED), r['run']))
    r = o.wait(o.job(['Hi \ud83d there'], d))
    check('half an emoji does not end the job', r['run']['status'] == 'done', r['run'])
    if sys.platform.startswith('linux'):
        with open(os.path.join(os.fsencode(str(d)), b'caf\xe9.txt'), 'wb') as f:
            f.write(b'old name\n')
        r = o.wait(o.job([[('list_files', {})], 'listed'], d))
        check('an old file name with odd bytes does not end the job', r['run']['status'] == 'done', r['run'])


def files(o):
    print('files and links')
    d = o.work / 'site'
    d.mkdir()
    (o.tmp / 'private.txt').write_text('PRIVATE')
    (d / 'index.html').write_text('<h1>hi</h1>')
    os.symlink(str(o.tmp / 'private.txt'), str(d / 'link.txt'))
    r = o.ask('/fs/collect?path=' + urllib.parse.quote(str(d)))[1]
    check('publishing a folder leaves out what a link points to outside', [f['path'] for f in r['files']] == ['index.html'], r)
    (d / '报告 é.txt').write_text('hello', encoding='utf-8')
    code, text = o.ask('/fs/file?path=' + urllib.parse.quote(str(d / '报告 é.txt')))
    check('a file name in any alphabet opens', code == 200 and text == b'hello', (code, text))
    win = 'a\r\nb\r\n'
    o.ask('/tools/exec', {'tool': 'FILE_WRITE', 'arg': str(d / 'win.txt'), 'body': win})
    check('a Windows file keeps its line ends', (d / 'win.txt').read_bytes() == win.encode(), (d / 'win.txt').read_bytes())


def library(o):
    print('the Library')
    vault = o.work / 'My notes'
    vault.mkdir()
    code, r = o.ask('/vault/configure', {'root': str(vault)})
    check('a folder can be chosen for it', code == 200, r)
    note = vault / 'plan.md'
    note.write_text('one\n')
    q = '/vault/note?path=plan.md'
    o.ask(q)
    was = o.head.get('X-Note-Hash') or ''
    note.write_text('one\nadded by a coworker\n')
    code, r = o.ask(q + '&mode=write&was=' + was, method='PUT', raw=b'one, and mine\n')
    check('a note changed meanwhile is not saved over', code == 409 and 'coworker' in note.read_text(), (code, r))
    now = r.get('hash') or ''
    code, r = o.ask(q + '&mode=write&was=' + now, method='PUT', raw=b'both\n')
    check('and is once you have seen the change', code == 200 and note.read_text() == 'both\n' and r.get('hash'), (code, r))
    o.stop()
    o.start()
    code, r = o.ask('/vault/list')
    check('the folder is remembered after a restart', code == 200 and any(f['path'] == 'plan.md' for f in r['files']), r)


def schedules(o):
    print('repeating jobs')
    d = o.work / 'usb'
    d.mkdir()
    crew = o.state / 'crew.json'

    def due():
        o.stop()
        doc = json.loads(crew.read_text())
        for s in doc['schedules']:
            s['nextAt'] = int(time.time() * 1000) - 1000
        crew.write_text(json.dumps(doc))
        kit.SCRIPT[:] = ['fine'] * 4
        check('the office starts', o.start())
        time.sleep(2.2)
        return o.ask('/crew')[1]
    code, r = o.ask('/crew/schedules', {'prompt': 'Nightly tidy', 'driver': 'ollama', 'model': 'big-model', 'access': 'look',
                                        'cwd': str(d), 'cron': '0 9 * * *'})
    sid = r['schedule']['id']
    d.rename(o.work / 'usb-away')
    due()
    code, r = o.ask('/crew/schedules', {'id': sid, 'enabled': False})
    check('it can be paused while its folder is away', code == 200 and r['schedule']['enabled'] is False, r)
    (o.work / 'usb-away').rename(d)
    o.ask('/crew/schedules', {'id': sid, 'enabled': True})
    due()
    n = [r for r in o.ask('/runs')[1]['runs'] if r['prompt'].startswith('Nightly tidy')]
    check('it starts again when the folder is back', len(n) >= 1, n)


def start_anyway(o):
    print('the office starts whatever is in its folder')
    rid = o.job(['日本語の答え'], o.work / 'rough')
    o.wait(rid)
    o.stop()
    log = o.state / 'runs' / (rid + '.jsonl')
    whole = log.read_bytes()
    log.write_bytes(whole[:whole.index('語'.encode()) + 1] if '語'.encode() in whole else whole + b'{"text": "\xe6\x97')
    crew = o.state / 'crew.json'
    keep = crew.read_bytes()
    crew.write_text('[]')
    check('it starts', o.start())
    check('its jobs can be listed', o.ask('/runs')[0] == 200)
    code, r = o.ask('/crew')
    check('it says which list it cannot read', code == 500 and 'crew.json' in r.get('error', ''), (code, r))
    check('and leaves that file as it was', crew.read_text() == '[]')
    o.stop()
    crew.write_bytes(keep)


def https(o):
    if not shutil.which('openssl'):
        print('  skip  https: no openssl here')
        return
    print('https')
    cert, key = str(o.tmp / 'c.pem'), str(o.tmp / 'k.pem')
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', key, '-out', cert, '-days', '2',
                    '-subj', '/CN=localhost'], check=True, capture_output=True)
    log = open(str(o.tmp / 'log'), 'a')
    o.proc = subprocess.Popen([sys.executable, str(ROOT / 'serve.py')], cwd=str(ROOT), stdout=log, stderr=log,
                              env=dict(o.env, CAFRESOHQ_TLS_CERT=cert, CAFRESOHQ_TLS_KEY=key))
    ctx = ssl._create_unverified_context()

    def up():
        try:
            return urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx)).open(
                'https://127.0.0.1:%d/health' % o.port, timeout=4).status == 200
        except OSError:
            return False
    for _ in range(50):
        if up():
            break
        time.sleep(0.2)
    with socket.create_connection(('127.0.0.1', o.port)):
        time.sleep(0.3)
        check('a silent visitor does not hold everybody up', up())


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix='yours-')).resolve()
    for n in ('Work', 'state', 'home'):
        (tmp / n).mkdir()
    mport = kit.free_port()
    model = http.server.ThreadingHTTPServer(('127.0.0.1', mport), kit.Model)
    threading.Thread(target=model.serve_forever, daemon=True).start()
    o = Office(tmp, mport)
    try:
        check('the office starts', o.start())
        for part in (undo, rough_input, files, library, schedules, start_anyway, https):
            try:
                part(o)
            except Exception as e:                                  # noqa: BLE001
                check('%s ran to the end' % part.__name__, False, '%s: %s' % (type(e).__name__, e))
                if not (o.proc and o.proc.poll() is None):
                    o.start()
    finally:
        o.stop()
        model.shutdown()
        if FAILS:
            print((tmp / 'log').read_text(errors='replace')[-2500:])
        shutil.rmtree(str(tmp), ignore_errors=True)
    print()
    print('%d FAILED: %s' % (len(FAILS), FAILS) if FAILS else 'all ok')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
