"""Apps that are online on the Internet Computer, and putting one there.

Two ways to know what can go online, and the first that is here is used:

  1. the office's own app records (icp_apps.py, when this office has it): it
     copies the app before it asks and puts that copy online, so what runs is
     what was shown;
  2. otherwise, projects in the person's own folders that carry an `icp.yaml`
     (or the older `dfx.json`, which is listed and explained, not run).

Either way "Put online" asks the `publish` door first, and then runs `icp`, the
Internet Computer's own tool, signed in by the member in their own terminal.
The office never makes, reads or asks for that sign-in. Without the tool, or
without a sign-in, it says so and stops.

A project that sits in a coworker's room is listed, and is not put online from
there: its build steps would run next to the member's sign-in, outside the
room. Keep the room's changes first.

Cycles are what an app on the Internet Computer pays with to stay online. They
are read with the member's own tool (only an app's owner may read them), and
the screen warns before they run dry.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import cos

TRILLION = 10 ** 12
CYCLES_EACH = 2 * TRILLION
WARN_DAYS = 30
STATUS_FRESH_S = 300
DEPLOY_S = 15 * 60
_FRONTS = ('web', 'frontend', 'site', 'www', 'assets', 'app')
_SECRET_ENV = re.compile(r'KEY|TOKEN|SECRET|PASSWORD|PASSPHRASE|CREDENTIAL', re.I)
_ID = re.compile(r'^[a-z0-9]{5}(-[a-z0-9]{3,5}){1,10}$')


def trillions(n):
    t = n / float(TRILLION)
    return ('%.1f' % t if t < 100 else '%d' % t) + ' trillion'


def cycles_view(cycles, burn_per_day, freeze_days, what='it'):
    """Cycles in words, with the warning. `burn_per_day` and `freeze_days` may be unknown."""
    out = {'amount': cycles, 'trillions': round(cycles / float(TRILLION), 2), 'days': None, 'low': False}
    if burn_per_day:
        days = int(cycles // burn_per_day) - int(freeze_days or 0)
        out['days'] = max(days, 0)
        out['low'] = days < WARN_DAYS
        if days <= 0:
            out['text'] = '%s cycles left, which is under what it must keep in reserve. Add cycles now, or %s stops answering.' % (trillions(cycles), what)
        elif out['low']:
            out['text'] = '%s cycles left: about %d days before %s stops. Cycles pay for keeping it online, so add some soon.' % (trillions(cycles), days, what)
        elif days > 730:
            out['text'] = '%s cycles, enough to stay online for years.' % trillions(cycles)
        else:
            out['text'] = '%s cycles, enough to stay online for about %d days.' % (trillions(cycles), days)
    else:
        out['low'] = cycles < TRILLION // 2
        out['text'] = ('%s cycles left to pay for running %s. That is low: add some soon.' if out['low'] else '%s cycles to pay for running %s.') % (trillions(cycles), what)
    return out


def _app_id(folder):
    return 'app_' + hashlib.sha1(folder.encode('utf-8')).hexdigest()[:12]


def _why(err):
    """What the tool said, short enough to read."""
    lines = [l.strip() for l in str(err or '').splitlines() if l.strip()]
    said = next((l for l in lines if l.lower().startswith('error')), lines[-1] if lines else '')
    said = re.sub(r'^error:?\s*', '', said, flags=re.I)[:240]
    return 'The icp tool stopped: %s' % said if said else 'The icp tool stopped without saying why. Try it in your own terminal.'


class Online(object):
    def __init__(self, kernel, folder, environ=os.environ):
        self.kernel = kernel
        self.dir = os.path.join(str(folder), 'online')
        os.makedirs(self.dir, exist_ok=True)
        self.environ = environ
        self.lock = threading.RLock()
        self.going = {}                 # app id -> {'state', 'why'}
        self.status = {}                # canister id -> (at, cycles view or None)
        self._tool = None               # (at, answer)
        self.warned = {}

    def stop(self):
        pass

    # -- which network ---------------------------------------------------------
    def env(self):
        return (self.environ.get('CAFRESOHQ_ICP_ENVIRONMENT') or 'ic').strip() or 'ic'

    def local(self):
        return self.env() != 'ic'

    # -- the member's own tool -------------------------------------------------
    def _icp(self, args, cwd=None, timeout=60):
        exe = shutil.which('icp', path=self.environ.get('PATH'))
        if not exe:
            raise cos.Problem('The Internet Computer\'s tool, icp, is not on this computer.', 409)
        env = {k: v for k, v in self.environ.items() if not _SECRET_ENV.search(k) and (not k.startswith('ICP_') or k == 'ICP_HOME')}
        env.update(DO_NOT_TRACK='1', NO_COLOR='1')
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            try:
                p = subprocess.Popen([exe] + list(args), cwd=str(cwd or self.dir), env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=err)
            except OSError:
                raise cos.Problem('The icp tool could not start. Try it in your own terminal.', 409)
            try:
                p.wait(timeout)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
                raise cos.Problem('The icp tool did not finish in time. It may be waiting for a password: open it in your own terminal and check.', 504)
            out.seek(0)
            err.seek(0)
            return p.returncode, out.read().decode('utf-8', 'replace'), err.read().decode('utf-8', 'replace')

    def tool(self, fresh=False):
        """Can this computer put apps online? {ok, why, who, steps}"""
        with self.lock:
            if not fresh and self._tool and time.time() - self._tool[0] < 60:
                return self._tool[1]
        steps = [{'title': 'Install the Internet Computer\'s tool', 'text': 'In your own terminal. It is published by the people who build the Internet Computer.',
                  'command': 'npm install -g @icp-sdk/icp-cli'},
                 {'title': 'Sign in to it', 'text': 'Make an identity of your own and choose it. The office never sees it; it only asks the tool to act after your yes.',
                  'command': 'icp identity new me && icp identity default me'}]
        out = {'ok': False, 'who': '', 'why': '', 'steps': steps}
        try:
            code, name, _ = self._icp(['identity', 'default'], timeout=20)
            name = name.strip()
            if code or not re.match(r'^[\w.@-]{1,100}$', name):
                out.update(why='The icp tool did not say who it is signed in as. Check it in your own terminal.', steps=steps[1:])
            elif name == 'anonymous' and not self.local():
                out.update(why='The icp tool is on this computer but nobody is signed in to it.', steps=steps[1:])
            else:
                out.update(ok=True, who=name, steps=[])
        except cos.Problem as e:
            out['why'] = str(e)
        with self.lock:
            self._tool = (time.time(), out)
        return out

    # -- what can go online ----------------------------------------------------
    def _office_apps(self):
        """The office's own app records, when this office has them."""
        apps = getattr(self.kernel.office, 'icp_apps', None)
        if apps is not None:
            return apps
        mod = sys.modules.get('icp_apps')
        if mod is None:
            return None
        for holder in (sys.modules.get('serve'), sys.modules.get('__main__')):
            for v in list(vars(holder).values()) if holder else []:
                if isinstance(v, mod.IcpApps):
                    return v
        return None

    def through(self):
        return 'office' if self._office_apps() is not None else 'folders'

    def _records(self):
        try:
            with open(os.path.join(self.dir, 'apps.json'), encoding='utf-8') as f:
                doc = json.load(f)
            return doc if isinstance(doc, dict) else {}
        except (OSError, ValueError):
            return {}

    def _record(self, aid, **fields):
        with self.lock:
            doc = self._records()
            doc.setdefault(aid, {}).update(fields)
            tmp = os.path.join(self.dir, 'apps.json.new')
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(doc, f, indent=1)
            os.replace(tmp, os.path.join(self.dir, 'apps.json'))

    def _projects(self):
        """(folder, room id or '') for every project that carries icp.yaml or dfx.json."""
        found, seen = [], set()

        def look(folder, room=''):
            try:
                real = os.path.realpath(folder)
                if real in seen or not os.path.isdir(real):
                    return
                if os.path.isfile(os.path.join(real, 'icp.yaml')) or os.path.isfile(os.path.join(real, 'dfx.json')):
                    seen.add(real)
                    found.append((real, room))
            except OSError:
                pass

        dirs = []
        try:
            dirs = list(self.kernel.office.allowed_dirs() or []) if self.kernel.office.allowed_dirs else []
        except Exception:                                   # noqa: BLE001
            dirs = []
        for d in dirs[:40]:
            look(d)
            try:
                kids = sorted(os.listdir(d))[:300]
            except OSError:
                kids = []
            for k in kids:
                if not k.startswith('.') and k != 'node_modules':
                    look(os.path.join(d, k))
        rooms = self.kernel.piece('rooms')
        if rooms is not None:
            try:
                for r in rooms.all(self.kernel):
                    if r.get('state') in ('thrown_away', 'kept'):
                        continue
                    p = rooms.path(self.kernel, r['id'])
                    if p:
                        look(p, r['id'])
            except Exception:                               # noqa: BLE001
                pass
        return found

    def _ids(self, folder):
        """Which canisters a project already has on this network, from the tools' own records."""
        env = self.env()
        for sub in ('data', 'cache'):
            try:
                with open(os.path.join(folder, '.icp', sub, 'mappings', env + '.ids.json'), encoding='utf-8') as f:
                    doc = json.load(f)
                if isinstance(doc, dict) and doc:
                    return {str(k): str(v) for k, v in doc.items() if _ID.match(str(v))}
            except (OSError, ValueError):
                pass
        for path, net in ((os.path.join(folder, 'canister_ids.json'), 'ic'), (os.path.join(folder, '.dfx', 'local', 'canister_ids.json'), 'local')):
            if (net == 'ic') != (env == 'ic'):
                continue
            try:
                with open(path, encoding='utf-8') as f:
                    doc = json.load(f)
                ids = {str(k): str(v.get(net)) for k, v in doc.items() if isinstance(v, dict) and _ID.match(str(v.get(net) or ''))}
                if ids:
                    return ids
            except (OSError, ValueError):
                pass
        return {}

    def _address(self, ids, rec):
        if rec.get('url'):
            return rec['url']
        if not ids or self.local():
            return ''
        front = next((ids[n] for n in ids if n.lower() in _FRONTS or n.lower().endswith('_frontend')), None) or sorted(ids.values())[0]
        return 'https://%s.icp0.io' % front

    def _cycles(self, folder, ids, name):
        """The least any part of the app has left, read with the member's own tool."""
        worst = None
        for cid in sorted(ids.values())[:6]:
            with self.lock:
                had = self.status.get(cid)
            if had is None or time.time() - had[0] > STATUS_FRESH_S:
                view = None
                try:
                    args = ['canister', 'status', cid, '--json'] + (['-e', self.env()] if os.path.isfile(os.path.join(folder, 'icp.yaml')) else ['-n', 'ic'])
                    code, out, _ = self._icp(args, cwd=folder, timeout=25)
                    if code == 0:
                        doc = json.loads(out)
                        n = lambda v: int(re.sub(r'\D', '', str(v)) or 0)     # noqa: E731
                        view = cycles_view(n(doc.get('cycles')), n(doc.get('idle_cycles_burned_per_day')),
                                           n((doc.get('settings') or {}).get('freezing_threshold')) // 86400, name)
                except (cos.Problem, ValueError):
                    view = None
                with self.lock:
                    had = self.status[cid] = (time.time(), view)
            v = had[1]
            if v and (worst is None or (v['days'] if v['days'] is not None else 10 ** 9) < (worst['days'] if worst['days'] is not None else 10 ** 9)):
                worst = v
        return worst

    def _folder_apps(self, tool):
        recs = self._records()
        apps = []
        for folder, room in self._projects():
            aid = _app_id(folder)
            rec = recs.get(aid) or {}
            name = rec.get('name') or os.path.basename(folder.rstrip('/\\')) or 'An app'
            modern = os.path.isfile(os.path.join(folder, 'icp.yaml'))
            ids = self._ids(folder)
            going = self.going.get(aid)
            app = {'id': aid, 'name': name, 'where': 'In a coworker\'s room' if room else 'In your folder %s' % os.path.basename(os.path.dirname(folder)),
                   'room': room, 'parts': sorted(ids), 'address': self._address(ids, rec), 'at': rec.get('at') or 0, 'error': '', 'cycles': None,
                   'can': False, 'why': '', '_folder': folder}
            if going:
                app['state'], app['asking'] = going['state'], going.get('title', '')
            elif rec.get('error'):
                app['state'], app['error'] = 'failed', rec['error']
            else:
                app['state'] = 'online' if ids else 'not_online'
            if room:
                app['state'] = 'in_a_room' if app['state'] == 'not_online' else app['state']
                app['why'] = 'This is still in a coworker\'s room. Keep the room\'s changes first; then it can go online from your own folder.'
            elif not modern:
                app['why'] = 'This project is set up for the older dfx tool. Give it an icp.yaml and it can go online from here.'
            elif not tool['ok']:
                app['why'] = tool['why']
            elif not going:
                app['can'] = True
            if ids and tool['ok'] and not going and not room:       # its icp.yaml names the server that is asked
                app['cycles'] = self._cycles(folder, ids, name)
            apps.append(app)
        return apps

    def app_of(self, folder):
        folder = os.path.realpath(folder)
        office = self._office_apps()
        made = office.of_folder(folder) if office is not None else None
        if made:
            return made['id']
        if any(os.path.isfile(os.path.join(folder, n)) for n in ('icp.yaml', 'dfx.json')):
            return _app_id(folder)
        return ''

    def new_app(self, name, files):
        office = self._office_apps()
        if office is None:
            raise cos.Problem('This office cannot make apps yet. Update CafresoHQ and try again.', 409)
        code, body = office.make({'name': name, 'files': files})
        if code != 201:
            raise cos.Problem(body.get('error') or 'The app could not be made.')
        return body['folder']

    def _all(self, tool):
        """The apps this office made, then the person's own projects with an icp.yaml."""
        office = self._office_apps()
        made = []
        if office is not None:
            try:
                made = self._office_view(office, tool)
            except Exception as e:                          # noqa: BLE001
                print('[chain] the office\'s own apps could not be read: %s' % e, flush=True)
        theirs = {os.path.realpath(a['_folder']) for a in made}
        return made + [a for a in self._folder_apps(tool) if a['_folder'] not in theirs]

    def _office_view(self, apps, tool):
        out = []
        for a in apps.list():
            state = {'live': 'online', 'draft': 'not_online', 'building': 'being_built', 'waiting': 'waiting', 'deploying': 'going_online',
                     'checking': 'going_online', 'failed': 'failed'}.get(a.get('state'), 'not_online')
            going = self.going.get(a['id'])
            ids = a.get('canisters') or {}
            out.append({'id': a['id'], 'name': a['name'], 'where': 'Made in this office', 'room': '', 'parts': sorted(ids), 'address': a.get('url') or '',
                        'at': int((a.get('liveAt') or 0) * 1000), 'error': a.get('error') or '', 'state': state,
                        'cycles': self._cycles(a['folder'], ids, a['name']) if ids and tool['ok'] and a.get('network') == 'ic' else None,
                        'can': tool['ok'] and state in ('online', 'not_online', 'failed'),
                        'why': '' if tool['ok'] else tool['why'], '_folder': a['folder'], '_made': True})
            if going:
                out[-1].update(state=going['state'], asking=going.get('title', ''), can=False)
        return out

    def view(self, fresh=False):
        tool = self.tool(fresh)
        apps = self._all(tool)
        self._warn(apps)
        apps.sort(key=lambda a: (a['state'] not in ('waiting', 'going_online'), not (a['cycles'] or {}).get('low'), a['name'].lower()))
        return {'tool': tool, 'through': self.through(),
                'network': 'test' if self.local() else 'ic',
                'apps': [{k: v for k, v in a.items() if not k.startswith('_')} for a in apps]}

    def _warn(self, apps):
        """One warning a day for each app that is running low."""
        day = time.strftime('%Y-%m-%d')
        for a in apps:
            if (a.get('cycles') or {}).get('low') and self.warned.get(a['id']) != day:
                self.warned[a['id']] = day
                self.kernel.emit('app.cycles_low', '%s is running low. %s' % (a['name'], a['cycles']['text']), app='online', notify=True, tone='warn', name=a['name'])

    # -- putting one online ----------------------------------------------------
    def put_online(self, aid):
        """From a button: answers at once. The door, then the member's own tool, in a thread."""
        tool = self.tool(True)
        if not tool['ok']:
            raise cos.Problem(tool['why'] or 'The icp tool is not ready on this computer.', 409)
        app = next((a for a in self._all(tool) if a['id'] == aid), None)
        if app is None:
            raise cos.Problem('That app has gone.', 404)
        with self.lock:
            if aid in self.going:
                raise cos.Problem('%s is already on its way.' % app['name'], 409)
            if not app['can']:
                raise cos.Problem(app['why'] or '%s cannot go online from here yet.' % app['name'], 409)
            self.going[aid] = {'state': 'waiting'}
        threading.Thread(target=self._go, name='online-' + aid, args=(app, tool, self._office_apps() if app.get('_made') else None), daemon=True).start()
        return dict({k: v for k, v in app.items() if not k.startswith('_')}, state='waiting', can=False)

    def _go(self, app, tool, office):
        aid, name, error, url, said_no = app['id'], app['name'], '', '', [False]
        try:
            doors = self.kernel.piece('doors')
            if doors is None:
                raise cos.Problem('Nobody can be asked here, so nothing went online.')
            again = app['state'] == 'online'
            title = ('Put the new version of %s online' if again else 'Put %s online') % name
            self.going[aid] = {'state': 'waiting', 'title': title}

            def ask(summary='', shown=None):
                detail = [str(summary)] if summary else []
                detail.append('It goes to %s with your own icp sign-in, "%s". Anyone with the address can open it.'
                              % ('a test network on this computer' if self.local() else 'the Internet Computer', tool['who']))
                if office is None:
                    detail.append('This runs the project\'s own build steps on this computer.')
                    if not again:
                        detail.append('Each new part is given %s cycles from your balance to run on.' % trillions(CYCLES_EACH))
                d = doors.ask(self.kernel, 'publish', title, detail='\n'.join(detail), target=app['_folder'])
                if not d.allowed:
                    said_no[0] = True
                    raise cos.Problem(d.reason or 'You said no, so nothing went online.')

            if office is not None:
                mod = sys.modules['icp_apps']

                def office_ask(summary, shown):
                    try:
                        ask(summary, shown)
                    except cos.Problem as e:
                        raise mod.Refused(str(e))
                try:
                    done = office.deploy(aid, ask=office_ask)
                except mod.Refused as e:
                    raise cos.Problem(str(e))
                url = done.get('url') or ''
            else:
                ask()
                self.going[aid] = {'state': 'going_online', 'title': ''}
                code, out, err = self._icp(['deploy', '--json', '-e', self.env(), '--cycles', str(CYCLES_EACH), '--identity', tool['who']],
                                           cwd=app['_folder'], timeout=DEPLOY_S)
                if code:
                    raise cos.Problem(_why(err))
                try:
                    parts = json.loads(out.strip().splitlines()[-1])['canisters']
                    front = next((c for c in parts if c['name'].lower() in _FRONTS or c['name'].lower().endswith('_frontend')), parts[0])
                    url = front.get('url') or ''
                    if not self.local():
                        url = 'https://%s.icp0.io' % front['canister_id']
                except (ValueError, KeyError, IndexError, TypeError):
                    raise cos.Problem('The icp tool finished without saying where the app is. Look at it in your own terminal.')
                self._record(aid, name=name, url=url, at=int(time.time() * 1000), error='')
            with self.lock:
                self.status.clear()
            self.kernel.emit('app.put_online', '%s is online.' % name, app='online', notify=True, tone='good', name=name, address=url,
                             network='test' if self.local() else 'ic')
        except cos.Problem as e:
            error = str(e)
        except Exception:                                   # noqa: BLE001
            error = 'Something went wrong in the office before anything went online. Try again.'
        finally:
            with self.lock:
                self.going.pop(aid, None)
            if error:
                if office is None:
                    self._record(aid, name=name, error='' if said_no[0] else error)
                self.kernel.emit('app.not_online', '%s did not go online. %s' % (name, error), app='online', notify=True, tone='warn', name=name)
