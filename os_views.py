"""What coworkers have looked at and done on the computer, for the person to open.

Each use of a computer tool leaves one record: who, what, and what came back.
The office links to it, so "I changed the report" can be opened and seen. The
newest KEEP records stay, in <state>/os-views, readable by this account only
and closed to coworkers like the rest of that folder.

Standard library only.
"""
import json
import os
import re
import sys
import threading
import time

KEEP = 300
TEXT_CAP = 60000


class Views:
    def __init__(self, state_dir):
        self.dir = os.path.join(str(state_dir), 'os-views')
        self._lock = threading.Lock()
        self._all, self._n = {}, 0
        try:
            names = sorted(n for n in os.listdir(self.dir) if n.endswith('.json'))
        except OSError:
            names = []
        for n in names[-KEEP:]:
            try:
                with open(os.path.join(self.dir, n), encoding='utf-8') as f:
                    v = json.load(f)
                if v.pop('running', False):
                    v.update(failed=True, text=v.get('text') or 'The office stopped before this finished.')
                self._all[v['id']] = v
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                pass

    def start(self, agent, tool, kind, title, **more):
        with self._lock:
            self._n = (self._n + 1) % 1000
            vid = f'{int(time.time() * 1000):013x}{self._n:03d}'
            v = self._all[vid] = {'id': vid, 'at': time.time(), 'agent': agent, 'tool': tool, 'kind': kind,
                                  'title': title[:200], 'running': True, 'failed': False, 'text': '', **more}
            old = sorted(self._all)[:-KEEP]
            for i in old:
                del self._all[i]
        for i in old:
            try:
                os.unlink(os.path.join(self.dir, i + '.json'))
            except OSError:
                pass
        self._save(v)
        return vid

    def finish(self, vid, text, failed, **more):
        with self._lock:
            v = self._all.get(vid)
            if not v:
                return
            v.update(running=False, failed=bool(failed), text=str(text)[:TEXT_CAP],
                     took=round(time.time() - v['at'], 1), **more)
        self._save(v)

    def _save(self, v):
        path = os.path.join(self.dir, v['id'] + '.json')
        try:
            os.makedirs(self.dir, mode=0o700, exist_ok=True)
            fd = os.open(path + '.new', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(v, f)
            os.replace(path + '.new', path)
        except OSError as e:
            sys.stderr.write(f'[os] could not keep a record: {e}\n')

    def get(self, vid):
        return dict(self._all[vid]) if re.fullmatch(r'[0-9a-f]{13}\d{3}', str(vid)) and vid in self._all else None

    def recent(self, n=100):
        with self._lock:
            newest = sorted(self._all.values(), key=lambda v: v['id'], reverse=True)[:n]
            return [{k: v[k] for k in v if k != 'text'} for v in newest]
