#!/usr/bin/env python3
"""The page arrives once, and an open office does not wear the machine out.

  · the page's own files go out compressed, a hashed bundle is kept for good,
    and everything else is asked about again and answered with an empty 304;
  · "the same file" is judged by content: an update whose file carries an older
    date is still picked up;
  · nothing that reports the office's state may be kept, or a dead office would
    look alive;
  · a slow Google Fonts cannot hold the page back;
  · scenery that never stops moves in steps. A glide redraws the screen 60 times
    a second, a whole processor core where there is no graphics card;
  · the Library's accent folding gives what the slow character-by-character
    reading gave, positions included.
"""
import gzip
import os
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
FAILS = []


def check(name, cond, detail=''):
    print('  %s %s%s' % ('ok   ' if cond else 'FAIL ', name, '' if cond else '  — ' + str(detail)[:400]))
    if not cond:
        FAILS.append(name)


def slow_fold(s):
    out, idx = [], []
    for i, c in enumerate(s):
        for ch in unicodedata.normalize('NFD', c):
            if unicodedata.category(ch) == 'Mn':
                continue
            for lc in ch.lower():
                out.append(lc)
                idx.append(i)
    return ''.join(out), idx


def main():
    src = (ROOT / 'serve.py').read_text(encoding='utf-8')
    ns = {'unicodedata': unicodedata}
    exec(src[src.index('def _fold_accents'):src.index('def _vault_search_hit')], ns)
    for s in ('', 'Plain Note', 'Únicas investigación', 'u\u0301nicas', 'İstanbul ΣΑΣ', '한국어 ﬁn 🎉'):
        folded, where = ns['_fold_accents'](s)
        check('folding %r' % s, (folded, list(where)) == slow_fold(s), (folded, list(where)))

    html = (ROOT / 'hq.html').read_text(encoding='utf-8')
    fonts = re.findall(r'<link [^>]*fonts\.googleapis\.com/css2[^>]*>', html)
    check('Google Fonts cannot hold the page back',
          len(fonts) == 1 and 'media="print"' in fonts[0] and "this.media='all'" in fonts[0], fonts)

    css = re.sub(r'/\*.*?\*/', '', (ROOT / 'styles.css').read_text(encoding='utf-8'), flags=re.S)
    for name in ('bob', 'px-drift', 'px-sway', 'px-patrol', 'px-twinkle', 'px-think', 'scroll', 'hm-pulse', 'pulse'):
        uses = re.findall(r'(?<![\w-])%s [\d.]+s[^,;]*infinite[^,;]*' % re.escape(name), css)
        check('%s moves in steps' % name, uses and all('steps(' in u for u in uses), uses)

    tmp = pathlib.Path(tempfile.mkdtemp(prefix='fast-'))
    web, home = tmp / 'web', tmp / 'home'
    home.mkdir()
    shutil.copytree(ROOT, web, ignore=shutil.ignore_patterns('node_modules', '.git', 'hq-state', 'dist-ui', 'scripts', 'docs'))
    (web / 'dist-ui' / 'bundle').mkdir(parents=True)
    bundle = b'console.log("office");\n' * 400
    (web / 'dist-ui' / 'bundle' / 'hq-app-0123456789.js').write_bytes(bundle)
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    env = dict(os.environ, HOME=str(home), PORT=str(port), CAFRESOHQ_HQ_STATE_DIR=str(tmp / 'state'))
    office = subprocess.Popen([sys.executable, 'serve.py'], cwd=web, env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def get(path, **headers):
        req = urllib.request.Request('http://127.0.0.1:%d%s' % (port, path),
                                     headers={k.replace('_', '-'): v for k, v in headers.items()})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()
    try:
        for _ in range(200):
            try:
                get('/health')
                break
            except OSError:
                time.sleep(0.05)
        code, h, body = get('/bundle/hq-app-0123456789.js', Accept_Encoding='gzip, deflate, br')
        check('a bundle is compressed', h['Content-Encoding'] == 'gzip' and gzip.decompress(body) == bundle, dict(h))
        check('a hashed bundle is kept for good', 'immutable' in h['Cache-Control'], h['Cache-Control'])
        check('a cache keeps the two forms apart', 'Accept-Encoding' in h['Vary'], h['Vary'])
        code, h, body = get('/bundle/hq-app-0123456789.js')
        check('a client that cannot unpack gets it plain', not h['Content-Encoding'] and body == bundle, dict(h))

        code, h, body = get('/styles.css')
        check('a plain name is asked about every time', h['Cache-Control'] == 'no-cache', h['Cache-Control'])
        code, h2, again = get('/styles.css', If_None_Match=h['ETag'])
        check('unchanged is an empty 304', (code, again) == (304, b''), (code, len(again)))
        sheet = web / 'styles.css'
        sheet.write_bytes(sheet.read_bytes().replace(b'a', b'b', 1))
        os.utime(sheet, (1, 1))
        code, h3, again = get('/styles.css', If_None_Match=h['ETag'], If_Modified_Since=h['Last-Modified'] or 'Thu, 24 Dec 2026 00:00:00 GMT')
        check('a changed file with an older date is sent', (code, again) == (200, sheet.read_bytes()), code)

        for path in ('/health', '/runs', '/vault/list', '/agent/drivers'):
            code, h, body = get(path)
            check('%s is never kept' % path, code == 200 and 'no-store' in h['Cache-Control'] and not h['ETag'], (code, h['Cache-Control']))
        for path in ('/serve.py', '/.npmrc', '/hq.html/../serve.py', '/assets/'):
            check('%s stays closed' % path, get(path)[0] == 404, get(path)[0])
    finally:
        office.kill()
        office.wait()
        shutil.rmtree(tmp, ignore_errors=True)
    print('\n%s' % ('FAILED: ' + ', '.join(FAILS) if FAILS else 'all good'))
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
