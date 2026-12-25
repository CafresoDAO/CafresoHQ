"""Watch: see any coworker working, take the wheel, hand it back.

Two ways to watch a room, picked for you:

    the feed     every room has one: what the coworker ran, what came back,
                 the files it touched, what it said. Built from the event bus
                 and from what the old office records, kept per room.
    the screen   when the room has a display, the office carries it to the
                 page (cos/watch_screen.py). Watching is watch-only here, in
                 the office: a watcher's keys and pointer are dropped before
                 anything reaches the room.

Taking over pauses the coworker, makes one page the driver, and from then on
that page's keys and pointer reach the room. Handing back starts the coworker
again, with a note of what the person did if they wrote one. One driver at a
time. If the driver's page closes, the room stays paused until the person
hands it back: nothing here ever starts a coworker again by itself.

These routes are the person's. Nothing a room's screen software says (who
"holds the wheel" there) is ever taken as permission to pause or resume.

Recordings: a job in a room with a screen is filmed as it runs and squeezed to
half a minute; a room without one keeps a replay of its feed. Both live in
kernel.folder('watch')/<room>/ and go when the room is thrown away.

Standard library only.
"""
import collections
import json
import os
import re
import shutil
import threading
import time
import uuid

import cos
from . import watch_record as _record
from . import watch_screen as _screen

FEED_KEEP = 1500            # lines kept per room in memory
STREAM_KEEP = 4000          # lines the live stream can catch up on
FEED_FILE_MAX = 4 << 20
FILM_AT_ONCE = 2            # jobs filmed at the same time
FILM_FIT = 30               # a job's film plays for at most this long
FILM_LONGEST = 2 * 3600
_ROOM = re.compile(r'^[A-Za-z0-9_\-]{1,64}$')
_VIEWER = re.compile(r'^[a-z0-9]{6,40}$')
_REC = re.compile(r'^rec_[0-9a-f]{12}$')
_BY_KERNEL = {}


def _of(kernel):
    return _BY_KERNEL.get(id(kernel))


def _lines(text, most=40):
    out = [l.rstrip() for l in str(text or '').replace('\r\n', '\n').split('\n')]
    out = [l for l in out if l.strip()]
    if len(out) > most:
        out = out[:most // 2] + ['… %d more lines …' % (len(out) - most)] + out[-(most // 2 - 1):]
    return [l[:400] for l in out]


class Watch(object):
    def __init__(self, kernel):
        self.k = kernel
        self.dir = str(kernel.folder('watch'))
        self.cond = threading.Condition(threading.RLock())
        self.n = 0
        self.stream = collections.deque(maxlen=STREAM_KEEP)
        self.feeds = {}             # room -> deque of lines
        self.jobs = {}              # room -> {job, coworker, title, at}
        self.room_of = {}           # job -> room
        self.stepped = set()        # jobs the runtime tells us about itself
        self.driving = {}           # room -> {viewer, by, since, away, gone_at}
        self.relays = {}            # room -> [relay]
        self.present = collections.Counter()    # viewer -> open connections
        self.watched = {}           # room -> time the last page left, or 0 while watched
        self.films = {}             # room -> Film of the job running there
        self.screens_seen = {}      # room -> (when asked, whether it has a screen)
        self.dropped = collections.Counter()    # room -> input messages refused
        self.seen_views = None
        self.run_at = {}            # job -> last run event read from the old office
        self.stop = threading.Event()
        self._load()

    # -- the rooms piece, which may not be there ---------------------------------
    def _rooms(self):
        return self.k.piece('rooms')

    def room(self, room_id):
        fn = getattr(self._rooms(), 'get', None)
        try:
            return fn(self.k, room_id) if fn else None
        except Exception:
            return None

    def all_rooms(self):
        fn = getattr(self._rooms(), 'all', None)
        try:
            return list(fn(self.k) or []) if fn else []
        except Exception:
            return []

    def screen(self, room_id):
        fn = getattr(self._rooms(), 'screen', None)
        try:
            s = fn(self.k, room_id) if fn else None
        except Exception:
            s = None
        return s if isinstance(s, dict) and s.get('kind') in ('vnc', 'obsidian', 'obsidian-screen') else None

    def has_screen(self, room, opened=False):
        """Whether to show a screen for this room, for the wall and the focused
        view. Asking the rooms piece for a screen starts one (and wakes the
        room), so a list never asks for a room that is asleep, kept or quiet:
        only for one that is working or being driven, or (opened=True) one the
        person opened and that is awake. The answer is remembered for a few
        seconds so a wall of rooms does not ask over and over."""
        rid = room.get('id')
        if room.get('screen') is True:
            return True
        state = room.get('state') or 'ready'
        busy = state == 'working' or rid in self.driving or rid in self.films
        if not (busy or (opened and state == 'ready')):
            return False
        now = time.time()
        had = self.screens_seen.get(rid)
        if had and now - had[0] < 20:
            return had[1]
        yes = self.screen(rid) is not None
        self.screens_seen[rid] = (now, yes)
        return yes

    def need(self, room_id):
        room = self.room(room_id) if _ROOM.match(room_id or '') else None
        if not room or room.get('state') == 'thrown_away':
            raise cos.Problem('That room has gone.', 404)
        return room

    @staticmethod
    def who(room):
        return (room or {}).get('coworker') or 'The coworker'

    @staticmethod
    def whose(room):
        name = (room or {}).get('coworker')
        return ('%s’s room' % name) if name else ((room or {}).get('name') or 'that room')

    # -- kept on disk ----------------------------------------------------------------
    def _folder(self, room_id, make=True):
        d = os.path.join(self.dir, room_id)
        if make:
            os.makedirs(d, exist_ok=True)
        return d

    def _load(self):
        try:
            with open(os.path.join(self.dir, 'driving.json'), encoding='utf-8') as f:
                kept = json.load(f)
            for room, d in kept.items():
                if _ROOM.match(room) and isinstance(d, dict):
                    # Whoever was driving when the office stopped is not here now.
                    self.driving[room] = dict(d, away=True, gone_at=0)
        except (OSError, ValueError, AttributeError):
            pass

    def _save(self):
        try:
            tmp = os.path.join(self.dir, 'driving.json.new')
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump({r: {k: d.get(k) for k in ('viewer', 'by', 'since')} for r, d in self.driving.items()}, f)
            os.replace(tmp, os.path.join(self.dir, 'driving.json'))
        except OSError:
            pass

    def recordings(self, room_id=''):
        out = []
        try:
            rooms = [room_id] if room_id else sorted(os.listdir(self.dir))
        except OSError:
            rooms = []
        for r in rooms:
            try:
                with open(os.path.join(self.dir, r, 'recordings.json'), encoding='utf-8') as f:
                    out += [x for x in json.load(f) if isinstance(x, dict) and _REC.match(str(x.get('id')))]
            except (OSError, ValueError):
                pass
        return sorted(out, key=lambda x: x.get('at', 0), reverse=True)

    def _keep_recording(self, rec):
        with self.cond:
            path = os.path.join(self._folder(rec['room']), 'recordings.json')
            have = [r for r in self.recordings(rec['room']) if r['id'] != rec['id']] + [rec]
            with open(path + '.new', 'w', encoding='utf-8') as f:
                json.dump(have, f)
            os.replace(path + '.new', path)

    def recording(self, rec_id):
        if not _REC.match(rec_id or ''):
            raise cos.Problem('That recording has gone.', 404)
        for r in self.recordings():
            if r['id'] == rec_id:
                return r
        raise cos.Problem('That recording has gone.', 404)

    @staticmethod
    def shown(rec):
        out = {k: v for k, v in rec.items() if k != 'file'}
        out['type'] = _record.mime(rec.get('file', '')) if rec.get('kind') == 'video' else ''
        return out

    # -- the feed ----------------------------------------------------------------------
    def say(self, room_id, text, kind='note', coworker='', job='', at=None):
        text = str(text or '').rstrip()
        if not text or not _ROOM.match(room_id or ''):
            return None
        with self.cond:
            self.n = max(self.n + 1, int(time.time() * 1000000))      # goes up for ever, across restarts too
            at = int(at or time.time() * 1000)
            line = {'id': '%020d' % self.n, 'at': at, 'room': room_id, 'kind': kind,
                    'text': text[:2000], 'coworker': str(coworker or '')}
            feed = self.feeds.setdefault(room_id, collections.deque(maxlen=FEED_KEEP))
            feed.append(line)
            self.stream.append(line)
            self.cond.notify_all()
        try:
            path = os.path.join(self._folder(room_id), 'feed.jsonl')
            if not os.path.exists(path) or os.path.getsize(path) < FEED_FILE_MAX:
                with open(path, 'a', encoding='utf-8') as f:
                    f.write(json.dumps(dict(line, job=job or self.jobs.get(room_id, {}).get('job', ''))) + '\n')
        except OSError:
            pass
        return line

    def recent(self, room_id, most=200):
        with self.cond:
            feed = self.feeds.get(room_id)
            if feed is None:
                feed = self.feeds[room_id] = collections.deque(self._read_feed(room_id)[-FEED_KEEP:], maxlen=FEED_KEEP)
            return list(feed)[-most:]

    def _read_feed(self, room_id):
        out = []
        try:
            with open(os.path.join(self.dir, room_id, 'feed.jsonl'), encoding='utf-8') as f:
                for raw in f:
                    try:
                        out.append(json.loads(raw))
                    except ValueError:
                        pass
        except OSError:
            pass
        return out

    def follow(self, after='', viewer=''):
        """Every new line in every room, for ever; None every few seconds so a
        page that has gone is noticed."""
        if viewer:
            with self.cond:
                self.present[viewer] += 1
        last = after
        try:
            if not last:
                with self.cond:
                    last = self.stream[-1]['id'] if self.stream else ''
            while not self.stop.is_set():
                with self.cond:
                    fresh = [l for l in self.stream if l['id'] > last]
                    if not fresh:
                        self.cond.wait(5)
                        fresh = [l for l in self.stream if l['id'] > last]
                if not fresh:
                    yield None
                    continue
                for line in fresh:
                    last = line['id']
                    yield line
        finally:
            if viewer:
                self._left(viewer)

    def _left(self, viewer):
        with self.cond:
            self.present[viewer] -= 1
            if self.present[viewer] <= 0:
                del self.present[viewer]

    # -- what the bus says -------------------------------------------------------------
    def on_event(self, ev):
        kind = ev.get('kind', '')
        if kind.startswith('watch.'):
            return
        data = ev.get('data') or {}
        job = ev.get('job') or ''
        room = ev.get('room') or self.room_of.get(job) or ''
        if job and room:
            self.room_of[job] = room
        if not room or not _ROOM.match(room):
            return
        who = ev.get('coworker') or ''
        if kind == 'room.thrown_away':
            threading.Thread(target=self.forget, args=(room,), name='watch-forget', daemon=True).start()
            return
        if kind == 'job.step':
            self.stepped.add(job)
            said = False
            cmd = data.get('command') or data.get('cmd')
            if cmd:
                said = bool(self.say(room, str(cmd), 'command', who, job, ev.get('at')))
            files = data.get('files') or [data.get('file') or data.get('path')]
            for f in [f for f in (files if isinstance(files, (list, tuple)) else [files]) if f][:20]:
                name = f.get('path') if isinstance(f, dict) else f
                verb = (f.get('kind') if isinstance(f, dict) else data.get('change')) or 'changed'
                said = bool(self.say(room, '%s %s' % (str(verb).capitalize(), name), 'file', who, job, ev.get('at'))) or said
            out = data.get('output') or data.get('out')
            for l in _lines(out):
                said = bool(self.say(room, l, 'output', who, job, ev.get('at'))) or said
            if not said:
                self.say(room, ev.get('text'), 'said', who, job, ev.get('at'))
            return
        if kind == 'job.started':
            self.jobs[room] = {'job': job, 'coworker': who, 'title': str(data.get('title') or ev.get('text') or '')[:200],
                               'at': ev.get('at') or int(time.time() * 1000)}
            self.say(room, ev.get('text') or 'Started.', 'note', who, job, ev.get('at'))
            threading.Thread(target=self._film_start, args=(room,), name='watch-film-start', daemon=True).start()
            return
        if kind in ('job.done', 'job.failed', 'job.stopped'):
            self.say(room, ev.get('text') or 'Finished.', 'note', who, job, ev.get('at'))
            threading.Thread(target=self._job_ended, args=(room, job, who), name='watch-film-end', daemon=True).start()
            return
        if kind in ('job.needs_you', 'door.asked'):
            self.say(room, ev.get('text'), 'asks', who, job, ev.get('at'))
            return
        if kind.split('.')[0] in ('job', 'room', 'door', 'brain', 'budget'):
            self.say(room, ev.get('text'), 'note', who, job, ev.get('at'))

    # -- what the old office records, for jobs the runtime does not narrate ---------------
    def _tick(self):
        while not self.stop.wait(1.0):
            try:
                self._follow_runs()
                self._follow_views()
                self._notice_who_left()
            except Exception:
                pass

    def _working(self):
        """{room id: room} for rooms with a job running."""
        return {r.get('id'): r for r in self.all_rooms() if r.get('state') == 'working' and r.get('id')}

    def _follow_runs(self):
        store = getattr(self.k.office.bench, 'store', None)
        if not store or not hasattr(store, 'events'):
            return
        for room_id, room in self._working().items():
            job = room.get('job') or self.jobs.get(room_id, {}).get('job')
            if not job or job in self.stepped:
                continue
            try:
                evs = store.events(job, self.run_at.get(job, -1))
            except Exception:
                continue
            who = room.get('coworker') or ''
            for e in evs:
                self.run_at[job] = max(self.run_at.get(job, -1), e.get('n', -1))
                t, at = e.get('type'), int((e.get('at') or time.time()) * 1000) if isinstance(e.get('at'), (int, float)) else None
                if t == 'tool':
                    name, arg = str(e.get('name') or ''), str(e.get('arg') or '')
                    if name in ('run_command', 'run_as_root'):
                        self.say(room_id, arg, 'command', who, job, at)
                    elif name in ('write_file', 'edit_file', 'read_file', 'list_files', 'search_files'):
                        verb = {'write_file': 'Wrote', 'edit_file': 'Changed', 'read_file': 'Read', 'list_files': 'Looked in',
                                'search_files': 'Searched for'}[name]
                        self.say(room_id, '%s %s' % (verb, arg), 'file', who, job, at)
                    elif name != 'update_plan':
                        self.say(room_id, ('%s %s' % (name.replace('_', ' '), arg)).strip(), 'note', who, job, at)
                elif t == 'tool_result' and e.get('name') in ('run_command', 'run_as_root'):
                    for l in _lines(e.get('text'), 30):
                        self.say(room_id, l, 'output', who, job, at)
                elif t == 'reply':
                    for l in _lines(e.get('text'), 12):
                        self.say(room_id, l, 'said', who, job, at)
                elif t == 'note':
                    self.say(room_id, e.get('text'), 'note', who, job, at)

    def _follow_views(self):
        tools = self.k.office.os_tools() if self.k.office.os_tools else None
        views = getattr(tools, 'views', None)
        if not views or not hasattr(views, 'recent'):
            return
        recs = views.recent(40)
        if self.seen_views is None:
            self.seen_views = {v['id'] for v in recs if not v.get('running')}
            return
        by_coworker = {}
        for room_id, room in self._working().items():
            by_coworker.setdefault(room.get('coworker'), room_id)
        for v in sorted(recs, key=lambda v: v['id']):
            if v['id'] in self.seen_views or v.get('running'):
                continue
            self.seen_views.add(v['id'])
            room_id = by_coworker.get(v.get('agent'))
            if not room_id:
                continue
            kind = 'command' if v.get('kind') == 'command' else 'file' if v.get('kind') in ('file', 'folder') else 'note'
            self.say(room_id, v.get('command') or v.get('title'), kind, v.get('agent'))
            if kind == 'command':
                full = views.get(v['id']) or {}
                for l in _lines(full.get('text'), 30):
                    self.say(room_id, l, 'output', v.get('agent'))

    def here(self, viewer, room_id=''):
        with self.cond:
            if self.present.get(viewer, 0) > 0:
                return True
            return any(r.viewer == viewer for r in self.relays.get(room_id, []))

    def _notice_who_left(self):
        now = time.time()
        for room_id, d in list(self.driving.items()):
            if self.here(d['viewer'], room_id):
                d['gone_at'], d['away'] = 0, False
                continue
            if d.get('away'):
                continue
            if not d.get('gone_at'):
                d['gone_at'] = now
            elif now - d['gone_at'] > 4:
                d['away'] = True
                room = self.room(room_id)
                self.say(room_id, 'You left while driving. %s stays paused until you hand the room back.' % self.who(room), 'you')
                self.k.emit('watch.ended', 'You left %s while driving. %s stays paused until you hand it back.'
                            % (self.whose(room), self.who(room)), coworker=(room or {}).get('coworker', ''),
                            job=(room or {}).get('job', ''), room=room_id, paused=True, notify=True, app='watch', tone='asks')
        with self.cond:
            ended = [r for r, left in self.watched.items() if left and now - left > 4 and not self.relays.get(r)]
            for r in ended:
                del self.watched[r]
        for room_id in ended:
            room = self.room(room_id)
            self.k.emit('watch.ended', 'You stopped watching %s.' % self.whose(room), coworker=(room or {}).get('coworker', ''),
                        room=room_id)

    # -- the wall and one room ----------------------------------------------------------
    def entry(self, room, viewer='', opened=False):
        rid = room.get('id')
        d = self.driving.get(rid)
        job = self.jobs.get(rid, {})
        return {'id': rid, 'name': room.get('name') or '', 'coworker': room.get('coworker') or '',
                'project': room.get('project') or '', 'job': room.get('job') or job.get('job', ''),
                'title': job.get('title', '') if job.get('job') == (room.get('job') or job.get('job')) else '',
                'state': 'paused' if d else room.get('state') or 'ready',
                'screen': self.has_screen(room, opened),
                'mode': 'driving' if d and d['viewer'] == viewer and viewer else 'watching',
                'by': d['by'] if d else '', 'since': d['since'] if d else 0,
                'paused': bool(d), 'away': bool(d and d.get('away')),
                'elsewhere': bool(d and d['viewer'] != viewer),
                'last': [{'id': l['id'], 'kind': l['kind'], 'text': l['text'], 'at': l['at']} for l in self.recent(rid, 8)],
                'recordings': len(self.recordings(rid)) if os.path.isdir(os.path.join(self.dir, rid)) else 0}

    def wall(self, req):
        viewer = req.query.get('viewer', '')
        rooms = [self.entry(r, viewer) for r in self.all_rooms() if r.get('state') != 'thrown_away' and _ROOM.match(str(r.get('id')))]
        order = {'paused': 0, 'working': 1}
        rooms.sort(key=lambda r: (order.get(r['state'], 2), r['coworker'], r['name']))
        return {'rooms': rooms,
                'paused': [{'room': r['id'], 'name': r['name'], 'coworker': r['coworker'], 'by': r['by'], 'since': r['since'],
                            'away': r['away']} for r in rooms if r['paused']],
                'recordings': [self.shown(r) for r in self.recordings()[:60]],
                'can_record': _record.encoder() is not None,
                'has_rooms': self._rooms() is not None}

    def one(self, req):
        room = self.need(req.params['room'])
        viewer = req.query.get('viewer', '')
        e = self.entry(room, viewer, opened=True)
        return {'screen': e['screen'], 'mode': e['mode'], 'by': e['by'], 'text': self.recent(room['id'], 300),
                'room': e, 'recordings': [self.shown(r) for r in self.recordings(room['id'])],
                'can_record': _record.encoder() is not None}

    def feed(self, req):
        viewer = req.query.get('viewer', '')
        return cos.Stream(self.follow(req.query.get('after', ''), viewer if _VIEWER.match(viewer) else ''))

    # -- the screen ---------------------------------------------------------------------
    def screen_socket(self, req):
        h = req.handler
        room = self.need(req.params['room'])
        viewer = req.query.get('viewer', '')
        if h is None or not _screen.wants_websocket(h):
            raise cos.Problem('A room\'s screen opens from the Watch app.', 400)
        if not _screen.same_site(h):
            raise cos.Problem('That page may not open a room\'s screen.', 403)
        if not _VIEWER.match(viewer):
            raise cos.Problem('That page may not open a room\'s screen.', 400)
        screen = self.screen(room['id'])
        if not screen:
            raise cos.Problem('That room has no screen. Its feed shows what the coworker is doing.', 404)
        rid = room['id']
        driving = lambda: bool(self.driving.get(rid) and self.driving[rid]['viewer'] == viewer)     # noqa: E731
        d = self.driving.get(rid) or {}
        source = _screen.source_for(screen, driving(), d.get('by', ''))
        page = _screen.accept(h)
        try:
            source.open()
        except _screen.ScreenError as e:
            page.say(t='bye', reason=str(e))
            page.close()
            return cos.HANDLED
        relay = _screen.Relay(page, source, driving, lambda kind: self._refused(rid, kind))
        relay.viewer = viewer
        with self.cond:
            self.relays.setdefault(rid, []).append(relay)
            fresh = rid not in self.watched
            self.watched[rid] = 0
        if fresh:
            self.k.emit('watch.started', 'You started watching %s.' % self.whose(room), coworker=room.get('coworker', ''),
                        job=room.get('job', ''), room=rid)
        try:
            relay.run()
        finally:
            with self.cond:
                left = [r for r in self.relays.get(rid, []) if r is not relay]
                self.relays[rid] = left
                if not left and rid in self.watched:
                    self.watched[rid] = time.time()
        return cos.HANDLED

    def _refused(self, room_id, kind):
        if kind in _screen.INPUT:
            self.dropped[room_id] += 1

    def _switch(self, room_id, viewers):
        """The mode changed: those pages open their picture again, as what they now are."""
        with self.cond:
            relays = [r for r in self.relays.get(room_id, []) if r.viewer in viewers]
        for r in relays:
            r.end('mode')

    # -- take over, hand back --------------------------------------------------------------
    def take_over(self, req):
        room = self.need(req.params['room'])
        rid, viewer = room['id'], str(req.body.get('viewer') or '')
        if not _VIEWER.match(viewer):
            raise cos.Problem('Open the room in the Watch app to take over.', 400)
        by = str(req.body.get('by') or 'You').strip()[:60] or 'You'
        with self.cond:
            d = self.driving.get(rid)
            if d and d['viewer'] == viewer:
                return self.one(cos.Req('GET', '', {'viewer': viewer}, {}, {'room': rid}))
            if d and self.here(d['viewer'], rid):
                raise cos.Problem('You are already driving this room in another window. Hand it back there first.', 409)
            if not d:
                self._pause(rid)
            self.driving[rid] = {'viewer': viewer, 'by': by, 'since': int(time.time() * 1000), 'away': False, 'gone_at': 0}
            self._save()
        who = self.who(room)
        self.say(rid, 'You took over. %s is paused until you hand the room back.' % who, 'you')
        self.k.emit('watch.took_over', 'You took over %s. %s is paused until you hand it back.' % (self.whose(room), who),
                    coworker=room.get('coworker', ''), job=room.get('job', ''), room=rid, by=by)
        self._switch(rid, {viewer, (d or {}).get('viewer')})
        return self.one(cos.Req('GET', '', {'viewer': viewer}, {}, {'room': rid}))

    def _pause(self, room_id):
        fn = getattr(self._rooms(), 'pause', None)
        if not fn:
            raise cos.Problem('This office cannot pause a room yet, so you can watch but not take over.', 409)
        try:
            fn(self.k, room_id)
        except cos.Problem:
            raise
        except Exception:
            raise cos.Problem('That room could not be paused, so nothing changed. You are still only watching.', 500)

    def hand_back(self, req):
        room = self.need(req.params['room'])
        rid = room['id']
        note = ' '.join(str(req.body.get('note') or '').split())[:500]
        with self.cond:
            d = self.driving.get(rid)
            if not d:
                raise cos.Problem('Nobody is driving that room.', 409)
            fn = getattr(self._rooms(), 'resume', None)
            try:
                if not fn:
                    raise RuntimeError('no resume')
                fn(self.k, rid)
            except cos.Problem:
                raise
            except Exception:
                raise cos.Problem('That room could not be started again. It is still paused, and you are still driving.', 500)
            del self.driving[rid]
            self._save()
        who = self.who(room)
        self.say(rid, 'You handed the room back. %s carries on.%s' % (who, (' You said: “%s”' % note) if note else ''), 'you')
        self.k.emit('watch.handed_back', 'You handed %s back.%s' % (self.whose(room), (' You said: “%s”' % note) if note else ''),
                    coworker=room.get('coworker', ''), job=room.get('job', ''), room=rid, note=note, by=d.get('by', ''))
        screen = self.screen(rid)
        if screen and screen.get('kind') != 'vnc':
            threading.Thread(target=_screen.ObsidianSource.hand_back, args=(screen, note), name='watch-give', daemon=True).start()
        tell = getattr(self.k.piece('runtime'), 'tell', None)
        if tell and note and room.get('job'):
            try:
                tell(self.k, room['job'], 'The person took over your room for a while and handed it back. They said: ' + note)
            except Exception:
                pass
        self._switch(rid, {d['viewer']})
        return self.one(cos.Req('GET', '', {'viewer': str(req.body.get('viewer') or '')}, {}, {'room': rid}))

    def run_here(self, req):
        """The driver of a room without a screen types commands instead."""
        room = self.need(req.params['room'])
        rid, viewer = room['id'], str(req.body.get('viewer') or '')
        command = str(req.body.get('command') or '').strip()
        d = self.driving.get(rid)
        if not d or d['viewer'] != viewer:
            raise cos.Problem('Take over first. While you are watching, nothing you type reaches the room.', 409)
        fn = getattr(self._rooms(), 'run', None)
        if not fn:
            raise cos.Problem('This office cannot run a command in that room.', 409)
        if not command:
            raise cos.Problem('Type a command first.', 400)
        self.say(rid, command[:2000], 'command', 'You')

        def go():
            try:
                out = fn(self.k, rid, command, timeout=120) or {}
                for l in _lines(out.get('out'), 60):
                    self.say(rid, l, 'output', 'You')
                if out.get('code'):
                    self.say(rid, 'That command did not work.', 'note', 'You')
            except Exception:
                self.say(rid, 'That command could not be run in the room.', 'note', 'You')
        threading.Thread(target=go, name='watch-run', daemon=True).start()
        return {}

    # -- recordings ----------------------------------------------------------------------------
    def _new_rec(self, room_id, kind, **more):
        room = self.room(room_id) or {}
        job = self.jobs.get(room_id, {})
        return dict({'id': 'rec_' + uuid.uuid4().hex[:12], 'room': room_id, 'room_name': room.get('name') or '',
                     'coworker': room.get('coworker') or job.get('coworker', ''), 'project': room.get('project') or '',
                     'job': room.get('job') or job.get('job', ''), 'title': job.get('title', ''), 'kind': kind,
                     'at': int(time.time() * 1000)}, **more)

    def clip(self, room_id, seconds=20):
        """Film the next few seconds. Blocks. Returns the path, or None."""
        screen = self.screen(room_id)
        if not screen:
            return self.replay(room_id, title='The feed, as it was')
        seconds = max(2, min(int(seconds or 20), 120))
        rec = self._new_rec(room_id, 'video', why='clip')
        try:
            film = _record.Film(screen, os.path.join(self._folder(room_id), rec['id']), every=0.2, fps=5).start()
        except (_screen.ScreenError, OSError):
            return None
        self.stop.wait(seconds)
        return self._filmed(film, rec)

    def _filmed(self, film, rec, fit=0):
        took = film.finish(fit)
        if not took:
            return None
        rec.update(file=os.path.basename(film.path), seconds=took, size=os.path.getsize(film.path))
        self._keep_recording(rec)
        self.k.emit('watch.recorded', 'A recording of %s is ready.' % self.whose(self.room(rec['room']) or {'coworker': rec['coworker']}),
                    coworker=rec['coworker'], job=rec['job'], room=rec['room'], recording=rec['id'], seconds=took)
        return film.path

    def replay(self, room_id, job='', title=''):
        """Keep the feed as something to play back. Returns the path, or None."""
        lines = [l for l in self._read_feed(room_id) if not job or l.get('job') == job][-FEED_KEEP:]
        if not lines:
            return None
        rec = self._new_rec(room_id, 'replay', why='job' if job else 'clip')
        if title:
            rec['title'] = title
        path = os.path.join(self._folder(room_id), rec['id'] + '.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump([{k: l.get(k) for k in ('at', 'kind', 'text', 'coworker')} for l in lines], f)
        rec.update(file=os.path.basename(path), seconds=round(max(1, lines[-1]['at'] - lines[0]['at']) / 1000.0, 1),
                   size=os.path.getsize(path), lines=len(lines))
        self._keep_recording(rec)
        self.k.emit('watch.recorded', 'A replay of %s is ready.' % self.whose(self.room(room_id) or {'coworker': rec['coworker']}),
                    coworker=rec['coworker'], job=rec['job'], room=room_id, recording=rec['id'], seconds=rec['seconds'])
        return path

    def _film_start(self, room_id):
        if os.environ.get('CAFRESOHQ_WATCH_FILM', '1') == '0' or not _record.encoder():
            return
        screen = self.screen(room_id)
        with self.cond:
            if not screen or room_id in self.films or len(self.films) >= FILM_AT_ONCE:
                return
            self.films[room_id] = None                      # the place is taken while it opens
        rec = self._new_rec(room_id, 'video', why='job')
        try:
            film = _record.Film(screen, os.path.join(self._folder(room_id), rec['id']), every=1.0, fps=8).start()
        except (_screen.ScreenError, OSError):
            with self.cond:
                self.films.pop(room_id, None)
            return
        film.rec, film.began = rec, time.time()
        with self.cond:
            self.films[room_id] = film

    def _job_ended(self, room_id, job, coworker):
        for _ in range(50):                                 # a film that is still opening
            with self.cond:
                if self.films.get(room_id, 1) is not None:
                    break
            time.sleep(0.1)
        with self.cond:
            film = self.films.pop(room_id, None)
        made = None
        if film:
            film.stop.wait(1.1)                             # the last picture, with the job's end on it
            made = self._filmed(film, film.rec, FILM_FIT)
        if not made:
            try:
                self.replay(room_id, job)
            except OSError:
                pass

    def record_route(self, req):
        room = self.need(req.params['room'])
        seconds = max(2, min(int(req.body.get('seconds') or 20), 120))
        if self.screen(room['id']) and not _record.encoder():
            raise cos.Problem('This computer has no ffmpeg, so it cannot record a screen.', 409)
        threading.Thread(target=self.clip, args=(room['id'], seconds), name='watch-clip', daemon=True).start()
        return {'seconds': seconds if self.screen(room['id']) else 0}

    def recordings_route(self, req):
        room = req.query.get('room', '')
        return {'recordings': [self.shown(r) for r in self.recordings(room if _ROOM.match(room) else '')]}

    def recording_route(self, req):
        rec = self.recording(req.params['id'])
        out = {'recording': self.shown(rec)}
        if rec['kind'] == 'replay':
            try:
                with open(os.path.join(self.dir, rec['room'], os.path.basename(rec['file'])), encoding='utf-8') as f:
                    out['lines'] = json.load(f)
            except (OSError, ValueError):
                raise cos.Problem('That recording has gone.', 404)
        return out

    def recording_file(self, req):
        rec = self.recording(req.params['id'])
        if rec['kind'] != 'video':
            raise cos.Problem('That recording has no film.', 404)
        try:
            with open(os.path.join(self.dir, rec['room'], os.path.basename(rec['file'])), 'rb') as f:
                data = f.read()
        except OSError:
            raise cos.Problem('That recording has gone.', 404)
        total, status, headers = len(data), 200, {'accept-ranges': 'bytes'}
        rng = re.match(r'bytes=(\d*)-(\d*)$', (req.handler.headers.get('Range', '') if req.handler else '') or '')
        if rng and (rng.group(1) or rng.group(2)):
            a = int(rng.group(1)) if rng.group(1) else max(0, total - int(rng.group(2)))
            b = min(int(rng.group(2)), total - 1) if rng.group(1) and rng.group(2) else total - 1
            if a <= b < total:
                data, status = data[a:b + 1], 206
                headers['content-range'] = 'bytes %d-%d/%d' % (a, b, total)
        return cos.Raw(status, _record.mime(rec['file']), data, headers)

    def delete_recording(self, req):
        rec = self.recording(req.params['id'])
        with self.cond:
            left = [r for r in self.recordings(rec['room']) if r['id'] != rec['id']]
            path = os.path.join(self.dir, rec['room'], 'recordings.json')
            with open(path + '.new', 'w', encoding='utf-8') as f:
                json.dump(left, f)
            os.replace(path + '.new', path)
        try:
            os.unlink(os.path.join(self.dir, rec['room'], os.path.basename(rec['file'])))
        except OSError:
            pass
        return {}

    # -- a room that has gone ---------------------------------------------------------------------
    def forget(self, room_id):
        self.screens_seen.pop(room_id, None)
        with self.cond:
            film = self.films.pop(room_id, None)
            relays = list(self.relays.get(room_id, []))
            self.feeds.pop(room_id, None)
            self.jobs.pop(room_id, None)
            self.watched.pop(room_id, None)
            if self.driving.pop(room_id, None):
                self._save()
        if film:
            film.discard()
        for r in relays:
            r.end('The room has gone.')
        shutil.rmtree(os.path.join(self.dir, room_id), ignore_errors=True)

    def close(self):
        self.stop.set()
        with self.cond:
            self.cond.notify_all()
            films, self.films = list(self.films.values()), {}
            relays = [r for rs in self.relays.values() for r in rs]
        for f in films:
            if f:
                f.discard()
        for r in relays:
            r.end('The office is closing.')


# ---- what other pieces may call ---------------------------------------------------------------

def record(kernel, room_id, seconds=20):
    """Path of a short recording of the room (a film of its screen, or a
    replay of its feed when it has no screen), or None. Blocks while filming."""
    w = _of(kernel)
    if not w or not _ROOM.match(str(room_id or '')):
        return None
    try:
        return w.clip(room_id, seconds)
    except Exception:
        return None


def say(kernel, room_id, text, kind='note', coworker='', job=''):
    """Add a line to a room's feed: kind is command, output, file, said or note."""
    w = _of(kernel)
    if w and kind in ('command', 'output', 'file', 'said', 'note', 'asks'):
        return bool(w.say(str(room_id or ''), text, kind, coworker, job))
    return False


def driving(kernel, room_id):
    """Who is driving a room: {'by', 'since', 'away'} or None. For other pieces to show, never to decide."""
    w = _of(kernel)
    d = w.driving.get(room_id) if w else None
    return {'by': d['by'], 'since': d['since'], 'away': bool(d.get('away'))} if d else None


def mount(kernel):
    w = _BY_KERNEL[id(kernel)] = Watch(kernel)
    kernel.bus.on(w.on_event)
    kernel.route('GET', '/cos/watch', w.wall)
    kernel.route('GET', '/cos/watch/feed', w.feed)
    kernel.route('GET', '/cos/watch/recordings', w.recordings_route)
    kernel.route('GET', '/cos/watch/recordings/<id>', w.recording_route)
    kernel.route('GET', '/cos/watch/recordings/<id>/film', w.recording_file)
    kernel.route('DELETE', '/cos/watch/recordings/<id>', w.delete_recording)
    kernel.route('GET', '/cos/watch/<room>', w.one)
    kernel.route('GET', '/cos/watch/<room>/screen', w.screen_socket)
    kernel.route('POST', '/cos/watch/<room>/take-over', w.take_over)
    kernel.route('POST', '/cos/watch/<room>/hand-back', w.hand_back)
    kernel.route('POST', '/cos/watch/<room>/run', w.run_here)
    kernel.route('POST', '/cos/watch/<room>/record', w.record_route)
    threading.Thread(target=w._tick, name='watch-follow', daemon=True).start()


def shutdown(kernel):
    w = _BY_KERNEL.pop(id(kernel), None)
    if w:
        w.close()
