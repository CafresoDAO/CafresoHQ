"""The office, as a watch sees it: one small creature per coworker.

A watch cannot poll three lists and work out who needs what. This turns the
roster, the jobs and the waiting approvals into one short answer: for each
coworker, a mood and one line saying why. Every mood comes from something that
really happened; nothing here is invented to look lively.

Moods, first match wins:
  needs_you  something of theirs is waiting for the boss's yes or no
  working    a job of theirs is running now
  upset      their last job ended badly in the last day
  happy      their last job finished well in the last hour
  resting    they have worked in the last day
  asleep     nothing in the last day, or never

Each coworker also has a room number (`unit`) and a `place` in the building,
and the answer says what the team filed in the Library today.
"""

import re

HOUR = 3600
DAY = 24 * HOUR
LINE_MAX = 90
ASK_MAX = 400
LOOKS = ('cafresohq', 'rose', 'teal', 'sun', 'leaf', 'sky', 'mint', 'blush', 'lavender', 'marketplace')
BAD = ('error', 'interrupted', 'out_of_turns')
WHY_BAD = {
    'error': 'Hit a snag',
    'interrupted': 'Was cut off by a restart',
    'out_of_turns': 'Ran out of turns',
}


def _line(text, most=LINE_MAX):
    text = ' '.join(str(text or '').split())
    return text if len(text) <= most else text[:most - 1].rstrip() + '…'


def _plain(text):
    return re.sub('[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]', lambda m: '\\u%04x' % ord(m.group()), str(text))


def _asking(ask):
    """What a yes would allow. A job on Home names only the file or the command,
    and "index.html" alone does not say what would happen to it. A command is
    given in full, or says that it goes on: nobody should say yes to half of one."""
    tool, said = str(ask.get('tool') or ''), ask.get('summary') or ''
    if tool == 'run_command':
        given = ask.get('input')
        command = str((given.get('command') if isinstance(given, dict) else '') or said).strip()
        # A new line starts another command, and a character that reorders text
        # can make one look like another. Both are shown, never swallowed.
        command = _line(re.sub(r'\s*\n\s*', ' ⏎ ', _plain(command)), 100000)
        if len(command) > ASK_MAX:
            return 'Run: ' + command[:ASK_MAX].rstrip() + '… (this command goes on: read all of it on the computer)'
        return 'Run: ' + command
    said = _plain(said)
    if tool in ('write_file', 'edit_file'):
        return _line('%s %s' % ('Write' if tool == 'write_file' else 'Change', said), ASK_MAX)
    return _line(said or tool or 'Wants to do something', ASK_MAX)


def _secs(t):
    """Run times are in milliseconds, approvals in seconds. Compare in seconds."""
    t = float(t or 0)
    return t / 1000.0 if t > 1e11 else t


def _same(a, b):
    return bool(a) and str(a).strip().lower() == str(b).strip().lower()


def creature(agent, runs, approvals, now):
    aid = str(agent.get('id') or '')
    name = str(agent.get('name') or 'Coworker')
    mine = [r for r in runs if _same(r.get('agentId'), aid) or (not r.get('agentId') and not aid)]
    mine.sort(key=lambda r: _secs(r.get('startedAt')), reverse=True)
    asks = [a for a in approvals if _same(a.get('agent'), name) or _same(a.get('agent'), aid)]
    if not aid:
        # The office itself answers for asks nobody on the roster owns.
        asks = [a for a in approvals if a.get('_unowned')]
    running = [r for r in mine if r.get('status') == 'running']
    last = next((r for r in mine if r.get('status') != 'running'), None)
    today = [r for r in mine if _secs(r.get('startedAt')) > now - DAY]
    out = {
        'id': aid,
        'name': name,
        'role': _line(agent.get('role') or agent.get('title') or ''),
        # Which pixel character they are on the desktop, so they look the same everywhere.
        'color': str(agent.get('color') or '') if str(agent.get('color') or '') in LOOKS else '',
        'jobsToday': len(today),
        'runId': '',
        'asks': [{
            'id': str(a.get('id') or ''),
            'tool': str(a.get('tool') or ''),
            'summary': _asking(a),
        } for a in asks][:5],
    }
    if asks:
        out['mood'] = 'needs_you'
        out['line'] = 'Needs your yes: ' + out['asks'][0]['summary']
    elif running:
        out['mood'] = 'working'
        out['runId'] = running[0].get('id') or ''
        out['line'] = 'Working on: ' + (running[0].get('prompt') or 'a job')
    elif last and last.get('status') in BAD and _secs(last.get('finishedAt')) > now - DAY:
        out['mood'] = 'upset'
        out['runId'] = last.get('id') or ''
        out['line'] = WHY_BAD[last['status']] + (': ' + last['error'] if last.get('error') else '')
    elif last and last.get('status') == 'done' and _secs(last.get('finishedAt')) > now - HOUR:
        out['mood'] = 'happy'
        out['runId'] = last.get('id') or ''
        out['line'] = 'Finished: ' + (last.get('summary') or last.get('prompt') or 'a job')
    elif today:
        out['mood'] = 'resting'
        out['line'] = 'Resting after %d job%s today' % (len(today), '' if len(today) == 1 else 's')
    else:
        out['mood'] = 'asleep'
        out['line'] = 'Asleep. Nothing asked today'
    out['line'] = _line(out['line'])
    # Where they are in the building, as on the desktop: someone waiting on the
    # boss goes up to the penthouse, someone between jobs is at the water cooler
    # in the lobby, everyone else is in their own room.
    out['place'] = {'needs_you': 'penthouse', 'resting': 'lobby'}.get(out['mood'], 'room')
    return out


def creatures(roster, runs, approvals, now):
    """roster: the office's agents list. runs: run summaries (runs.summarize).
    approvals: the pending external approvals. now: seconds."""
    roster = [a for a in (roster or []) if isinstance(a, dict)]
    runs = [r for r in (runs or []) if isinstance(r, dict)]
    approvals = [dict(a) for a in (approvals or []) if isinstance(a, dict)]
    for a in approvals:
        a['_unowned'] = not any(_same(a.get('agent'), x.get('name')) or _same(a.get('agent'), x.get('id'))
                                for x in roster)
    out = []
    for unit, a in enumerate(roster):
        c = creature(a, runs, approvals, now)
        c['unit'] = unit + 1          # their room number: roster order, so it never moves
        out.append(c)
    unowned_runs = [r for r in runs if not r.get('agentId')]
    if not roster or unowned_runs or any(a['_unowned'] for a in approvals):
        c = creature({'id': '', 'name': 'The office', 'role': 'Jobs with no coworker named'},
                     runs, approvals, now)
        c['unit'] = 0
        out.append(c)
    order = {'needs_you': 0, 'working': 1, 'upset': 2, 'happy': 3, 'resting': 4, 'asleep': 5}
    out.sort(key=lambda c: order[c['mood']])
    filed = [w for r in runs for w in (r.get('writes') or [])
             if isinstance(w, dict) and _secs(w.get('at')) > now - DAY]
    filed.sort(key=lambda w: _secs(w.get('at')))
    return {
        'at': int(now),
        'creatures': out,
        # The Library floor: what the team filed today.
        'library': {'filedToday': len(filed), 'last': _line(filed[-1].get('path') or '') if filed else ''},
        'waiting': sum(len(c['asks']) for c in out),
        'working': sum(1 for c in out if c['mood'] == 'working'),
    }
