"""The logbook: everything that happened, in a form that shows tampering.

The event bus (cos/bus.py) keeps one line per event in <state>/cos/events/
<day>.jsonl. This file keeps a chain beside them, in <state>/cos/trust/chain/
<day>.chain: for every line, in the order they were written,

    hash = sha256(previous hash + "\\n" + the line, exactly as written)

so a line that is changed, removed or slipped in later no longer fits. The
last hash is the seal. Anyone holding a seal from earlier can tell whether
everything up to that moment is still as it was.

What it does and does not show: it catches any edit by something that does not
also rewrite the chain. Somebody with full access to this computer's disk can
rewrite both, and only a seal kept somewhere else (the export file, a note, a
message to yourself) catches that.
"""
import datetime
import hashlib
import html
import json
import os
import re
import threading
import time

START = '0' * 64


def _hash(prev, line):
    return hashlib.sha256(prev.encode('ascii') + b'\n' + line).hexdigest()


def seal_words(h):
    """A seal a person can copy down: sixteen characters in four groups."""
    h = (h or '')[:16]
    return '-'.join(h[i:i + 4] for i in range(0, len(h), 4))


def _day_of(ms):
    return datetime.datetime.utcfromtimestamp(ms / 1000.0).strftime('%Y-%m-%d')


class Logbook(object):
    def __init__(self, bus, folder):
        self.bus = bus
        self.dir = os.path.join(str(folder), 'chain')
        os.makedirs(self.dir, exist_ok=True)
        self.lock = threading.Lock()
        self.head = START       # the seal: the newest hash
        self.count = 0
        self.at = {}            # day -> (lines chained, bytes of the events file they cover)
        self._watching = False
        self._open_at_start()

    # -- files -----------------------------------------------------------------
    def _events(self, day):
        return os.path.join(self.bus.dir, os.path.basename(day) + '.jsonl')

    def _chain(self, day):
        return os.path.join(self.dir, os.path.basename(day) + '.chain')

    def _chain_days(self):
        return sorted(n[:-6] for n in os.listdir(self.dir) if n.endswith('.chain'))

    def _read_chain(self, day):
        rows = []
        try:
            with open(self._chain(day), encoding='ascii', errors='replace') as f:
                for line in f:
                    parts = line.split()
                    if len(parts) >= 2 and len(parts[0]) == 64:
                        rows.append((parts[0], parts[1]))
        except OSError:
            pass
        return rows

    def _lines(self, day):
        """The complete lines of a day's events, as bytes, without their line ends."""
        try:
            with open(self._events(day), 'rb') as f:
                data = f.read()
        except OSError:
            return None
        end = data.rfind(b'\n') + 1
        return data[:end].split(b'\n')[:-1] if end else []

    def _open_at_start(self):
        with self.lock:
            days = self._chain_days()
            for day in days:
                rows = self._read_chain(day)
                if rows:
                    self.head = rows[-1][0]
                self.count += len(rows)
            if days:
                last = days[-1]
                n = len(self._read_chain(last))
                lines = self._lines(last) or []
                self.at[last] = (n, sum(len(x) + 1 for x in lines[:n]))
        self.sync(flag='s')         # whatever was written while nobody was watching
        self._watching = True

    def on_event(self, ev):
        try:
            self.sync()
        except Exception:
            pass

    def sync(self, flag='l'):
        """Chain every line the bus has written and the chain has not. `flag`
        is kept with each: 'l' seen as it happened, 's' found at start."""
        with self.lock:
            done = self._chain_days()
            first = done[-1] if done else ''
            for day in [d for d in self.bus.days() if d >= first]:
                n, offset = self.at.get(day, (0, 0))
                try:
                    with open(self._events(day), 'rb') as f:
                        f.seek(offset)
                        data = f.read()
                except OSError:
                    continue
                end = data.rfind(b'\n') + 1
                if not end:
                    continue
                out = []
                for line in data[:end].split(b'\n')[:-1]:
                    self.head = _hash(self.head, line)
                    out.append('%s %s\n' % (self.head, flag))
                    n += 1
                try:
                    with open(self._chain(day), 'a', encoding='ascii') as f:
                        f.write(''.join(out))
                except OSError:
                    return
                self.count += len(out)
                self.at[day] = (n, offset + end)

    # -- checking ----------------------------------------------------------------
    def verify(self, seal=''):
        """Read every line again and check it against the chain. → {ok, days,
        problems: [sentences], events, seal, unwatched, sealed}."""
        self.sync()
        problems, days, total, unwatched = [], [], 0, 0
        prev = START
        want = re.sub(r'[^0-9a-f]', '', str(seal or '').lower())
        seal_day = ''
        with self.lock:
            chain_days = self._chain_days()
            newest = chain_days[-1] if chain_days else ''
            for day in sorted(set(chain_days) | set(self.bus.days())):
                rows = self._read_chain(day)
                lines = self._lines(day)
                nice = _nice_day(day)
                state = {'day': day, 'events': len(rows), 'ok': True, 'problem': ''}
                gone = lines is None
                lines = lines or []
                bad = first_bad = 0
                for i, (h, flag) in enumerate(rows):
                    if i < len(lines) and _hash(prev, lines[i]) == h:
                        if len(want) >= 8 and h.startswith(want):
                            seal_day = day
                    elif i < len(lines):
                        bad += 1
                        first_bad = first_bad or i + 1
                    prev = h
                    unwatched += flag == 's'
                short = len(rows) - len(lines)
                many = lambda n: 'entry' if n == 1 else 'entries'      # noqa: E731
                if gone and rows:
                    state['problem'] = 'The record for %s is gone.' % nice
                elif bad:
                    when = _time_of(lines[first_bad - 1])
                    state['problem'] = '%d %s on %s %s changed or removed after %s written (the first is entry %d%s).' % (
                        bad + max(0, short), many(bad + max(0, short)), nice,
                        'was' if bad + max(0, short) == 1 else 'were', 'it was' if bad + max(0, short) == 1 else 'they were',
                        first_bad, ', near ' + when if when else '')
                elif short > 0:
                    state['problem'] = '%d %s missing from the end of %s.' % (short, many(short) + (' is' if short == 1 else ' are'), nice)
                elif short < 0 and day < newest:
                    state['problem'] = '%d %s on %s %s no seal: the seal for that day was removed.' % (
                        -short, many(-short), nice, 'has' if short == -1 else 'have')
                if state['problem']:
                    state['ok'] = False
                    problems.append(state['problem'])
                total += len(rows)
                days.append(state)
            head = self.head
        sealed = None
        if want:
            sealed = bool(seal_day) and all(d['ok'] for d in days if d['day'] <= seal_day)
        return {'ok': not problems, 'days': days[-60:], 'problems': problems, 'events': total,
                'seal': seal_words(head), 'seal_full': head, 'unwatched': unwatched, 'sealed': sealed,
                'checked': time.time()}

    # -- reading -----------------------------------------------------------------
    def search(self, who='', kind='', room='', job='', since=0, until=0, q='', before='', limit=100):
        """Newest first. `kind` is one or more beginnings of a kind, with commas."""
        want = tuple(k.strip() for k in str(kind or '').split(',') if k.strip())
        who, q = str(who or '').casefold(), str(q or '').casefold().split()
        limit = max(1, min(int(limit or 100), 1000))
        out, more = [], False
        for day in reversed(self.bus.days()):
            if until and day > _day_of(until):
                continue
            if since and day < _day_of(since):
                break
            if before and day > _day_of(int(before[:16] or 0)):
                continue
            for e in reversed(self.bus.read_day(day)):
                if not isinstance(e, dict) or not e.get('id'):
                    continue
                if before and e['id'] >= before:
                    continue
                at = e.get('at') or 0
                if (since and at < since) or (until and at > until):
                    continue
                if who and str(e.get('coworker') or '').casefold() != who:
                    continue
                if want and not str(e.get('kind') or '').startswith(want):
                    continue
                if room and e.get('room') != room:
                    continue
                if job and e.get('job') != job:
                    continue
                if q:
                    hay = (str(e.get('text') or '') + ' ' + str(e.get('coworker') or '') + ' '
                           + json.dumps(e.get('data') or {})).casefold()
                    if not all(w in hay for w in q):
                        continue
                if len(out) >= limit:
                    more = True
                    break
                out.append(e)
            if more:
                break
        return out, more

    def facets(self, days=14):
        """Who and which rooms appear lately, for the filters."""
        who, rooms = {}, {}
        for day in self.bus.days()[-days:]:
            for e in self.bus.read_day(day):
                if not isinstance(e, dict):
                    continue
                if e.get('coworker'):
                    who[e['coworker']] = who.get(e['coworker'], 0) + 1
                if e.get('room'):
                    r = rooms.setdefault(e['room'], {'id': e['room'], 'name': '', 'at': e.get('at') or 0, 'coworker': ''})
                    r['coworker'] = r['coworker'] or e.get('coworker') or ''
                    name = (e.get('data') or {}).get('room_name') or (e.get('data') or {}).get('name')
                    if name and e.get('kind', '').startswith('room.'):
                        r['name'] = str(name)[:60]
        return sorted(who, key=lambda n: -who[n]), sorted(rooms.values(), key=lambda r: -r['at'])

    # -- handing it to someone -----------------------------------------------------
    def export(self, entries, fmt, filters, office=''):
        """→ (file name, content type, text). `entries` newest first."""
        check = self.verify()
        made = datetime.datetime.now().astimezone()
        stamp = made.strftime('%Y-%m-%d')
        entries = list(reversed(entries))
        span = ''
        if entries:
            span = '%s to %s' % (_stamp(entries[0].get('at')), _stamp(entries[-1].get('at')))
        if fmt == 'json':
            hashes = self._hashes({e['id'] for e in entries})
            doc = {'what': 'CafresoHQ logbook', 'made': made.isoformat(timespec='seconds'), 'covers': span,
                   'filters': filters, 'entries_in_this_file': len(entries),
                   'check': {'ok': check['ok'], 'problems': check['problems'], 'entries_checked': check['events']},
                   'seal': check['seal_full'],
                   'how_to_check': 'Each entry has the line as it was written, its hash and the hash before it. '
                                   'hash = sha256(previous hash + newline + line). The seal is the newest hash in '
                                   'the office when this file was made.',
                   'entries': [dict(event=e, **hashes.get(e['id'], {})) for e in entries]}
            return 'cafresohq-logbook-%s.json' % stamp, 'application/json', json.dumps(doc, indent=1)
        esc = html.escape
        rows, day = [], ''
        for e in entries:
            d = _stamp(e.get('at'))[:10]
            if d != day:
                day = d
                rows.append('<tr class="day"><td colspan="3">%s</td></tr>' % esc(_nice_day(d)))
            rows.append('<tr><td>%s</td><td>%s</td><td>%s</td></tr>' % (
                esc(_stamp(e.get('at'))[11:16]), esc(str(e.get('coworker') or '')), esc(str(e.get('text') or ''))))
        said = ', '.join('%s: %s' % (k, v) for k, v in sorted(filters.items()) if v) or 'everything'
        verdict = ('Checked when this page was made: all %d entries in the office are as they were written.' % check['events']
                   if check['ok'] else 'Checked when this page was made, and something was wrong: ' + ' '.join(check['problems']))
        page = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>CafresoHQ logbook</title><style>'
                'body{font:15px/1.5 system-ui,sans-serif;color:#1d1b18;background:#fbfaf7;max-width:860px;margin:40px auto;padding:0 20px}'
                'h1{font-size:22px;margin:0 0 4px}p{margin:4px 0;color:#57524a}table{border-collapse:collapse;width:100%%;margin-top:20px}'
                'td{padding:6px 10px 6px 0;vertical-align:top;border-top:1px solid #e3ded4}td:first-child{white-space:nowrap;color:#8b857a;width:52px}'
                'td:nth-child(2){white-space:nowrap;font-weight:600;width:90px}tr.day td{border:0;padding-top:22px;font-weight:700;color:#1d1b18}'
                'code{font:13px ui-monospace,monospace}.bad{color:#c0362c}'
                '</style></head><body><h1>CafresoHQ logbook</h1>'
                '<p>Made %s%s. Shows: %s. %d entries%s.</p><p class="%s">%s</p><p>Seal: <code>%s</code></p>'
                '<table>%s</table></body></html>') % (
            esc(made.strftime('%d %B %Y, %H:%M')), esc(' for ' + office if office else ''), esc(said), len(entries),
            esc(', ' + span if span else ''), '' if check['ok'] else 'bad', esc(verdict), esc(check['seal']), ''.join(rows))
        return 'cafresohq-logbook-%s.html' % stamp, 'text/html', page

    def _hashes(self, ids):
        out = {}
        days = sorted({_day_of(int(i[:16])) for i in ids if i[:16].isdigit()})
        with self.lock:
            for day in days:
                rows, lines = self._read_chain(day), self._lines(day) or []
                before = self._last_before(day)
                for i, line in enumerate(lines[:len(rows)]):
                    try:
                        eid = json.loads(line).get('id')
                    except (ValueError, AttributeError):
                        eid = None
                    if eid in ids:
                        out[eid] = {'line': line.decode('utf-8', 'replace'), 'hash': rows[i][0],
                                    'previous_hash': rows[i - 1][0] if i else before}
        return out

    def _last_before(self, day):
        prev = [d for d in self._chain_days() if d < day]
        for d in reversed(prev):
            rows = self._read_chain(d)
            if rows:
                return rows[-1][0]
        return START


def _nice_day(day):
    try:
        d = datetime.datetime.strptime(day, '%Y-%m-%d')
        return '%d %s %d' % (d.day, d.strftime('%B'), d.year)
    except ValueError:
        return day


def _stamp(ms):
    try:
        return datetime.datetime.fromtimestamp((ms or 0) / 1000.0).strftime('%Y-%m-%d %H:%M')
    except (OverflowError, OSError, ValueError):
        return ''


def _time_of(line):
    try:
        return _stamp(json.loads(line).get('at'))[11:16]
    except (ValueError, AttributeError):
        return ''
