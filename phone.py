"""Phones that may reach this office, and the door they come in by.

The office itself listens only to its own computer, because its routes include
a shell. A phone is not let in there. It gets its own door: a second listener
on the home network that is encrypted, asks for a key on every call, and opens
onto the few routes a phone needs (see `may`). The door exists only while a
phone is paired or being paired.

Pairing, once per phone:

  1. The office page (on this computer) asks for a code: POST /devices/pair.
     The answer is a link, shown as a QR code. It holds the door's addresses, a
     one-time code and the fingerprint of the door's certificate.
  2. The phone checks the certificate against that fingerprint, then trades the
     code for a key of its own: POST /devices/claim.
  3. The phone sends that key as X-Cafreso-Device from then on.

A code works once, for five minutes, and dies after five wrong guesses. Only a
hash of each key is kept here, so the file cannot be used to get in. Taking a
phone off the list shuts it out at once.

Alerts go through a relay, because only the app's maker can hold Apple's
sending key. The relay is told what kind of thing happened and the coworker's
name. What the job was about never leaves the office.
"""
import hashlib
import hmac
import json
import os
import queue
import re
import secrets
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

CODE_TTL = 300
CODE_TRIES = 5
CODE_LETTERS = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'      # no 0/O, 1/I/L
BODY_MAX = 256 * 1024
DEVICES_MAX = 20
HEADER = 'X-Cafreso-Device'

_RUN = r'/runs/run_[0-9a-f]{16}'
_ALLOWED = {
    'GET': re.compile(r'(?:/wrist|/runs|%s|%s/stream|/approvals/external/list'
                      r'|/vault/(?:list|note|search|file))\Z' % (_RUN, _RUN)),
    'POST': re.compile(r'(?:/runs|%s/cancel|/approvals/external/decide|/devices/push)\Z' % _RUN),
    'DELETE': re.compile(r'(?:/devices/me|/devices/push)\Z'),
}


def may(method, path):
    """Whether a phone may make this call. An exact list: anything new is shut
    until it is added here."""
    rx = _ALLOWED.get(method)
    return bool(rx and rx.match((path or '').split('?', 1)[0]))


def _hash(key):
    return hashlib.sha256(str(key).encode('utf-8')).hexdigest()


def _label(name, fallback='Phone'):
    text = ''.join(c for c in str(name or '') if c.isprintable())
    return ' '.join(text.split())[:40] or fallback


class Devices(object):
    """The paired phones, and the one code that may be waiting."""

    def __init__(self, path, clock=time.time):
        self.path = str(path)
        self.clock = clock
        self._lock = threading.RLock()
        self._code = None                 # {'hash', 'until', 'tries'}
        self._data = {'devices': [], 'push': [], 'port': 0}
        try:
            with open(self.path, 'r', encoding='utf-8') as f:
                saved = json.load(f)
            for k in self._data:
                if isinstance(saved.get(k), type(self._data[k])):
                    self._data[k] = saved[k]
        except (OSError, ValueError, AttributeError):
            pass

    def _save(self):
        folder = os.path.dirname(self.path) or '.'
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix='.devices.', suffix='.tmp')   # 0600
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(self._data, f, indent=1)
            os.replace(tmp, self.path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    # ── the door's port, kept so a paired phone finds it again ───────────────
    @property
    def port(self):
        return self._data['port']

    @port.setter
    def port(self, value):
        with self._lock:
            if self._data['port'] != value:
                self._data['port'] = int(value)
                self._save()

    # ── pairing ──────────────────────────────────────────────────────────────
    def new_code(self):
        """A fresh code. It replaces any earlier one."""
        code = ''.join(secrets.choice(CODE_LETTERS) for _ in range(10))
        with self._lock:
            until = self.clock() + CODE_TTL
            self._code = {'hash': _hash(code), 'until': until, 'tries': 0}
        return code, int(until)

    def waiting(self):
        with self._lock:
            return bool(self._code and self.clock() < self._code['until'])

    def claim(self, code, name):
        """Trade a code for a key. None when the code is not good."""
        given = _hash(re.sub(r'[\s-]', '', str(code or '')).upper())
        with self._lock:
            c = self._code
            if not c or self.clock() >= c['until']:
                self._code = None
                return None
            if not hmac.compare_digest(given, c['hash']):
                c['tries'] += 1
                if c['tries'] >= CODE_TRIES:
                    self._code = None
                return None
            self._code = None
            if len(self._data['devices']) >= DEVICES_MAX:
                return None
            key = secrets.token_urlsafe(32)
            device = {'id': 'dev_' + secrets.token_hex(8), 'name': _label(name), 'hash': _hash(key),
                      'createdAt': int(self.clock()), 'lastSeen': int(self.clock())}
            self._data['devices'].append(device)
            self._save()
            return {'id': device['id'], 'key': key}

    def check(self, key):
        """The phone this key belongs to, or None."""
        if not key:
            return None
        given = _hash(key)
        with self._lock:
            found = None
            for d in self._data['devices']:
                if hmac.compare_digest(given, str(d.get('hash') or '')):
                    found = d
            if found:
                now = int(self.clock())
                if now - int(found.get('lastSeen') or 0) > 3600:
                    found['lastSeen'] = now
                    self._save()
                return dict(found)
        return None

    def list(self):
        with self._lock:
            alerts = {p.get('owner') for p in self._data['push']}
            return [{'id': d['id'], 'name': d['name'], 'createdAt': d['createdAt'],
                     'lastSeen': d['lastSeen'], 'alerts': d['id'] in alerts} for d in self._data['devices']]

    def remove(self, device_id):
        with self._lock:
            before = len(self._data['devices'])
            self._data['devices'] = [d for d in self._data['devices'] if d['id'] != device_id]
            self._data['push'] = [p for p in self._data['push'] if p.get('owner') != device_id]
            gone = len(self._data['devices']) != before
            if gone:
                self._save()
            return gone

    # ── alerts ───────────────────────────────────────────────────────────────
    def set_push(self, owner, token, sandbox=False):
        """`owner` is the paired phone, or for a hosted office the app's own id
        for itself. One address per owner, one owner per address."""
        token = str(token or '').strip().lower()
        owner = str(owner or '').strip()
        if not re.match(r'^[0-9a-f]{64,200}\Z', token) or not re.match(r'^[\w-]{8,64}\Z', owner):
            return False
        with self._lock:
            keep = [p for p in self._data['push'] if p.get('owner') != owner and p.get('token') != token]
            keep.append({'owner': owner, 'token': token, 'sandbox': bool(sandbox)})
            self._data['push'] = keep[-DEVICES_MAX:]
            self._save()
        return True

    def drop_push(self, owner=None, token=None):
        with self._lock:
            keep = [p for p in self._data['push']
                    if not ((owner and p.get('owner') == owner) or (token and p.get('token') == token))]
            if len(keep) != len(self._data['push']):
                self._data['push'] = keep
                self._save()

    def push_list(self):
        with self._lock:
            return [dict(p) for p in self._data['push']]


class Alerts(object):
    """Hands alerts to the relay, one at a time, off the caller's thread."""

    KINDS = ('needs_you', 'done', 'stuck')

    def __init__(self, devices, url=''):
        self.devices = devices
        self.url = (url or '').strip().rstrip('/')
        self._q = queue.Queue(maxsize=100)
        self._started = False
        self._lock = threading.Lock()

    @property
    def on(self):
        return bool(self.url)

    def tell(self, kind, name, run_id=''):
        if not self.on or kind not in self.KINDS or not self.devices.push_list():
            return
        with self._lock:
            if not self._started:
                self._started = True
                threading.Thread(target=self._work, name='phone-alerts', daemon=True).start()
        try:
            self._q.put_nowait((kind, _label(name, 'A coworker'), str(run_id or '')))
        except queue.Full:
            pass

    def _work(self):
        while True:
            kind, name, run_id = self._q.get()
            for p in self.devices.push_list():
                try:
                    self._send(p, kind, name, run_id)
                except Exception as e:                              # noqa: BLE001
                    print('[phone] an alert was not sent: %s' % type(e).__name__, flush=True)

    def _send(self, p, kind, name, run_id):
        body = json.dumps({'token': p['token'], 'sandbox': bool(p.get('sandbox')),
                           'kind': kind, 'name': name, 'run': run_id}).encode('utf-8')
        req = urllib.request.Request(self.url, data=body, method='POST',
                                     headers={'Content-Type': 'application/json', 'User-Agent': 'CafresoHQ'})
        try:
            urllib.request.urlopen(req, timeout=15).close()
        except urllib.error.HTTPError as e:
            if e.code != 410:
                raise
            self.devices.drop_push(token=p['token'])   # the app was deleted from that phone


def link(addresses, code, fingerprint, name):
    """What the QR code says."""
    q = [('a', a) for a in addresses] + [('c', code), ('f', fingerprint), ('n', _label(name, 'My office'))]
    return 'cafresohq://pair?' + urllib.parse.urlencode(q)
