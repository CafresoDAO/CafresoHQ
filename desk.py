"""Obsidian.Computer may borrow this office's AI, and nothing else.

Obsidian.Computer is a desktop on a public web page. A page is not let in at
the office's main door, because that door opens onto a shell. It gets the few
/desk routes instead, which can do three things: say which AIs are set up here,
chat with one that has no tools, no folder and no files, and save an app the
person made as a new project folder.

Four things have to be right on every call (see `refused`): the switch is on,
the caller is on this computer, the page is one of ORIGINS, and, past hello and
pairing, the call carries a key this office gave to that same page.

Pairing, once per browser:

  1. The desktop shows a short code and asks: POST /desk/pair {code}.
  2. The person finds the same code in the office's approvals and answers.
     There is one question at a time, it lasts five minutes, and only so many
     may be asked.
  3. After a yes the desktop collects its key, once. Only a hash is kept here.

serve.py owns the HTTP; docs/OBSIDIAN_DESK.md says the rest.
"""
import hashlib
import hmac
import json
import os
import pathlib
import queue
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from drivers.base import DriverError
from drivers.local_http import CUT_OFF, OpenAICompatDriver, hang_up

HEADER = 'X-Obsidian-Desk'
VERSION = 1

# The desktop's own addresses. Never the "raw" address of its canister: what is
# served there has not been checked against the canister's certificate.
ORIGINS = frozenset((
    'https://obsidian.computer', 'https://www.obsidian.computer', 'https://computer.cafreso.com',
    'https://2zsxt-nyaaa-aaaap-an6rq-cai.icp0.io',
))

ASK_TTL = 300                    # seconds a question waits for its answer
ASKS_MAX, ASKS_EVERY = 6, 600    # questions, in how many seconds
DESKS_MAX = 10
CHAT_BODY, APP_BODY = 1 << 20, 2 << 20
MESSAGES_MAX, CHARS_MAX, OUT_MAX = 80, 200_000, 400_000
CHATS_MAX, CHAT_SECONDS = 3, 900
APPS_MAX, APPS_EVERY = 30, 3600
MODELS_MAX = 100

_CODE = re.compile(r'[A-Z0-9]{4,8}\Z')
_LOOPBACK = ('127.0.0.1', '::1', '::ffff:127.0.0.1')


class DeskError(Exception):
    """A sentence for the person at the desktop, and the status to send it with."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def origins(extra=''):
    """ORIGINS, and any named in CAFRESOHQ_DESK_ORIGINS (for development)."""
    more = {o.strip().rstrip('/') for o in str(extra or '').split(',')}
    return ORIGINS | {o for o in more if re.match(r'https?://[A-Za-z0-9.:\-\[\]]+\Z', o)}


def is_desk(path):
    path = str(path or '').split('?', 1)[0]
    return path == '/desk' or path.startswith('/desk/')


def known(headers, peer, allowed):
    """Whether this call comes from the desktop's page, in a browser on this
    computer. Nothing else is given an answer it can read."""
    host = (headers.get('Host') or '').strip().lower()
    name = host.split(']', 1)[0] + ']' if host.startswith('[') else host.rsplit(':', 1)[0]
    return ((headers.get('Origin') or '') in allowed
            and str(peer or '') in _LOOPBACK
            # A page can point its own name at 127.0.0.1. It cannot send ours.
            and name in ('localhost', '127.0.0.1', '[::1]')
            # Passed on by a proxy: whoever really asked is somewhere else.
            and not headers.get('X-Forwarded-For'))


def _hash(key):
    return hashlib.sha256(str(key).encode('utf-8')).hexdigest()


class _Rate(object):
    def __init__(self, most, every, clock):
        self.most, self.every, self.clock, self.at = most, every, clock, []

    def take(self):
        now = self.clock()
        self.at = [t for t in self.at if now - t < self.every]
        if len(self.at) >= self.most:
            return False
        self.at.append(now)
        return True


# ── Who is paired ────────────────────────────────────────────────────────────
class Desks(object):
    """The paired desktops, and the one question that may be waiting.

    `ask(payload)` puts a question in the office's approvals and returns its
    entry; `drop(id)` takes an unanswered one away again."""

    def __init__(self, path, ask, drop, clock=time.time):
        self.path = str(path)
        self._put, self._drop, self.clock = ask, drop, clock
        self._lock = threading.RLock()
        self._asks = {}                  # id -> {'origin', 'state', 'at', 'entry'}
        self._rate = _Rate(ASKS_MAX, ASKS_EVERY, clock)
        self._desks = []
        try:
            with open(self.path, 'r', encoding='utf-8') as f:
                saved = json.load(f)['desks']
            self._desks = [d for d in saved if d['id'] and d['hash'] and d['origin']]
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def _save(self):
        folder = os.path.dirname(self.path) or '.'
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix='.desks.', suffix='.tmp')      # 0600
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump({'desks': self._desks}, f, indent=1)
            os.replace(tmp, self.path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    # ── pairing ──────────────────────────────────────────────────────────────
    def ask(self, origin, code):
        """Put the question to the person. Returns the id to poll with."""
        code = re.sub(r'[\s-]', '', str(code or '')).upper()
        if not _CODE.match(code):
            raise DeskError(400, 'That code is not one this office can show.')
        with self._lock:
            waiting = [(i, a) for i, a in self._asks.items() if a['state'] == 'waiting']
            if any(a['origin'] != origin for _i, a in waiting):
                raise DeskError(409, 'Your office is already asking about another desktop. Answer that one first.')
            if not self._rate.take():
                raise DeskError(429, 'Your office has been asked too many times. Wait ten minutes, then try again.')
            for i, a in waiting:         # the same page starting over replaces its own question
                self._close(i, a)
            entry = self._put({
                'tool': 'Code %s' % code, 'agent': 'Obsidian.Computer',
                'summary': 'let Obsidian.Computer use this office\'s AI?',
                'input': {
                    'Say yes only if': 'you just asked for this, and your desktop shows the code %s' % code,
                    'It can': 'chat with the AIs set up here, and save apps you make as new project folders',
                    'It cannot': 'open your files, run anything, or see your keys',
                    'From': origin,
                }})
            ask_id = 'ask_' + secrets.token_hex(16)
            self._asks[ask_id] = {'origin': origin, 'state': 'waiting', 'at': self.clock(), 'entry': entry}
            while len(self._asks) > 20:
                self._asks.pop(next(iter(self._asks)))
        threading.Thread(target=self._expire, args=(ask_id, entry), name='desk-ask', daemon=True).start()
        return ask_id

    def _expire(self, ask_id, entry):
        entry['event'].wait(ASK_TTL)
        with self._lock:
            self._look(ask_id)

    def _close(self, ask_id, ask):
        ask['state'] = 'gone'
        self._drop(ask['entry']['id'])

    def _look(self, ask_id):
        """The question, with its state brought up to date."""
        ask = self._asks.get(ask_id)
        if ask and ask['state'] == 'waiting':
            said = ask['entry']['decision']
            late = self.clock() - ask['at'] >= ASK_TTL
            if said == 'allow' and not late:
                ask['state'] = 'yes'
            elif said == 'deny':
                ask['state'] = 'no'
            if said or late:
                state = ask['state'] if ask['state'] != 'waiting' else 'gone'
                self._close(ask_id, ask)
                ask['state'] = state
        elif ask and ask['state'] == 'yes' and self.clock() - ask['at'] >= 2 * ASK_TTL:
            ask['state'] = 'gone'        # a yes nobody came for
        return ask

    def answer(self, ask_id, origin):
        with self._lock:
            ask = self._look(str(ask_id or ''))
            if not ask or ask['origin'] != origin:
                return {'state': 'gone'}
            if ask['state'] != 'yes':
                return {'state': ask['state']}
            key = secrets.token_urlsafe(32)
            now = int(self.clock())
            keep = sorted(self._desks, key=lambda d: d.get('lastSeen') or 0)[-(DESKS_MAX - 1):]
            self._desks = keep + [{'id': 'desk_' + secrets.token_hex(8), 'origin': origin, 'hash': _hash(key),
                                   'createdAt': now, 'lastSeen': now}]
            self._save()
            ask['state'] = 'gone'        # the key is given once
            return {'state': 'yes', 'key': key}

    def withdraw(self, ask_id, origin):
        """The desktop stopped waiting, so nobody needs to answer."""
        with self._lock:
            ask = self._look(str(ask_id or ''))
            if ask and ask['origin'] == origin and ask['state'] in ('waiting', 'yes'):
                self._close(ask_id, ask)

    # ── keys ─────────────────────────────────────────────────────────────────
    def check(self, key, origin):
        """The desktop this key belongs to, or None. A key is good only from
        the page it was given to."""
        if not key or not origin:
            return None
        given = _hash(key)
        with self._lock:
            found = None
            for d in self._desks:
                if hmac.compare_digest(given, str(d['hash'])) and d['origin'] == origin:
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
            return [{'id': d['id'], 'name': d['origin'].split('://', 1)[-1],
                     'createdAt': d.get('createdAt'), 'lastSeen': d.get('lastSeen')} for d in self._desks]

    def remove(self, desk_id):
        with self._lock:
            keep = [d for d in self._desks if d['id'] != desk_id]
            gone = len(keep) != len(self._desks)
            if gone:
                self._desks = keep
                self._save()
            return gone


# ── The AI it may borrow ─────────────────────────────────────────────────────
# Only an AI that can be held to words. The ones reached over HTTP are: the
# office sends text and offers no tools. Claude Code is, with `talkOnly`
# (drivers/claude_code.py), which also checks what the program says it loaded.
# Left out on purpose:
#   codex    its shell can be switched off, but it does not report what else it
#            loaded (web search, the person's own MCP servers), so a promise
#            here could not be checked;
#   gemini   its command line has no such switch: it reads and edits files;
#   hermes   an agent with its own tools behind an ordinary chat address.
BRAINS = (('claude-code', 'Claude Code'), ('ollama', 'Ollama'), ('lmstudio', 'LM Studio'),
          ('anthropic-api', 'Claude'), ('openai', 'OpenAI'), ('gemini-api', 'Gemini'), ('groq', 'Groq'),
          ('openrouter', 'OpenRouter'), ('custom', 'Another AI'))
CLAUDE_MODELS = ('sonnet', 'opus', 'haiku')

_TURNS = ('The conversation so far is written out below as USER and ASSISTANT turns. '
          'Write only the next ASSISTANT turn, without that label.')


def _is_here(url):
    host = (urllib.parse.urlsplit(url).hostname or '').lower()
    return host == 'localhost' or host == '::1' or bool(re.match(r'127(\.\d+){3}\Z', host))


def plain(name, message):
    """A driver's failure, safe to show on a web page: a sentence passes, and
    anything that might be a path, an address, a key or a trace does not."""
    text = ' '.join(str(message or '').split()).replace(' — ', ', ')
    if (not text or len(text) > 220
            or re.search(r'[\\/{}<>`]|exited \d|Traceback|Error:|spawn|std(in|err)|\b\d+\.\d+\.\d+|\b(?:sk|pk|gsk|xai|key)[-_]\w|[\w+=-]{24,}', text)):
        return '%s could not answer. Open your office to see why.' % name
    text = text[0].upper() + text[1:]
    return text if text[-1] in '.!?' else text + '.'


class _Stop(Exception):
    """Enough has been said, or nobody is listening."""


class _Hold(dict):
    """Where a driver leaves its open connection. One that opens after the
    person has gone is hung up at once."""
    stopped = False

    def __setitem__(self, k, v):
        super().__setitem__(k, v)
        if self.stopped:
            hang_up(self)

    def stop(self):
        self.stopped = True
        hang_up(self)


class Talk(object):
    def __init__(self, get_driver, clock=time.time):
        self.get_driver, self.clock = get_driver, clock
        self._slots = threading.BoundedSemaphore(CHATS_MAX)
        self._lock = threading.Lock()
        self._known, self._at = [], None

    # ── which ────────────────────────────────────────────────────────────────
    def _brain(self, did, name):
        drv = self.get_driver(did)
        if drv is None:
            return None
        if did == 'claude-code':
            if not drv.can_talk_only() or not (drv.detect_auth_live()[0] or drv.session_live()):
                return None
            return {'id': did, 'name': name, 'where': 'cloud', 'models': [{'id': m, 'name': m} for m in CLAUDE_MODELS]}
        if not isinstance(drv, OpenAICompatDriver):
            return None
        d = drv.detect(probe_version=False)
        if not (d['installed'] and d['authenticated']):
            return None
        ids = [i for i in drv.list_models() if len(i) <= 200 and i.isprintable()]
        if drv.DEFAULT_MODEL in ids:
            ids.remove(drv.DEFAULT_MODEL)
            ids.insert(0, drv.DEFAULT_MODEL)
        if not ids:
            return None
        where = 'computer' if _is_here(drv.base_url()) else 'cloud'
        models = [{'id': i, 'name': i} for i in ids[:MODELS_MAX]]
        for m in models:
            # Ollama lists models it only passes on to its own cloud.
            if did == 'ollama' and where == 'computer' and re.search(r'[:-]cloud\Z', m['id']):
                m['where'] = 'cloud'
        return {'id': did, 'name': name, 'where': where, 'models': models}

    def _safe_brain(self, pair):
        try:
            return self._brain(*pair)
        except Exception as e:                                       # noqa: BLE001
            print('[desk] could not ask %s: %s' % (pair[0], type(e).__name__), flush=True)
            return None

    def brains(self, fresh=15):
        """The AIs that are set up here and answering."""
        with self._lock:
            if self._at is None or self.clock() - self._at > fresh:
                with ThreadPoolExecutor(max_workers=len(BRAINS)) as ex:
                    self._known = [b for b in ex.map(self._safe_brain, BRAINS) if b]
                self._at = self.clock()
            return self._known

    def _pick(self, did, model):
        for fresh in (3600, 15):
            for b in self.brains(fresh):
                if b['id'] == did:
                    if not model:
                        return b, b['models'][0]['id']
                    if any(m['id'] == model for m in b['models']):
                        return b, model
        raise DeskError(400, 'Your office does not have that AI any more. Choose another one.')

    # ── a chat ───────────────────────────────────────────────────────────────
    @staticmethod
    def _messages(raw):
        if not isinstance(raw, list) or not raw or len(raw) > MESSAGES_MAX:
            raise DeskError(400, 'That conversation is empty or has too many messages.')
        out, size = [], 0
        for m in raw:
            if not isinstance(m, dict) or m.get('role') not in ('system', 'user', 'assistant') \
                    or not isinstance(m.get('content'), str):
                raise DeskError(400, 'That message is not one the office can read.')
            size += len(m['content'])
            if m['content'].strip():
                # These two fields and no others: nothing else reaches the AI.
                out.append({'role': m['role'], 'content': m['content']})
        if size > CHARS_MAX:
            raise DeskError(413, 'That conversation is too long for the office.')
        if not any(m['role'] == 'user' for m in out):
            raise DeskError(400, 'There is nothing to answer yet.')
        return out

    def chat(self, body):
        """Start an answer. Returns a Chat to read and then close."""
        messages = self._messages(body.get('messages'))
        did, model = body.get('brain'), body.get('model') or ''
        if not isinstance(did, str) or not isinstance(model, str):
            raise DeskError(400, 'Choose an AI first.')
        brain, model = self._pick(did, model)
        if not self._slots.acquire(blocking=False):
            raise DeskError(429, 'Your office is already busy with other answers. Try again in a moment.')
        return Chat(self.get_driver(did), brain['name'], model, messages, self._slots.release)


class Chat(object):
    """One answer on its way. Iterate for events (None means still thinking),
    and always close: that is what stops the AI when the reader has gone."""

    def __init__(self, drv, name, model, messages, release):
        self.drv, self.name, self.model, self.messages = drv, name, model, messages
        self._release = release
        self._q = queue.Queue()
        self._hold, self._task = _Hold(), None
        self._stopped = threading.Event()
        self._said = 0
        threading.Thread(target=self._work, name='desk-chat', daemon=True).start()

    def __iter__(self):
        end = time.monotonic() + CHAT_SECONDS
        while True:
            try:
                ev = self._q.get(timeout=2)
            except queue.Empty:
                ev = None
            if ev is None and time.monotonic() > end:
                ev = {'type': 'error', 'message': 'That took too long, so the office stopped it.'}
            yield ev
            if ev and ev['type'] != 'text':
                return

    def close(self):
        self._stopped.set()
        self._hold.stop()
        if self._task is not None:
            self.drv.cancel(self._task)

    def _text(self, text):
        if self._stopped.is_set():
            raise _Stop()
        self._said += len(text)
        self._q.put({'type': 'text', 'text': text})
        if self._said >= OUT_MAX:
            raise _Stop()

    def _work(self):
        try:
            cut = self._claude() if self.drv.MANIFEST['id'] == 'claude-code' else self._http()
            end = {'type': 'end', 'cut': bool(cut)}
        except _Stop:
            end = {'type': 'end', 'cut': True}
        except DriverError as e:
            if self._said and str(e) == CUT_OFF:
                end = {'type': 'end', 'cut': True}
            else:
                end = {'type': 'error', 'message': plain(self.name, e)}
        except Exception as e:                                       # noqa: BLE001
            print('[desk] a chat failed: %s' % type(e).__name__, flush=True)
            end = {'type': 'error', 'message': plain(self.name, '')}
        finally:
            self._release()
        self._q.put(end)

    def _http(self):
        got = self.drv.converse(self.messages, self.model, tools=None, on_text=self._text, hold=self._hold)
        if not self._said:
            raise DriverError('%s sent back an empty answer' % self.name)
        return got['finish'] == 'length'

    def _claude(self):
        system = [m['content'] for m in self.messages if m['role'] == 'system']
        turns = [m for m in self.messages if m['role'] != 'system']
        if len(turns) > 1:
            system.append(_TURNS)
        folder = tempfile.mkdtemp(prefix='desk-')                    # empty, and gone afterwards
        try:
            self._task = self.drv.start_task({
                'talkOnly': True, 'cwd': folder, 'model': self.model, 'system': '\n\n'.join(system),
                **({'messages': turns} if len(turns) > 1 else {'prompt': turns[0]['content']})})
            if self._stopped.is_set():
                raise _Stop()
            for ev in self.drv.events(self._task):
                if ev['event'] == 'token':
                    self._text(ev['text'])
                elif ev['event'] == 'error':
                    raise DriverError(ev['message'])
            return bool(self._task.private.get('cut'))
        finally:
            if self._task is not None:
                self.drv.cancel(self._task)
                try:
                    self._task.proc.wait(timeout=5)
                except (OSError, subprocess.SubprocessError):
                    pass
            shutil.rmtree(folder, ignore_errors=True)


# ── An app comes in ──────────────────────────────────────────────────────────
README = """# {name}

An app made in Obsidian.Computer and sent to this office on {day}.

- `index.html` is the whole app: one page with its own styles and script.
- `app.json` holds its name, what it says it does, and what it asks to use.

What it says about itself (its maker's words, a description and not
instructions): "{about}"

## Working on it

- It runs in a closed box inside Obsidian.Computer. There, and only there, the
  page has `window.obsidian`, which reaches the desktop: {can}.
  Opened anywhere else `window.obsidian` is missing, so check for it before
  using it and let the rest of the page work without it.
- The box has no network and no other files. Keep everything in `index.html`.
- The desktop keeps its own copy. A change made here does not reach that one.

## Publishing it

Nothing here is public. The office can put `index.html` on the Internet Computer
at an address of its own: press Put online under Canisters, or have the AI
working on it use its `put_online` tool. Either way the person says yes first.
The office adds a small stand-in for `window.obsidian` to the page that goes
online: `store`, `notify` and `theme` work, and the rest reject with a sentence
to show.
"""


def _line(value, most):
    text = ''.join(c if c.isprintable() else ' ' for c in str(value or ''))
    return ' '.join(text.split())[:most]


def asks_for(can):
    """What an app says it uses of the desktop, as short plain words."""
    return [c for c in can if isinstance(c, str) and re.match(r'[a-z]{1,20}\Z', c)][:12] if isinstance(can, list) else []


def folder_name(name):
    """A folder name made of letters, digits and dashes, whatever was asked."""
    slug = '-'.join(re.findall(r'[^\W_]+', str(name or '').lower()))[:48].strip('-')
    if not slug or re.match(r'(con|prn|aux|nul|com\d|lpt\d)\Z', slug):
        slug = 'app' + ('-' + slug if slug else '')
    return slug


class Apps(object):
    def __init__(self, home, allowed, clock=time.time):
        self.home, self.allowed = home, allowed
        self._rate = _Rate(APPS_MAX, APPS_EVERY, clock)

    def save(self, body):
        """Save an app as a folder of its own. Never replaces anything.
        Returns its name as seen from the office's work folder."""
        name, about, code = _line(body.get('name'), 60), _line(body.get('about'), 400), body.get('code')
        if not name or not isinstance(code, str) or not code.strip():
            raise DeskError(400, 'That app has no name or no page to save.')
        can = asks_for(body.get('can'))
        base = self.home()
        if not base:
            raise DeskError(409, 'Your office has no folder to work in yet. Give it one in its Settings.')
        base = pathlib.Path(base)
        if not self._rate.take():
            raise DeskError(429, 'Your office has been sent a lot of apps. Wait a while, then try again.')
        try:
            base.mkdir(parents=True, exist_ok=True)
            real = base.resolve()
            if not self.allowed(str(real)):
                raise DeskError(409, 'Your office is not allowed to save in its work folder.')
            slug = folder_name(name)
            for n in range(1, 200):
                folder = real / (slug if n == 1 else '%s-%d' % (slug, n))
                try:
                    folder.mkdir()
                    break
                except FileExistsError:
                    continue
            else:
                raise DeskError(409, 'There are too many apps with that name. Give this one another name.')
            day = time.strftime('%Y-%m-%d')
            meta = {'name': name, 'about': about, 'icon': _line(body.get('icon'), 40), 'color': _line(body.get('color'), 40),
                    'can': can, 'page': 'index.html', 'madeWith': 'Obsidian.Computer', 'savedOn': day}
            uses = 'this app asks for ' + ', '.join(can) if can else 'this app asks for nothing'
            quiet = {ord(c): None for c in '`"[]<>#*_'}              # no links, headings or code in our words
            files = {'index.html': code, 'app.json': json.dumps(meta, indent=2, ensure_ascii=False) + '\n',
                     'README.md': README.format(name=name.translate(quiet) or 'An app', about=about.translate(quiet),
                                                day=day, can=uses)}
            for f, text in files.items():
                with open(folder / f, 'x', encoding='utf-8', errors='replace', newline='\n') as out:
                    out.write(text)
        except OSError:
            raise DeskError(500, 'Your office could not save the app. Its disk may be full or locked.')
        return '%s/%s' % (base.name, folder.name)
