#!/usr/bin/env python3
"""The office's computer tools, for any brain that speaks MCP.

A thin line to the running office: this holds no rules and does no work. The
office checks every call, asks the person when it should, and runs it.

    command   python3 os_mcp.py
    env       CAFRESOHQ_HQ_URL    default http://127.0.0.1:8787
              CAFRESOHQ_API_KEY   if the office has one
              CAFRESOHQ_AGENT     the coworker's name, shown when asking
              CAFRESOHQ_CWD       the coworker's folder
              CAFRESOHQ_JOB       a Home job's id: then these are that job's own
                                  tools (workbench.py), in the job's folder,
                                  instead of the computer's
              CAFRESOHQ_TOOLS     'kit' for the coworker's memory, skills and
                                  connectors (coworker_kit.py) instead, or the
                                  path of a room's tools (cos/runtime_hands.py)
              CAFRESOHQ_HOME_JOB  set for a job the person started on Home
              CAFRESOHQ_LOOK      set when the job may only look

Standard library only.
"""
import json
import os
import ssl
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request

URL = os.environ.get('CAFRESOHQ_HQ_URL', 'http://127.0.0.1:8787').rstrip('/')
JOB = os.environ.get('CAFRESOHQ_JOB', '')
TOOLS = os.environ.get('CAFRESOHQ_TOOLS', '')
KIT, ROOM = TOOLS == 'kit', TOOLS.startswith('/')
NAME = 'cafreso-job' if JOB else 'cafreso-office' if KIT else 'cafreso-room' if ROOM else 'cafreso-computer'
AGENT, LOOK = os.environ.get('CAFRESOHQ_AGENT', ''), bool(os.environ.get('CAFRESOHQ_LOOK'))
if JOB:
    LIST, CALL, RESULT = '/runs/%s/tools' % JOB, '/runs/%s/tool' % JOB, '/runs/%s/tool?call=' % JOB
elif KIT:
    LIST = '/kit/tools?agent=%s%s' % (urllib.parse.quote(AGENT), '&look=1' if LOOK else '')
    CALL, RESULT = '/kit/call', '/kit/result?id='
else:
    LIST, CALL, RESULT = [(TOOLS if ROOM else '/os') + x for x in ('/tools', '/call', '/result?id=')]
_out = threading.Lock()
# The office is on this machine; a proxy set for the brain must not see this.
_handlers = [urllib.request.ProxyHandler({})]
if urllib.parse.urlsplit(URL).hostname in ('127.0.0.1', 'localhost', '::1'):
    # An office with HTTPS on signs its own certificate, and this call never
    # leaves the machine.
    _handlers.append(urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
_open = urllib.request.build_opener(*_handlers).open


def office(path, body=None, timeout=1000):
    req = urllib.request.Request(
        URL + path, data=None if body is None else json.dumps(body).encode(),
        headers={'Content-Type': 'application/json',
                 'X-API-Key': os.environ.get('CAFRESOHQ_API_KEY', '')})
    try:
        with _open(req, timeout=timeout) as r:
            return json.loads(r.read() or b'{}')
    except urllib.error.HTTPError as e:
        try:
            return {'ok': False, 'error': json.loads(e.read())['error']}
        except (ValueError, KeyError, TypeError):
            return {'ok': False, 'error': f'the office answered {e.code}'}
    except (OSError, ValueError):
        return {'ok': False, 'error': 'the office is not answering'}


def send(msg):
    with _out:
        sys.stdout.write(json.dumps({'jsonrpc': '2.0', **msg}) + '\n')
        sys.stdout.flush()


def call(mid, params):
    token = (params.get('_meta') or {}).get('progressToken')
    asked = {'tool': params.get('name'), 'args': params.get('arguments') or {}}
    if not JOB:
        asked.update(agent=AGENT, look=LOOK, cwd=os.environ.get('CAFRESOHQ_CWD', ''),
                     job=bool(os.environ.get('CAFRESOHQ_HOME_JOB')))
    out = office(CALL, asked)
    n = 0
    while out.get('pending'):
        n += 1
        if token is not None:       # keeps the brain from giving up on the wait
            send({'method': 'notifications/progress', 'params': {
                'progressToken': token, 'progress': n, 'message': 'Waiting for the person to answer'}})
        out = office(RESULT + urllib.parse.quote(out['pending']))
    text = out.get('result') if out.get('ok') else f'Not done: {str(out.get("error")).rstrip(".")}.'
    send({'id': mid, 'result': {'content': [{'type': 'text', 'text': str(text)}],
                                'isError': not out.get('ok') or bool(out.get('failed'))}})


def handle(msg):
    mid, method, params = msg.get('id'), msg.get('method'), msg.get('params') or {}
    if mid is None or method is None:
        return                      # a notification, or an answer to nothing
    if method == 'initialize':
        about = 'The tools for this job.' if JOB else 'Your memory, skills and connectors.' if KIT else \
            office(LIST + '?agent=' + urllib.parse.quote(AGENT), timeout=10).get('about') or 'Tools for this computer.'
        send({'id': mid, 'result': {
            'protocolVersion': params.get('protocolVersion') or '2025-06-18',
            'capabilities': {'tools': {}},
            'serverInfo': {'name': NAME, 'version': '1.0.0'},
            'instructions': about + '\n'
                            'Some tools ask the person first; wait for the answer, and '
                            'if it is no, do not look for another way to do the same thing.'}})
    elif method == 'ping':
        send({'id': mid, 'result': {}})
    elif method == 'tools/list':
        send({'id': mid, 'result': {'tools': office(LIST, timeout=30).get('tools', [])}})
    elif method == 'tools/call':
        threading.Thread(target=call, args=(mid, params), daemon=True).start()
    else:
        send({'id': mid, 'error': {'code': -32601, 'message': 'not supported'}})


def main():
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if isinstance(msg, dict):
            handle(msg)


if __name__ == '__main__':
    main()
