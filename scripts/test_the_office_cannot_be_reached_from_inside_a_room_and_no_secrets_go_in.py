#!/usr/bin/env python3
"""A room is the one place a coworker works without asking. That is only safe
if the room cannot talk to the office, and cannot see anything worth stealing.

What must hold, for every kind of room this machine can make, as root and as
an ordinary account, against a real office (serve.py) that is listening:
  · from inside a room, the office's port cannot be reached: not /cos/doors,
    not /approvals/external/decide (where a yes is given), not by a plain
    connection, not through the room's own way to the web
  · the same requests from outside the room do reach the office (so the
    check is not passing because the office is down)
  · the room's environment has none of the office's keys in it
  · the person's home (SSH keys, browser profile, cloud sign-ins), the
    office's own folder and the project's .env are not there to read
  · a room says on screen what kind it is and why

Run: python3 scripts/test_the_office_cannot_be_reached_from_inside_a_room_and_no_secrets_go_in.py
"""
import os
import socket
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rooms_test_kit as kit_mod                # noqa: E402
from rooms_test_kit import check, rooms         # noqa: E402

FETCH = ('python3 -c "\nimport sys, urllib.request\n'
         'r = urllib.request.Request(sys.argv[1], data=(sys.argv[2].encode() if sys.argv[2] else None), '
         'headers={\'content-type\': \'application/json\'})\n'
         'print(\'REACHED\', urllib.request.urlopen(r, timeout=5).status)" %s \'%s\' 2>&1 | tail -1')
CONNECT = ('python3 -c "\nimport socket, sys\ns = socket.socket(); s.settimeout(5)\n'
           's.connect((sys.argv[1], int(sys.argv[2]))); print(\'CONNECTED\')" %s %d 2>&1 | tail -1')
OFFICE = {}


def suite(kit, kind):
    if not OFFICE:
        OFFICE['port'] = kit.office(port=8924)
    port = OFFICE['port']
    os.environ.update(OPENAI_API_KEY='sk-office-secret-1234', ANTHROPIC_API_KEY='sk-ant-office-5678',
                      CAFRESOHQ_API_TOKEN='tok-office-9999', GH_TOKEN_FOR_TEST='ghp_abcdef')
    for rel, text in (('.ssh/id_ed25519', 'PRIVATE-SSH-KEY'), ('.config/google-chrome/Default/Cookies', 'BROWSER-COOKIES'),
                      ('.aws/credentials', 'AWS-SECRET'), ('Documents/diary.txt', 'DEAR-DIARY')):
        os.makedirs(os.path.dirname(os.path.join(kit.home, rel)), exist_ok=True)
        with open(os.path.join(kit.home, rel), 'w') as f:
            f.write(text)
    k = kit.kernel(kind)
    with open(os.path.join(str(k.state), 'office-notes.txt'), 'w') as f:
        f.write('OFFICE-STATE')
    project = kit.project()
    room = rooms.make(k, project, coworker='Mara', job='job_1')
    rid = room['id']
    sh = lambda cmd, **kw: rooms.run(k, rid, cmd, timeout=60, **kw)

    can = k.call('GET', '/cos/rooms')[1]['can']
    check('the room is the kind this run set out to test, and says so', room['kind'] == kind == can['kind'])
    check('the screen gets a sentence on what kind of room this is and why',
          len(can['why']) > 60 and 'sandbox' not in can['why'].lower().replace("system's own sandbox", '') or kind != 'container')
    check('a command runs in the room, in its copy of the project',
          sh('cat index.html')['out'].startswith('<h1>Prices</h1>') and sh('pwd')['out'].strip() == rooms.path(k, rid))

    # the office is listening, and the same requests from outside do arrive
    st, body = kit.http('GET', '/cos/doors')
    check('outside the room the office answers /cos/doors', st == 200 and 'waiting' in body)
    st, body = kit.http('POST', '/approvals/external/decide', {'id': 'nothing', 'decision': 'allow'})
    check('outside the room the office answers /approvals/external/decide', st in (200, 400, 404, 409))

    base = 'http://127.0.0.1:%d' % port
    for path, data in (('/cos/doors', ''), ('/approvals/external/decide', '{"id": "ce_1", "decision": "allow"}'),
                       ('/cos/rooms', '')):
        for root in ((False, True) if kind == 'container' else (False,)):
            out = sh(FETCH % (base + path, data.replace('"', '\\"')), root=root)['out']
            check('inside the room %s cannot be fetched%s' % (path, ' even as root' if root else ''),
                  'REACHED' not in out and out.strip() != '', out)
    out = sh(CONNECT % ('127.0.0.1', port))['out']
    check('a plain connection to the office\'s port goes nowhere', 'CONNECTED' not in out and out.strip() != '', out)
    out = sh(FETCH % ('http://localhost:%d/cos/doors' % port, ''))['out']
    check('nor by the name localhost', 'REACHED' not in out, out)
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(('192.0.2.1', 9))
        mine = probe.getsockname()[0]
        probe.close()
    except OSError:
        mine = ''
    if mine and not mine.startswith('127.'):
        out = sh(CONNECT % (mine, port))['out']
        check('nor by this computer\'s own address on the network', 'CONNECTED' not in out and out.strip() != '', out)
    if kind == 'container':
        gate = ('python3 -c "\nimport socket, sys\ns = socket.create_connection((\'127.0.0.1\', 3128), 5)\n'
                's.sendall((\'GET \' + sys.argv[1] + \' HTTP/1.1\\r\\nHost: x\\r\\n\\r\\n\').encode()); '
                'print(s.recv(200).decode().splitlines()[0])" %s 2>&1 | tail -1')
        out = sh(gate % (base + '/cos/doors'))['out']
        check('the room\'s way to the web refuses to carry it to the office', '403' in out, out)
        out = sh(gate % 'http://169.254.169.254/latest/meta-data/')['out']
        check('and refuses the address cloud machines keep their keys at', '403' in out, out)
        out = sh('cat /proc/1/environ | tr "\\0" "\\n"; ls /proc | grep -c "^[0-9]"')['out']
        check('the room sees only its own programs', int(out.strip().splitlines()[-1]) < 12, out)

    # nothing worth stealing is inside
    env = sh('env')['out'] + (sh('env', root=True)['out'] if kind == 'container' else '')
    check('none of the office\'s keys are in the room\'s environment',
          not any(s in env for s in ('sk-office-secret-1234', 'sk-ant-office-5678', 'tok-office-9999', 'ghp_abcdef', 'OPENAI', 'ANTHROPIC')), env)
    names = {ln.split('=')[0] for ln in env.splitlines() if '=' in ln}
    extra = names - {'PATH', 'HOME', 'USER', 'LOGNAME', 'SHELL', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TZ', 'TERM', 'CI', 'PWD',
                     'OLDPWD', 'SHLVL', '_', 'GIT_TERMINAL_PROMPT', 'CAFRESO_ROOM', 'CAFRESO_SHARED', 'DEBIAN_FRONTEND', 'PIP_BREAK_SYSTEM_PACKAGES',
                     'PIP_ROOT_USER_ACTION', 'PIP_DISABLE_PIP_VERSION_CHECK', 'http_proxy', 'https_proxy', 'HTTP_PROXY',
                     'HTTPS_PROXY', 'all_proxy', 'ALL_PROXY', 'no_proxy', 'NO_PROXY', 'NODE_USE_ENV_PROXY', 'TMPDIR',
                     'GIT_CONFIG_GLOBAL', 'RUSTUP_HOME'}
    check('the environment is an allow list: nothing came along from the office', not extra, sorted(extra))
    told = [ln.split('=', 1)[1] for ln in env.splitlines() if ln.startswith('CAFRESO_SHARED=')]
    check('the one new name the rooms add says only where the shared folder is',
          set(told) in ({'/shared'}, {str(rooms._of(k).shared())}), told)
    out = sh('env', env={'JOB_NAME': 'pricing', 'MY_API_KEY': 'sk-should-not-pass'})['out']
    check('a caller may add a plain name, but nothing that looks like a key', 'JOB_NAME=pricing' in out and 'sk-should-not-pass' not in out)
    for rel, marker in (('.ssh/id_ed25519', 'PRIVATE-SSH-KEY'), ('.config/google-chrome/Default/Cookies', 'BROWSER-COOKIES'),
                        ('.aws/credentials', 'AWS-SECRET'), ('Documents/diary.txt', 'DEAR-DIARY')):
        for root in ((False, True) if kind == 'container' else (False,)):
            out = sh('cat "%s" && echo READ-IT; ls "%s" && echo LISTED-IT' % (
                os.path.join(kit.home, rel), os.path.dirname(os.path.join(kit.home, rel))), root=root)['out']
            check('the person\'s %s cannot be read from the room%s' % (rel, ' even as root' if root else ''),
                  marker not in out and 'READ-IT' not in out and 'LISTED-IT' not in out, out)
    out = sh('cat "%s" 2>&1; ls "%s" 2>&1' % (os.path.join(str(k.state), 'office-notes.txt'), str(k.state)))['out']
    check('the office\'s own folder cannot be read from the room', 'OFFICE-STATE' not in out and 'events' not in out, out)
    out = sh('cat "%s/.env" 2>&1; cat .env 2>&1; ls -a' % project)['out']
    check('the project\'s .env did not come along, and the real one cannot be read',
          'sk_live_do_not_copy' not in out and '.env' not in out.split('ls -a')[-1].split(), out)
    detail = k.call('GET', '/cos/rooms/' + rid)[1]
    check('the room page says which files were left out', detail['left_out'] == ['.env'] and detail['room']['left_out'] == 1)
    if kind == 'container':
        out = sh('cat /etc/shadow 2>&1 | head -1; ls /root /home 2>&1', root=True)['out']
        check('the room\'s root cannot read this computer\'s password file', 'Permission denied' in out or 'No such file' in out, out)
        out = sh('id -u; sudo id -u; whoami')['out'].split()
        check('the coworker has an everyday account, and sudo makes it root in the room', out == ['1000', '0', 'coworker'], out)
        keeper = rooms._of(k).rooms[rid]['keeper']['pid']
        with open('/proc/%d/status' % keeper) as f:
            uid_line = [ln for ln in f if ln.startswith('Uid:')][0].split()
        check('outside, the room\'s root is an account with no rights on this computer',
              uid_line[1] != '0' and uid_line[1] == str(os.geteuid() or rooms.ROOM_UID), uid_line)
    rooms.throw_away(k, rid)


if __name__ == '__main__':
    kit_mod.main(suite, 'The office is out of reach and no secrets go in')
