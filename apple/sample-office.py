#!/usr/bin/env python3
"""A throwaway office for trying the Apple apps: a real serve.py in a temporary
folder, with two coworkers, one note and a stand-in brain. It never touches your
own office, and Ctrl-C removes it.

    python3 apple/sample-office.py

Prints the office's address and a link that pairs one phone, once.
"""
import http.server
import importlib.util
import json
import pathlib
import shutil
import signal
import tempfile
import threading

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    'runs_test', str(ROOT / 'scripts' / 'test_a_job_outlives_the_tab_that_started_it.py'))
T = importlib.util.module_from_spec(spec)
spec.loader.exec_module(T)


class Brain(http.server.BaseHTTPRequestHandler):
    """Reads the brief first, then answers from it."""

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
        last = str((body.get('messages') or [{}])[-1].get('content', ''))
        text = 'The launch is on Friday.' if last.startswith('TOOL RESULT') else "I'll check the brief.\n[VAULT_READ: Brief.md]"
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        for piece in ({'choices': [{'delta': {'content': text}}]},
                      {'choices': [], 'usage': {'prompt_tokens': 11, 'completion_tokens': 4}}):
            self.wfile.write(('data: ' + json.dumps(piece) + '\n\n').encode())
        self.wfile.write(b'data: [DONE]\n\n')


def stop(*_):
    raise KeyboardInterrupt


def main():
    # A shell that starts this with "&" has it ignore Ctrl-C, so both are asked for by name.
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    brain = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Brain)
    threading.Thread(target=brain.serve_forever, daemon=True).start()
    tmp = pathlib.Path(tempfile.mkdtemp(prefix='sample-office-'))
    srv = None
    try:
        for d in ('vault', 'hq/memory', 'work'):
            (tmp / d).mkdir(parents=True)
        (tmp / 'vault' / 'Brief.md').write_text('# Brief\n\nThe launch is on Friday.\n')
        (tmp / 'hq' / 'memory' / 'agents.json').write_text(json.dumps([
            {'id': 'a1', 'name': 'Robin', 'role': 'Researcher', 'tools': ['vault']},
            {'id': 'a2', 'name': 'Jules', 'role': 'Builder', 'tools': ['web']}]))
        srv, base, up = T.start_server(tmp, brain.server_address[1])
        if not up:
            raise SystemExit('The sample office did not start.')
        code, pair = T.call(base, '/devices/pair', {})
        print('Office:', base, flush=True)
        print('Link:  ', pair.get('link') or 'none (%s %s)' % (code, pair), flush=True)
        srv.wait()
    except KeyboardInterrupt:
        pass
    finally:
        if srv:
            srv.terminate()
            srv.wait()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    main()
