#!/usr/bin/env python3
"""A Library with thousands of files lists, searches and maps all of them.

/vault/list stopped at the newest 500 files and nothing said so: "All notes"
read 500, a click on any older note on the map did nothing, and a coworker whose
own notes were older was told its memory was empty. Search read every note one
character at a time (2.6 seconds over 5,000) and put a note NAMED what was typed
below any that only repeated the words.

Run: python3 scripts/test_a_big_library_is_all_there.py
"""
import json
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import time
import types
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
FAILS = []


def check(name, cond, detail=''):
    print(('  ok    ' if cond else '  FAIL  ') + name + ('' if cond else f'  {detail}'))
    if not cond:
        FAILS.append(name)


def call(port, path, method='GET', body=None):
    base = f'http://127.0.0.1:{port}'
    req = urllib.request.Request(base + path, data=body, method=method,
                                 headers={'Origin': base})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b'null')
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b'null')


def search(port, q, **more):
    return call(port, '/vault/search?' + urllib.parse.urlencode({'q': q, **more}))


def the_office():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        home = pathlib.Path(tmp) / 'home'
        vault = pathlib.Path(tmp) / 'state' / 'vault'
        for d in (home, vault / 'Log', vault / 'Agents' / 'Mia', vault / '.git'):
            d.mkdir(parents=True)
        old = vault / 'Agents' / 'Mia' / 'prices.md'
        old.write_text('The café charges 4 euros.\n', encoding='utf-8')
        os.utime(old, (1_600_000_000, 1_600_000_000))
        (vault / 'Budget.md').write_text('---\ntags: [money]\n---\nWhat we spend.\n', encoding='utf-8')
        os.utime(vault / 'Budget.md', (1_600_000_000, 1_600_000_000))
        (vault / '.git' / 'hidden.md').write_text('budget', encoding='utf-8')
        for i in range(700):
            (vault / 'Log' / f'day {i}.md').write_text(
                '---\ntags: [log]\n---\n' + 'the budget again. ' * 5, encoding='utf-8')
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            port = s.getsockname()[1]
        env = {**os.environ, 'PORT': str(port), 'HOME': str(home),
               'CAFRESOHQ_HQ_STATE_DIR': str(vault.parent)}
        for k in ('CAFRESOHQ_API_KEY', 'CAFRESOHQ_VAULT', 'CAFRESOHQ_VAULT_BACKEND',
                  'CAFRESOHQ_MEMBER_STORAGE'):
            env.pop(k, None)
        srv = subprocess.Popen([sys.executable, 'serve.py'], cwd=ROOT, env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(150):
                try:
                    if call(port, '/vault/status')[0] == 200:
                        break
                except OSError:
                    time.sleep(0.1)
            listed = call(port, '/vault/list')[1]
            paths = {f['path'] for f in listed['files']}
            check('every file is listed, past 500', len(paths) == 702, len(paths))
            check('the total is told', listed.get('total') == 702, listed.get('total'))
            check("a coworker's old note is there", 'Agents/Mia/prices.md' in paths)
            check('hidden folders stay out', not any('.git' in p for p in paths))

            got = search(port, 'budget')[1]
            check('the note named what was typed comes first',
                  got['hits'][0]['path'] == 'Budget.md', got['hits'][0])
            check('the search says how many matched', got['total'] == 701, got['total'])
            check('a snippet skips the settings block on top',
                  '---' not in got['hits'][1]['snippet'], got['hits'][1]['snippet'])
            got = search(port, 'money')[1]['hits']
            check('a word only in that block is still found and shown',
                  got and 'money' in got[0]['snippet'], got)
            got = search(port, 'cafe')[1]['hits']
            check('accents fold, and the snippet keeps them',
                  got and 'café' in got[0]['snippet'], got)
            s, _ = search(port, 'budget', limit='abc')
            check('a limit that is not a number still answers', s == 200, s)

            s, _ = call(port, '/vault/note?path=', 'PUT', b'x')
            check('a note with no name is refused', s == 400 and not (vault / '.md').exists(), s)

            note = vault / 'Budget.md'
            note.write_text('[[day 1]]', encoding='utf-8')
            os.utime(note, ns=(1_700_000_000_100_000_000,) * 2)
            call(port, '/vault/graph')
            note.write_text('[[day 2]]', encoding='utf-8')
            os.utime(note, ns=(1_700_000_000_900_000_000,) * 2)
            g = call(port, '/vault/graph')[1]
            to = [e['target'] for e in g['edges'] if e['source'] == 'Budget.md']
            check('two saves in one second both reach the map', to == ['Log/day 2.md'], to)
        finally:
            srv.terminate()
            srv.wait(10)


def the_bucket():
    sys.path.insert(0, str(ROOT))
    import kg_builder
    names = [f'n{i:04}' for i in range(2500)]

    class Bucket:
        def list_objects(self, ns, b, prefix='', fields='', limit=1000, start=None):
            at = names.index(start) if start else 0
            page = names[at:at + limit]
            after = names[at + limit] if at + limit < len(names) else None
            return types.SimpleNamespace(data=types.SimpleNamespace(
                objects=page, next_start_with=after))
    got = list(kg_builder.oci_list_all(Bucket(), 'ns', 'b', '', 'name'))
    check('a hosted Library is read past its first 1,000 files', got == names, len(got))


the_office()
the_bucket()
print(f'\n{len(FAILS)} FAILED' if FAILS else '\nall passed')
sys.exit(1 if FAILS else 0)
