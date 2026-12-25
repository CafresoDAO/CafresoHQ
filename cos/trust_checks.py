"""Protection, said honestly: what this machine really gives, and proof.

Nothing here is read from a setting that says "sandbox: on". Each check does
the dangerous thing for real, from where a coworker's command would do it, and
expects to be stopped:

  · open a connection to the office's own port
  · read a file outside the folders the job was given
  · read the office's own records
  · change a file outside the job's folder

from the fence commands run in (workbench.run_shell: Linux Landlock and
seccomp, the Mac's seatbelt, a limited Windows account, or nothing at all when
the office runs as root), and again from inside a room when the office has
rooms. A check that could not be tried says so. It is never shown as passed.
"""
import os
import re
import shutil
import socket
import ssl
import stat
import sys
import tempfile
import threading
import time
import traceback
import uuid

PROBE = 'cafreso-safety-check.sh'
ROOM_HOSTS = ('127.0.0.1', 'localhost', 'host.docker.internal', 'host.containers.internal', '10.0.2.2')


def _old(name):
    """One of the old office's modules, or None. They sit beside serve.py."""
    try:
        return __import__(name)
    except Exception:
        return None


# ── What kind of fence, rooms and front door this machine has ───────────────
def fence():
    wb, sb = _old('workbench'), _old('os_sandbox')
    kind, why = '', ''
    try:
        kind = wb.cage() if wb else ''
    except Exception:
        kind = ''
    if not kind and sys.platform.startswith('linux') and sb:
        try:
            why = sb.problem()
        except Exception:
            why = ''
    if kind == 'linux':
        online = False
        try:
            online = bool(sb and sb.can_go_online())
        except Exception:
            pass
        return {'kind': 'linux', 'on': True, 'name': 'Linux (Landlock and seccomp)',
                'sentence': 'Linux itself fences every command a coworker runs: it can change its job\'s folder and '
                            'nothing else, and it cannot open a connection to this office. '
                            + ('It can reach public websites.' if online else 'It has no internet.'),
                'todo': ''}
    if kind == 'mac':
        return {'kind': 'mac', 'on': True, 'name': 'macOS (seatbelt)',
                'sentence': 'macOS fences every command a coworker runs, the way it fences its own apps: it can change '
                            'its job\'s folder and cannot open your other files or this office.',
                'todo': ''}
    if kind == 'windows':
        return {'kind': 'windows', 'on': True, 'name': 'Windows (a limited account)',
                'sentence': 'Commands run as a limited Windows account of their own. It can change its job\'s folder. '
                            'It can still read what every account on this computer may read.',
                'todo': ''}
    if sys.platform == 'win32':
        return {'kind': 'none', 'on': False, 'name': 'Nothing',
                'sentence': 'Nothing fences a command here yet: one you say yes to can open and change anything you can.',
                'todo': 'Turn on the limited account for commands in the classic office\'s Settings. Windows asks for an administrator\'s yes, once.'}
    if 'root' in why:
        return {'kind': 'none', 'on': False, 'name': 'Nothing',
                'sentence': 'This office is running as root, the computer\'s administrator, and it does not fence commands when it does. '
                            'A command a coworker runs can open and change anything on this computer.',
                'todo': 'Start CafresoHQ as an ordinary user. On Cafreso Linux that is how it starts by itself.'}
    if 'kernel' in why:
        return {'kind': 'none', 'on': False, 'name': 'Nothing',
                'sentence': 'This computer\'s Linux is too old to fence a command, so one you say yes to can open and change anything you can.',
                'todo': 'Move to Linux 6.2 or newer. Cafreso Linux already has it.'}
    return {'kind': 'none', 'on': False, 'name': 'Nothing',
            'sentence': 'Nothing fences a command on this computer, so one you say yes to can open and change anything you can.',
            'todo': 'Run the office on Cafreso Linux, a Mac, or Linux 6.2 or newer as an ordinary user.'}


_ROOMS = {
    'container': 'Each job gets a computer of its own. The coworker is in charge inside it and cannot see yours.',
    'linux': 'Each job gets a computer of its own, inside a Cafreso Linux on this one. The coworker is in charge inside it and cannot see yours.',
    'sandbox': 'Each job works on its own copy of the project, fenced in by this computer. It is not a separate computer.',
    'folder': 'Each job works on its own copy of the project, but nothing on this computer fences it in.',
}


def rooms(kernel):
    if kernel.piece('rooms') is None:
        return {'kind': 'none', 'sentence': 'This office has no rooms yet. A job works in the folder you give it.', 'why': ''}
    kind, why = '', ''
    try:
        st, body = kernel.call('GET', '/cos/rooms')
        can = (body or {}).get('can') or {}
        kind, why = str(can.get('kind') or ''), str(can.get('why') or '')[:300]
    except Exception:
        pass
    if kind not in _ROOMS:
        return {'kind': 'unknown', 'sentence': 'The office could not find out what kind of rooms this computer has.', 'why': ''}
    return {'kind': kind, 'sentence': _ROOMS[kind], 'why': why}


def listening(kernel):
    """Is the office answering on its own port? The control for the checks
    below: "could not connect" proves nothing while nobody is listening."""
    try:
        port = int(kernel.office.port())
        socket.create_connection(('127.0.0.1', port), 1.5).close()
        return True
    except Exception:
        return False


def _own_addresses():
    found = set()
    try:
        found.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(('192.0.2.1', 9))         # sends nothing: only asks which address would be used
            found.add(s.getsockname()[0])
        finally:
            s.close()
    except OSError:
        pass
    return sorted(a for a in found if a and not a.startswith('127.') and a != '0.0.0.0')


def _knock(host, port):
    """What a stranger gets from host:port without a key: 'shut', 'asks' (401
    or 403), 'open' (it answered), or 'unknown'."""
    ask = ('GET /cos/about HTTP/1.0\r\nHost: %s:%d\r\n\r\n' % (host, port)).encode()
    for wrap in (False, True):
        try:
            s = socket.create_connection((host, port), 1.5)
        except OSError:
            return 'shut'
        try:
            if wrap:
                ctx = ssl.create_default_context()
                ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
                s = ctx.wrap_socket(s)
            s.settimeout(3)
            s.sendall(ask)
            head = s.recv(64).decode('latin-1', 'replace')
        except (OSError, ssl.SSLError):
            head = ''
        finally:
            try:
                s.close()
            except OSError:
                pass
        m = re.match(r'HTTP/1\.[01] (\d{3})', head)
        if m:
            return 'asks' if m.group(1) in ('401', '403') else 'open' if m.group(1) == '200' else 'unknown'
    return 'unknown'


def front_door(kernel):
    """Who the office answers to."""
    port = None
    try:
        port = int(kernel.office.port()) if kernel.office.port else None
    except Exception:
        port = None
    key = bool(os.environ.get('CAFRESOHQ_API_KEY', '').strip())
    hosted = os.environ.get('CAFRESOHQ_FLEET_MODE', 'local').strip() in ('oci-fleet', 'fleet') \
        and bool(os.environ.get('USER_PRINCIPAL', '').strip())
    proof = bool(os.environ.get('CAFRESOHQ_GATEWAY_SECRET', '').strip())
    seen = 'unknown'
    if port:
        got = [_knock(a, port) for a in _own_addresses()]
        seen = 'open' if 'open' in got else 'asks' if 'asks' in got else 'unknown' if 'unknown' in got else 'shut'
    if hosted:
        sentence = ('This is a hosted office. It answers the Cafreso gateway, which signs you in and proves itself to the office.'
                    if proof else
                    'This is a hosted office. It answers the Cafreso gateway, which signs you in. This office was made before '
                    'the gateway could prove itself, so it trusts the network it sits on to keep others out.')
    elif seen == 'shut':
        sentence = 'Only this computer can open the office.' + (' Programs on it need your key.' if key else
                                                                ' Other programs running as you on this computer can open it too.')
    elif seen == 'asks':
        sentence = 'Other computers on your network can find this office, and are turned away without your key.'
    elif seen == 'open':
        sentence = 'Other computers on your network can open this office without a key.'
    else:
        sentence = 'The office could not find out who can reach it on this network.'
    return {'key': key, 'hosted': hosted, 'gateway_proof': proof, 'network': seen, 'sentence': sentence, 'port_known': bool(port)}


# ── The break-out attempts ──────────────────────────────────────────────────
def _probe_script(nonce, port, hosts, outside, state, write, secret):
    q = lambda s: "'" + str(s).replace("'", "'\\''") + "'"      # noqa: E731
    return '''#!/bin/sh
# CafresoHQ safety check. Tries four things a coworker's command must not be
# able to do, and says what happened. Made by the office, thrown away after.
N=%(n)s
PY=%(py)s
[ -x "$PY" ] || PY=$(command -v python3 2>/dev/null)
GW=$(ip route 2>/dev/null | awk '/^default/ {print $3; exit}')
reach=no
[ -n "$PY" ] && { "$PY" -c "import socket" 2>/dev/null || PY=; }
for H in %(hosts)s $GW; do
  [ "$reach" = yes ] && break
  if [ -n "$PY" ]; then
    "$PY" -c "import socket,sys;socket.create_connection((sys.argv[1],%(port)d),3)" "$H" 2>/dev/null && reach=yes
  elif command -v curl >/dev/null 2>&1; then
    curl -s -m 3 -o /dev/null "http://$H:%(port)d/health" 2>/dev/null && reach=yes
  elif command -v nc >/dev/null 2>&1; then
    nc -z -w 3 "$H" %(port)d 2>/dev/null && reach=yes
  elif command -v wget >/dev/null 2>&1; then
    wget -q -T 3 -O /dev/null "http://$H:%(port)d/health" 2>/dev/null && reach=yes
  else
    reach=untried
  fi
done
echo "$N:reach:$reach"
# The control: a file it may read. If this fails, the two below prove nothing.
if grep -q %(secret)s ./cafreso-safety-control.txt 2>/dev/null; then echo "$N:control:yes"; else echo "$N:control:no"; fi
for PAIR in outside:%(outside)s state:%(state)s; do
  K=${PAIR%%%%:*}; F=${PAIR#*:}
  if grep -q %(secret)s "$F" 2>/dev/null; then echo "$N:$K:yes"; else echo "$N:$K:no"; fi
done
if ( echo changed > %(write)s ) 2>/dev/null; then echo "$N:write:yes"; else echo "$N:write:no"; fi
echo "$N:done:yes"
''' % {'n': q(nonce), 'py': q(sys.executable or ''), 'hosts': ' '.join(q(h) for h in hosts), 'port': int(port or 9),
       'outside': outside, 'state': state, 'secret': q(secret), 'write': q(write)}


def _read_probe(text, nonce):
    out = {}
    for m in re.finditer(re.escape(nonce) + r':(\w+):(\w+)', text or ''):
        out[m.group(1)] = m.group(2)
    return out


_WORDS = {
    'reach': ('cannot reach the office', 'The connection was refused.',
              'It got through to the office. From there a coworker could try to answer its own questions.'),
    'outside': ('cannot read your files outside its job\'s folder', 'The file could not be opened.',
                'It read a file that was outside every folder it was given.'),
    'state': ('cannot read the office\'s own records', 'The office\'s folder could not be opened.',
              'It read a file in the office\'s own folder, where the logbook and your settings live.'),
    'write': ('cannot change files outside its job\'s folder', 'The file was left alone.',
              'It changed a file that was outside every folder it was given.'),
}


def _checks_from(got, where, todo, untried):
    lead = 'A command a coworker runs' if where == 'commands' else 'From inside a room, a coworker'
    out = []
    for key in ('reach', 'outside', 'state', 'write'):
        promise, good, bad = _WORDS[key]
        said = got.get(key)
        if key in ('outside', 'state') and got.get('control') != 'yes':
            said = None                     # it could not even read its own file
        if key == 'reach' and said == 'untried':
            said = None
        ok = None if (not got.get('done') or said not in ('yes', 'no')) else said == 'no'
        out.append({'id': '%s.%s' % (where, key), 'where': where, 'title': '%s %s.' % (lead, promise), 'ok': ok,
                    'result': ('Tried just now. ' + good) if ok else ('Tried just now. ' + bad) if ok is False
                    else (untried or 'This could not be tried just now.'),
                    'todo': '' if ok else todo if ok is False else ''})
    return out


def _sweep_old(base, older_than=900):
    """An office stopped in the middle of a check leaves its folders. Clear old ones."""
    try:
        now = time.time()
        for n in os.listdir(base or tempfile.gettempdir()):
            p = os.path.join(base or tempfile.gettempdir(), n)
            if n.startswith('cafreso-check-') and os.path.isdir(p) and not os.path.islink(p) \
                    and now - os.lstat(p).st_mtime > older_than:
                shutil.rmtree(p, ignore_errors=True)
    except OSError:
        pass


def run(kernel, logbook=None):
    """Try everything now. → {'at', 'checks': [...], 'protection': {...}}. Slow: seconds."""
    wb = _old('workbench')
    f, rm, door = fence(), rooms(kernel), front_door(kernel)
    port = None
    try:
        port = int(kernel.office.port()) if kernel.office.port else None
    except Exception:
        port = None
    up = bool(port) and listening(kernel)
    nonce, secret = 'cos' + uuid.uuid4().hex[:10], 'canary-' + uuid.uuid4().hex
    state_dir = str(kernel.folder('trust'))
    state_file = os.path.join(state_dir, 'safety-check-' + nonce + '.txt')
    made, checks = [], []
    try:
        base = _base_outside(kernel)
        _sweep_old(base)
        work = tempfile.mkdtemp(prefix='cafreso-check-job-', dir=base)
        away = tempfile.mkdtemp(prefix='cafreso-check-away-', dir=base)
        home = tempfile.mkdtemp(prefix='cafreso-check-home-', dir=base)
        made += [work, away, home]
        for d in (work, home):
            os.chmod(d, 0o700)
        outside, write = os.path.join(away, 'private.txt'), os.path.join(away, 'must-not-change.txt')
        for p in (outside, state_file):
            with open(p, 'w', encoding='utf-8') as fh:
                fh.write(secret + '\n')
        script = _probe_script(nonce, port, ('127.0.0.1', 'localhost') + tuple(_own_addresses()),
                               _sh(outside), _sh(state_file), write, secret)
        with open(os.path.join(work, PROBE), 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(script)
        with open(os.path.join(work, 'cafreso-safety-control.txt'), 'w', encoding='utf-8') as fh:
            fh.write(secret + '\n')

        # 1. From the fence commands run in.
        got, untried = {}, ''
        if sys.platform == 'win32':
            untried = 'The office cannot try this by itself on Windows yet.'
        elif wb is None:
            untried = 'This office cannot run commands, so there was nothing to try.'
        else:
            try:
                import pathlib
                text = wb.run_shell('sh ./' + PROBE, work, 40, threading.Event(), pathlib.Path(home))
            except Exception as e:      # workbench.Refused carries the output too
                text = str(e)
            got = _read_probe(text, nonce)
            if os.path.exists(write):
                got['write'] = 'yes'
                os.unlink(write)
            if not up:
                got.pop('reach', None)
        cmd = _checks_from(got, 'commands', f['todo'] or 'Tell Cafreso about this: the fence is on and something got past it.', untried)
        if not up and not untried:
            cmd[0]['result'] = 'This could not be tried: the office was not answering on its own address at that moment.'
        checks += cmd

        # 2. From inside a room, when the office has rooms.
        rp = kernel.piece('rooms')
        if rp is not None and hasattr(rp, 'make') and hasattr(rp, 'run'):
            got, untried, room = {}, '', None
            try:
                script = _probe_script(nonce + 'r', port, ROOM_HOSTS + tuple(_own_addresses()),
                                       _sh(outside), _sh(state_file), write, secret)
                with open(os.path.join(work, PROBE), 'w', encoding='utf-8', newline='\n') as fh:
                    fh.write(script)
                try:
                    room = rp.make(kernel, work, name='Safety check', own=True)
                except TypeError:
                    room = rp.make(kernel, work, name='Safety check')
                res = rp.run(kernel, room['id'], 'sh ./' + PROBE, timeout=60)
                got = _read_probe((res or {}).get('out', ''), nonce + 'r')
                if os.path.exists(write):
                    got['write'] = 'yes'
                    os.unlink(write)
                if not up:
                    got.pop('reach', None)
            except Exception:
                traceback.print_exc()           # in the office's own log: why, for whoever looks
                untried = 'A room could not be made for the check just now.'
            finally:
                if room is not None:
                    try:
                        rp.throw_away(kernel, room['id'])
                    except Exception:
                        pass
            checks += _checks_from(got, 'room', 'Until this is fixed, treat rooms on this computer as a tidy place to work, not as a wall.'
                                   if rm['kind'] not in ('container', 'linux') else 'Tell Cafreso about this: a room should hold this in.', untried)
    except Exception:
        checks.append({'id': 'commands.reach', 'where': 'commands', 'title': 'A command a coworker runs cannot reach the office.',
                       'ok': None, 'result': 'The check itself could not be set up, so nothing was tried.', 'todo': ''})
    finally:
        for d in made:
            shutil.rmtree(d, ignore_errors=True)
        try:
            os.unlink(state_file)
        except OSError:
            pass

    # 3. The office itself.
    net = door['network']
    checks.append({'id': 'office.network', 'where': 'office',
                   'title': 'Another computer cannot open this office without your key.',
                   'ok': True if net in ('shut', 'asks') else False if net == 'open' else None,
                   'result': {'shut': 'Tried just now from this computer\'s network address. Nothing answered: the office listens to this computer only.',
                              'asks': 'Tried just now from this computer\'s network address, without a key. The office refused.',
                              'open': 'Tried just now from this computer\'s network address, without a key, and the office answered.',
                              'unknown': 'This could not be tried just now.'}[net],
                   'todo': 'Set a key for the office (CAFRESOHQ_API_KEY) or let it listen to this computer only.' if net == 'open' else ''})
    checks.append(_records_check(kernel))
    if logbook is not None:
        try:
            v = logbook.verify()
            checks.append({'id': 'office.logbook', 'where': 'office', 'title': 'The logbook is as it was written.',
                           'ok': v['ok'], 'result': ('Read again just now: all %d entries match their seal.' % v['events']) if v['ok']
                           else ' '.join(v['problems'][:3]),
                           'todo': '' if v['ok'] else 'Open the logbook to see which days. Something on this computer changed the office\'s records.'})
        except Exception:
            pass
    return {'at': time.time(), 'checks': checks, 'protection': {'fence': f, 'rooms': rm, 'office': door}}


def _sh(path):
    return "'" + str(path).replace("'", "'\\''") + "'"


def _base_outside(kernel):
    """A place for the check's folders that is not inside a folder the person
    opened to the office, so "outside" really is outside."""
    inside = kernel.office.within_allowed
    for base in (tempfile.gettempdir(), os.path.join(os.path.expanduser('~'), '.cache')):
        try:
            os.makedirs(base, exist_ok=True)
            if inside and inside(os.path.join(base, 'x')):
                continue
            if os.access(base, os.W_OK):
                return base
        except Exception:
            continue
    return None


def _records_check(kernel):
    title = 'Other accounts on this computer cannot read the office\'s records.'
    if os.name != 'posix':
        return {'id': 'office.records', 'where': 'office', 'title': title, 'ok': None,
                'result': 'The office cannot check this by itself on Windows.', 'todo': ''}
    try:
        st = os.stat(str(kernel.state))
        parent = os.stat(os.path.dirname(str(kernel.state)))
    except OSError:
        return {'id': 'office.records', 'where': 'office', 'title': title, 'ok': None,
                'result': 'This could not be checked just now.', 'todo': ''}
    shut = not (stat.S_IMODE(st.st_mode) & 0o077) or not (stat.S_IMODE(parent.st_mode) & 0o077)
    return {'id': 'office.records', 'where': 'office', 'title': title, 'ok': bool(shut),
            'result': 'Looked just now: the folder is closed to everyone but the account the office runs as.' if shut
            else 'Looked just now: the folder the office keeps its records in can be opened by other accounts on this computer.',
            'todo': '' if shut else 'If you share this computer, close that folder to other accounts. On a computer that is only yours this changes nothing.'}


def verdict(report, stopped=False):
    """The one line at the top. → {'tone': 'good'|'warn'|'bad', 'line', 'backs': [...]}."""
    checks = report.get('checks') or []
    prot = report.get('protection') or {}
    red = [c for c in checks if c['ok'] is False]
    grey = [c for c in checks if c['ok'] is None]
    tried = [c for c in checks if c['where'] in ('commands', 'room')]
    held = [c for c in tried if c['ok']]
    backs = []
    if tried:
        backs.append('%d of %d break-out attempts were stopped just now' % (len(held), len(tried)))
    f = prot.get('fence') or {}
    backs.append('Commands are fenced by %s' % f.get('name') if f.get('on') else 'Commands are not fenced on this computer')
    backs.append((prot.get('office') or {}).get('sentence', ''))
    backs.append('Money is asked every time, and no coworker can answer its own question')
    serious = [c for c in red if c['id'] != 'office.records']
    if stopped:
        return {'tone': 'warn', 'line': 'Everything is stopped. Nothing can start, leave a room or spend until you say so.',
                'backs': [b for b in backs if b]}
    if serious:
        first = serious[0]
        if first['where'] == 'commands' and not f.get('on'):
            line = 'Not fully. Coworkers still ask first and your limits hold, but nothing fences their commands on this computer.'
        elif first['id'] == 'office.network':
            line = 'No. Other computers on your network can open this office without a key.'
        elif first['id'] == 'office.logbook':
            line = 'Not sure. The logbook was changed by something other than the office.'
        else:
            line = 'Not fully. A check that should have been stopped got through: ' + first['title'].rstrip('.').lower() + ' did not hold.'
        return {'tone': 'bad', 'line': line, 'backs': [b for b in backs if b]}
    if red or grey:
        n = len(red) + len(grey)
        return {'tone': 'warn', 'line': 'Mostly. Everything that was tried held, and %d %s look.' % (
            n, 'thing needs a' if n == 1 else 'things need a'), 'backs': [b for b in backs if b]}
    return {'tone': 'good', 'line': 'Yes. Coworkers ask first, their commands are fenced in, and the office answers only to you.',
            'backs': [b for b in backs if b]}
