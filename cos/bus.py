"""The event bus: one list of everything that happened in the office.

Every piece tells the bus. The shell shows it live, the phone gets what needs
the person, and the file it is kept in is the audit trail: one JSON object per
line in <state>/cos/events/<day>.jsonl, only ever added to.

An event:
    id        sortable, unique ("0001734999999123-000001")
    at        milliseconds since 1970
    kind      "<piece>.<what happened>", e.g. "room.made", "door.asked"
    text      one plain sentence a person can read, with no ids in it
    coworker  the coworker's name, when one did it
    job       the job's id, when it belongs to one
    room      the room's id, when it happened in one
    data      anything else, small (under 4 KB). Never a key, token or password.
"""
import collections
import datetime
import json
import os
import threading
import time

KEEP_IN_MEMORY = 2000
MAX_DATA = 4096
_SECRET_NAMES = ('key', 'token', 'secret', 'password', 'passphrase', 'seed', 'mnemonic', 'authorization', 'cookie')


def scrub(value, depth=0):
    """Take out anything that looks like a credential before it is kept."""
    if depth > 6:
        return None
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            name = str(k).lower()
            out[str(k)] = '(not kept)' if any(s in name for s in _SECRET_NAMES) else scrub(v, depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [scrub(v, depth + 1) for v in value[:200]]
    if isinstance(value, str):
        return value if len(value) <= 2000 else value[:2000] + '…'
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:200]


class Bus(object):
    def __init__(self, state_dir):
        self.dir = os.path.join(str(state_dir), 'events')
        os.makedirs(self.dir, exist_ok=True)
        self.lock = threading.Condition()
        self.recent_events = collections.deque(maxlen=KEEP_IN_MEMORY)
        self.listeners = []
        self._n = 0
        self._last_ms = 0
        self._load_today()

    def _file(self, ms):
        day = datetime.datetime.utcfromtimestamp(ms / 1000.0).strftime('%Y-%m-%d')
        return os.path.join(self.dir, day + '.jsonl')

    def _load_today(self):
        try:
            with open(self._file(int(time.time() * 1000)), encoding='utf-8') as f:
                for line in f.readlines()[-KEEP_IN_MEMORY:]:
                    try:
                        self.recent_events.append(json.loads(line))
                    except ValueError:
                        pass
        except OSError:
            pass

    def emit(self, kind, text='', coworker='', job='', room='', **data):
        data = scrub(data)
        if len(json.dumps(data)) > MAX_DATA:
            data = {'note': 'too long to keep'}
        with self.lock:
            ms = max(int(time.time() * 1000), self._last_ms)
            self._n = self._n + 1 if ms == self._last_ms else 1
            self._last_ms = ms
            ev = {'id': '%016d-%06d' % (ms, self._n), 'at': ms, 'kind': str(kind), 'text': str(text)[:400],
                  'coworker': str(coworker or ''), 'job': str(job or ''), 'room': str(room or ''), 'data': data}
            try:
                with open(self._file(ms), 'a', encoding='utf-8') as f:
                    f.write(json.dumps(ev) + '\n')
            except OSError:
                pass
            self.recent_events.append(ev)
            listeners = list(self.listeners)
            self.lock.notify_all()
        for fn in listeners:
            try:
                fn(ev)
            except Exception:
                pass
        return ev

    def on(self, fn):
        """Call fn(event) for every new event, on the emitting thread. Be quick."""
        self.listeners.append(fn)

    def recent(self, after='', kinds='', limit=200):
        want = tuple(k for k in str(kinds).split(',') if k)
        with self.lock:
            evs = [e for e in self.recent_events if e['id'] > after
                   and (not want or e['kind'].startswith(want))]
        return evs[-max(1, min(int(limit), KEEP_IN_MEMORY)):]

    def follow(self, after=''):
        """New events for ever, starting now (or after the id given); None
        every 15 seconds as a keep-alive."""
        with self.lock:
            last = after or (self.recent_events[-1]['id'] if self.recent_events else '')
        return self._follow(last)

    def _follow(self, last):
        while True:
            with self.lock:
                fresh = [e for e in self.recent_events if e['id'] > last]
                if not fresh:
                    self.lock.wait(15)
                    fresh = [e for e in self.recent_events if e['id'] > last]
            if not fresh:
                yield None
                continue
            for e in fresh:
                last = e['id']
                yield e

    def days(self):
        return sorted(n[:-6] for n in os.listdir(self.dir) if n.endswith('.jsonl'))

    def read_day(self, day):
        out = []
        try:
            with open(os.path.join(self.dir, os.path.basename(day) + '.jsonl'), encoding='utf-8') as f:
                for line in f:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
        except OSError:
            pass
        return out
