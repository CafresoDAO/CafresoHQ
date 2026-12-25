#!/usr/bin/env python3
"""A watch sees how each coworker is doing.

A watch gets one short answer from the office, GET /wrist: a creature per
coworker with a mood and one line saying why. Every mood has to come from
something that really happened.

This suite pins:
  · the moods alone: waiting on the boss beats working, working beats an old
    failure, a failure fades after a day, a finished job is only "happy" for an
    hour, and a coworker with nothing today is asleep;
  · asks and jobs that name nobody on the roster are not dropped: the office
    itself shows up to carry them;
  · the real thing: a real serve.py. A coworker is asleep, then working while a
    job runs, then happy; an approval turns its owner to needs_you and the
    watch's yes clears it;
  · the door: /wrist is behind the office key when one is set.
"""
import http.server
import importlib.util
import json
import pathlib
import sys
import tempfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import wrist  # noqa: E402

_spec = importlib.util.spec_from_file_location('runs_test', str(ROOT / 'scripts' / 'test_a_job_outlives_the_tab_that_started_it.py'))
T = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(T)
check, call, Brain = T.check, T.call, T.Brain

NOW = 1_800_000_000
ROSTER = [{'id': 'a1', 'name': 'Vera', 'role': 'Researcher'}, {'id': 'a2', 'name': 'Kip'}]


def run(agent, status, started_ago, finished_ago=None, **more):
    r = {'id': 'run_' + agent + str(started_ago), 'agentId': agent, 'prompt': 'Read the brief', 'status': status,
         'startedAt': NOW - started_ago, 'finishedAt': None if finished_ago is None else NOW - finished_ago,
         'summary': '', 'error': ''}
    r.update(more)
    return r


def mood(runs, asks=(), who='Vera', roster=ROSTER):
    out = wrist.creatures(roster, list(runs), list(asks), NOW)
    return next(c for c in out['creatures'] if c['name'] == who)


def moods_suite():
    print('the moods')
    c = mood([])
    check('nothing today is asleep', c['mood'] == 'asleep', c)
    c = mood([run('a1', 'running', 30)])
    check('a running job is working', c['mood'] == 'working' and c['runId'] and 'Read the brief' in c['line'], c)
    c = mood([run('a1', 'running', 30)], [{'id': 'ce_1', 'agent': 'Vera', 'tool': 'Bash', 'summary': 'Run the tests'}])
    check('waiting on the boss beats working', c['mood'] == 'needs_you' and c['asks'][0]['id'] == 'ce_1'
          and 'Run the tests' in c['line'], c)
    c = mood([run('a1', 'done', 600, 500, summary='Launch is Friday')])
    check('a job finished this hour is happy', c['mood'] == 'happy' and 'Launch is Friday' in c['line'], c)
    c = mood([run('a1', 'done', 3 * 3600, 3 * 3600 - 60)])
    check('after an hour it is resting', c['mood'] == 'resting' and c['jobsToday'] == 1, c)
    c = mood([run('a1', 'error', 7200, 7100, error='The AI did not answer')])
    check('a failure today is upset, with the reason', c['mood'] == 'upset' and 'did not answer' in c['line'], c)
    c = mood([run('a1', 'error', 7200, 7100), run('a1', 'running', 20)])
    check('working beats an old failure', c['mood'] == 'working', c)
    c = mood([run('a1', 'error', 30 * 3600, 30 * 3600 - 60)])
    check('a failure fades after a day', c['mood'] == 'asleep', c)
    c = mood([run('a1', 'interrupted', 300, 200)])
    check('a restart is said in plain words', c['mood'] == 'upset' and 'restart' in c['line'], c)
    c = mood([run('a1', 'running', 30)], who='Kip')
    check('one coworker\'s job is not another\'s', c['mood'] == 'asleep', c)
    long = mood([run('a1', 'running', 5, prompt='word ' * 200)])
    check('the line fits a watch', len(long['line']) <= wrist.LINE_MAX, len(long['line']))

    ms = dict(run('a1', 'done', 0), startedAt=(NOW - 3 * 3600) * 1000, finishedAt=(NOW - 3 * 3600 + 60) * 1000)
    c = mood([ms])
    check('run times in milliseconds are read as times, not as the far future', c['mood'] == 'resting', c)
    ms = dict(run('a1', 'done', 0), startedAt=(NOW - 30 * 3600) * 1000, finishedAt=(NOW - 30 * 3600 + 60) * 1000)
    check('...so yesterday\'s job is yesterday\'s', mood([ms])['mood'] == 'asleep')

    print('the building')
    out = wrist.creatures(ROSTER, [run('a2', 'done', 3 * 3600, 3 * 3600 - 60)],
                          [{'id': 'ce_1', 'agent': 'Vera', 'tool': 'Bash', 'summary': 'x'}], NOW)
    by = {c['name']: c for c in out['creatures']}
    check('rooms are numbered in roster order, whatever the mood', by['Vera']['unit'] == 1 and by['Kip']['unit'] == 2, by)
    check('whoever needs the boss is up in the penthouse', by['Vera']['place'] == 'penthouse', by['Vera'])
    check('whoever is between jobs is in the lobby', by['Kip']['place'] == 'lobby', by['Kip'])
    look = wrist.creatures([{'id': 'a1', 'name': 'Vera', 'color': 'teal'}, {'id': 'a2', 'name': 'Kip', 'color': '../../etc'}], [], [], NOW)
    check('they keep the character they have on the desktop, and only a real one',
          [c['color'] for c in sorted(look['creatures'], key=lambda c: c['unit'])] == ['teal', ''], look)
    check('everyone else is in their room', mood([run('a1', 'running', 5)])['place'] == 'room'
          and mood([])['place'] == 'room')
    wrote = dict(run('a1', 'done', 600, 500), writes=[{'name': 'VAULT_NEW', 'path': 'Notes/launch.md', 'at': (NOW - 550) * 1000}])
    old = dict(run('a2', 'done', 40 * 3600, 40 * 3600 - 60), writes=[{'name': 'VAULT_NEW', 'path': 'Notes/old.md', 'at': (NOW - 40 * 3600) * 1000}])
    out = wrist.creatures(ROSTER, [wrote, old], [], NOW)
    check('the Library counts what was filed today, and only today',
          out['library'] == {'filedToday': 1, 'last': 'Notes/launch.md'}, out['library'])
    check('an empty Library says so', wrist.creatures(ROSTER, [], [], NOW)['library'] == {'filedToday': 0, 'last': ''})

    print('nobody is dropped')
    out = wrist.creatures(ROSTER, [run('', 'running', 10)], [{'id': 'ce_9', 'agent': 'claude-code', 'tool': 'Bash', 'summary': 'x'}], NOW)
    office = [c for c in out['creatures'] if c['name'] == 'The office']
    check('an ask from nobody on the roster still shows', len(office) == 1 and office[0]['mood'] == 'needs_you'
          and office[0]['asks'][0]['id'] == 'ce_9', out)
    check('the counts add up', out['waiting'] == 1 and out['working'] == 0, out)
    check('whoever needs the boss comes first', out['creatures'][0]['name'] == 'The office', out)

    def asks(tool, summary, **given):
        out = wrist.creatures(ROSTER, [], [{'id': 'ce_9', 'agent': 'Ollama', 'tool': tool, 'summary': summary, 'input': given}], NOW)
        return out['creatures'][0]['asks'][0]['summary']
    check('an ask says what would happen to the file, not only its name',
          [asks('write_file', 'index.html'), asks('edit_file', 'app.py')] == ['Write index.html', 'Change app.py'], asks('write_file', 'index.html'))
    long = 'npm test -- ' + 'x' * 200
    check('a command is given whole, past the length of a line', asks('run_command', long[:90], command=long) == 'Run: ' + long)
    check('one too long for the card says that it goes on',
          'goes on' in asks('run_command', 'y' * 300, command='y' * 900))
    check('a second line of a command cannot hide, nor can reordered letters',
          asks('run_command', 'ls', command='ls\nrm -rf x\u202e') == 'Run: ls ⏎ rm -rf x\\u202e', asks('run_command', 'ls', command='ls\nrm -rf x\u202e'))
    out = wrist.creatures([], [], [], NOW)
    check('an empty office is not an empty watch', len(out['creatures']) == 1 and out['creatures'][0]['mood'] == 'asleep', out)
    out = wrist.creatures(ROSTER, [], [], NOW)
    check('with a roster and nothing unowned, the office stays out of it', len(out['creatures']) == 2, out)
    out = wrist.creatures('nonsense', [None, 3], [None], NOW)
    check('a broken roster does not break the watch', len(out['creatures']) == 1, out)


def server_suite():
    print('a real office')
    brain = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Brain)
    threading.Thread(target=brain.serve_forever, daemon=True).start()
    tmp = pathlib.Path(tempfile.mkdtemp(prefix='wrist-office-'))
    for d in ('vault', 'hq', 'hq/memory', 'work'):
        (tmp / d).mkdir(parents=True, exist_ok=True)
    (tmp / 'hq' / 'memory' / 'agents.json').write_text(json.dumps([
        {'id': 'a1', 'name': 'Vera', 'tools': ['vault']}, {'id': 'a2', 'name': 'Kip', 'tools': ['web']}]))
    srv, base, up = T.start_server(tmp, brain.server_address[1])

    def who(name):
        code, body = call(base, '/wrist')
        return next((c for c in body.get('creatures', []) if c['name'] == name), {}), body
    try:
        check('the office came up', up)
        if not up:
            return
        vera, body = who('Vera')
        check('before anything is asked, Vera is asleep', vera.get('mood') == 'asleep' and len(body['creatures']) == 2, body)
        Brain.script[:] = ['The launch is on Friday.']
        Brain.delay[:] = [2.5]
        code, started = call(base, '/runs', {'prompt': 'When is the launch?', 'agentId': 'a1', 'agentName': 'Vera'})
        check('a job starts', code == 202, started)
        time.sleep(0.6)
        vera, body = who('Vera')
        check('while it runs, Vera is working', vera.get('mood') == 'working' and vera.get('runId') == started.get('id')
              and body.get('working') == 1, body)
        kip, _ = who('Kip')
        check('and Kip is still asleep', kip.get('mood') == 'asleep', kip)
        T.wait_done(lambda rid: call(base, '/runs/' + rid)[1], started['id'])
        vera, body = who('Vera')
        check('the real office gives rooms and places', vera.get('unit') == 1 and vera.get('place') == 'room'
              and 'library' in body, body)
        check('when it finishes, Vera is happy and says what she found',
              vera.get('mood') == 'happy' and 'Friday' in vera.get('line', ''), vera)
        code, ask = call(base, '/approvals/external', {'tool': 'Bash', 'agent': 'Kip', 'summary': 'Run the tests'})
        kip, body = who('Kip')
        check('an ask turns its owner to needs_you', kip.get('mood') == 'needs_you' and body.get('waiting') == 1
              and kip['asks'][0]['id'] == ask.get('id'), body)
        check('and he comes first', body['creatures'][0]['name'] == 'Kip', body)
        code, _ = call(base, '/approvals/external/decide', {'id': ask.get('id'), 'decision': 'allow'})
        kip, body = who('Kip')
        check('the watch\'s yes clears it', code == 200 and kip.get('mood') == 'asleep' and body.get('waiting') == 0, body)
    finally:
        srv.terminate()
        brain.shutdown()

    print('the door')
    brain = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Brain)
    threading.Thread(target=brain.serve_forever, daemon=True).start()
    tmp = pathlib.Path(tempfile.mkdtemp(prefix='wrist-keyed-'))
    for d in ('vault', 'hq', 'hq/memory', 'work'):
        (tmp / d).mkdir(parents=True, exist_ok=True)
    srv, base, up = T.start_server(tmp, brain.server_address[1], key='test-key-for-this-suite-only')
    try:
        check('the keyed office came up', up)
        if up:
            check('without the key, the watch is refused', call(base, '/wrist')[0] == 401)
            code, body = call(base, '/wrist', key='test-key-for-this-suite-only')
            check('with the key it answers', code == 200 and 'creatures' in body, body)
    finally:
        srv.terminate()
        brain.shutdown()


def main():
    moods_suite()
    server_suite()
    if T.FAILS:
        print('\n%d FAILED — %s' % (len(T.FAILS), '; '.join(T.FAILS)))
        sys.exit(1)
    print('\nall checks passed')


if __name__ == '__main__':
    main()
