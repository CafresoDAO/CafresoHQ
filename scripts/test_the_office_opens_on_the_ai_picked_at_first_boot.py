#!/usr/bin/env python3
"""The office opens on the AI the boss picked before it was on screen.

Cafreso Linux asks "which AI?" in its own first-boot setup and leaves the
answer in the office's state as `first-brain`. Pinned, with the real serve.py
and the real page: a picked AI that is not ready opens the connect step at
that AI, even when another one is; with no pick, the ready one is used. Home,
which is on screen first, and the Office's own welcome both keep to this.

Run: python3 scripts/test_the_office_opens_on_the_ai_picked_at_first_boot.py
"""
import http.server
import importlib.util
import json
import sys
import threading
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / f'{name}.py')
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


C = load('test_an_ai_connects_in_one_click')
S = load('test_a_coworker_signs_in_with_the_subscription_you_already_pay_for')
H = S.H
HOME = "(document.querySelector('.fr .connect-opt.is-open .connect-title') || {}).textContent || " \
       "((document.querySelector('.hm-box') && !document.querySelector('.hm-pick.warn')) ? 'ready' : '')"
TO_OFFICE = "[...document.querySelectorAll('.rail nav a')].find(a => /Office/.test(a.textContent)).click()"
# The crew also stands there while the office is still looking for an AI.
CREW = "(!!document.querySelector('.welcome-crew') && !/^Looking/.test((document.querySelector('.welcome-crew-ai') || {}).textContent || ''))"
OPEN_PANE = "((document.querySelector('.modal .connect-opt.is-open .connect-title') || {}).textContent || '')"


def first_screen(fake, picked):
    """→ what Home opens on ('ready', or the title of the open choice on the
    connect step), then the same for the Office ('crew', or that title)."""
    C.Fake.models[:] = ['llama3.2:3b']      # Ollama is up, with a model: ready
    o = C.Office(fake, True)
    proc = None
    try:
        if picked:
            req = urllib.request.Request(o.base + '/hq/state/first-brain', method='PUT',
                                         data=json.dumps({'driver': picked}).encode(),
                                         headers={'Content-Type': 'application/json'})
            urllib.request.urlopen(req, timeout=10).read()
        real, H.press_escape = H.press_escape, lambda _ws: None
        try:
            proc, ws = S.open_office(o.base)
        finally:
            H.press_escape = real
        H.wait_for(ws, HOME, 40, 'Home')
        home = H.evaluate(ws, HOME)
        H.evaluate(ws, TO_OFFICE)
        H.wait_for(ws, f'{CREW} || !!{OPEN_PANE}', 40, 'the first screen')
        return home, 'crew' if H.evaluate(ws, CREW) else H.evaluate(ws, OPEN_PANE)
    finally:
        if proc:
            proc.kill()
        o.close()


def main():
    print('the office opens on the AI picked at first boot')
    if H.find_chrome() is None or not (ROOT / 'dist-ui' / 'manifest.json').exists():
        print('  SKIPPED — no headless browser, or the UI is not built')
        return 0
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), C.Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    fake = f'http://127.0.0.1:{srv.server_address[1]}'
    for picked, want in (('', 'crew'), ('ollama', 'crew'), ('not-an-ai', 'crew'),
                         ('codex', 'Use my Claude or ChatGPT plan'), ('openrouter', 'Start free')):
        home, office = first_screen(fake, picked)
        C.check(f'picked {picked or "nothing"}: Home opens on {want}', home == want.replace('crew', 'ready'), home)
        C.check(f'picked {picked or "nothing"}: the Office opens on {want}', office == want, office)
    print()
    print(f'{len(C.FAILS)} FAILED' if C.FAILS else 'all checks passed')
    return 1 if C.FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
