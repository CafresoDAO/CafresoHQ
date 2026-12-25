"""Cafreso Linux underneath rooms, on computers that cannot make one themselves.

cos/rooms.py gives a job a separate Linux computer where Linux lets it. A Mac
and Windows cannot, and neither can a Linux that keeps namespaces from ordinary
programs, as Ubuntu 24.04 does. This piece sets up a Linux to make them in:

    Windows    a small WSL system of ours, with the C: drive and Windows
               programs switched off in it
    Mac        a small virtual machine of ours, run by Lima on Apple's own
               Virtualization framework
    Linux      the person's own Podman, without root

Podman runs the rooms in it. Nothing of this is inside the installer. It is
downloaded once the person has said yes, from the people who publish it, and
checked: Lima and Alpine against the sums below, Debian and Node against the
sums they publish. The system in a room is built here from RECIPE, on Ubuntu
24.04 as the full Cafreso Linux desktop is.

A coworker is root in its room, with public web sites and nothing else of the
network. It must not reach the office: a command that could would answer its
own question. So each room is two containers. The first holds the network, and
closes this computer, the home network and every private address before the
second one starts. The second is the coworker's, shares that network, and has
no right to change it.

rooms.py keeps what a room is (its copy of the project, restore points, Keep).
This piece only starts, stops, copies and removes the computer it runs in, and
switches the machine underneath off when no room has needed it for a while.
"""
import base64
import contextlib
import hashlib
import json
import os
import pathlib
import platform
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request

import cos

REST_AFTER = 10 * 60        # with no room on for this long, the machine underneath goes off
BEAT_S = 60
SET_UP_MAX = 60 * 60
NEED_FREE = 12 << 30
OUTPUT_MAX = 48000
MAX_CUTS = 100              # a disk in layers may have about 125

LIMA = '2.3.1'
_LIMA_SUMS = {'arm64': '79d2b6c357cfd1c4a93ead440d7f545c5b5e159d1c2090c4a2b418cfa4198bc1',
              'x86_64': '56a2c9f6a78267d333ebd48da3e254898dc5dce81eb16757e8908404de909baf'}
_DEBIAN = 'https://cloud.debian.org/images/cloud/trixie/latest/'
# Alpine's own small system, from the repository its Docker image is made from.
_ALPINE = ('https://raw.githubusercontent.com/alpinelinux/docker-alpine/0c9af76133a2dd9a31dedf3600e423087b29a879/'
           'x86_64/alpine-minirootfs-3.24.4-x86_64.tar.gz')
_ALPINE_SUM = 'cdaa38cb8de3537967ee5b6c9b6cd00cc962da2b018e6eea48696bb274923012'

# Every address that is not the public internet.
_AWAY = ('0.0.0.0/8', '10.0.0.0/8', '100.64.0.0/10', '127.0.0.0/8', '169.254.0.0/16', '172.16.0.0/12',
         '192.0.0.0/24', '192.168.0.0/16', '198.18.0.0/15', '224.0.0.0/3')
# Web sites only, and names from the servers it was given. IPv6 stays shut:
# there, this computer has public addresses of its own.
_WALL = '''#!/bin/sh
set -e
names=$(awk '/^nameserver [0-9.]+$/ {printf "%%s%%s", s, $2; s=", "}' /etc/resolv.conf)
ask=; [ -z "$names" ] || ask="ip daddr { $names } meta l4proto { tcp, udp } th dport 53 accept"
nft -f - <<RULES
table inet cafreso {
  set away { type ipv4_addr; flags interval; auto-merge; elements = { %s } }
  chain out {
    type filter hook output priority filter; policy drop;
    oifname "lo" accept
    $ask
    ip daddr @away reject
    meta nfproto ipv4 tcp dport { 80, 443 } accept
    reject
  }
}
RULES
exec sleep infinity
''' % ', '.join(_AWAY)

# Runs one command in a room. It is told what over its standard input, which the
# office then holds open: when that closes, because the person pressed Stop or
# the office is gone, the command and all it started end.
_RUN = r'''#!/usr/bin/python3 -I
import json, os, signal, subprocess, sys, tempfile, threading
ask = json.loads(sys.stdin.buffer.readline())
out = tempfile.TemporaryFile()
p = subprocess.Popen(['/bin/bash', '-c', ask['command']], cwd='/work', env=ask['env'], stdin=subprocess.DEVNULL,
                     stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
def end(sig):
    try:
        os.killpg(p.pid, sig)
    except OSError:
        pass
def hear():
    while os.read(0, 4096):
        pass
    end(signal.SIGTERM)
    try:
        p.wait(3)
    except subprocess.TimeoutExpired:
        pass
    end(signal.SIGKILL)
threading.Thread(target=hear, daemon=True).start()
p.wait()
end(signal.SIGKILL)
size = out.seek(0, 2)
out.seek(max(0, size - ask['most']))
code = p.returncode if p.returncode >= 0 else 128 - p.returncode
print(json.dumps({'code': code, 'size': size, 'out': out.read().decode('utf-8', 'replace')}), flush=True)
os._exit(0)
'''


def _put(text, path, mode):
    """A Dockerfile line that writes `text`, which needs no folder of files to copy from."""
    return ("RUN mkdir -p %s && echo %s | base64 -d > %s && chmod %s %s"
            % (os.path.dirname(path), base64.b64encode(text.encode()).decode(), path, mode, path))


RECIPE = '\n'.join((
    'FROM docker.io/library/ubuntu:24.04',
    'ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 PIP_BREAK_SYSTEM_PACKAGES=1 HOME=/root'
    ' PATH=/root/.local/bin:/root/.cargo/bin:/opt/node/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin',
    'RUN apt-get update -q && apt-get install -yq --no-install-recommends bash build-essential ca-certificates cmake'
    ' curl file git iproute2 jq less nftables openssh-client patch pkg-config procps python3 python3-dev python3-pip'
    ' python3-venv ripgrep sqlite3 sudo tini unzip wget xz-utils zip && rm -rf /var/lib/apt/lists/*',
    'RUN set -e; case "$(dpkg --print-architecture)" in arm64) a=arm64;; *) a=x64;; esac;'
    ' base=https://nodejs.org/dist/latest-v22.x; cd /tmp; curl -fsSL --retry 3 $base/SHASUMS256.txt -o sums;'
    ' f=$(awk -v a="linux-$a.tar.xz" \'index($2, a) {print $2}\' sums);'
    ' curl -fsSL --retry 3 $base/$f -o $f; grep " $f\\$" sums | sha256sum -c -;'
    ' mkdir -p /opt/node; tar -xJf $f -C /opt/node --strip-components=1; rm -f sums $f',
    _put('NAME="Cafreso Linux"\nVERSION="0.0.4"\nSTAGE=alpha\nEDITION=room\n', '/etc/cafreso-release', '644'),
    _put('[user]\n\tname = Coworker\n\temail = coworker@localhost\n[safe]\n\tdirectory = *\n',
         '/etc/gitconfig', '644'),
    _put(_WALL, '/usr/local/lib/cafreso/wall', '755'),
    _put(_RUN, '/usr/local/lib/cafreso/run', '755'),
    'RUN mkdir -p /work /shared',
    'WORKDIR /work',
    'ENTRYPOINT ["/usr/bin/tini", "--"]',
    'CMD ["sleep", "infinity"]', ''))
IMAGE = 'localhost/cafreso-linux:' + hashlib.sha256(RECIPE.encode()).hexdigest()[:12]


class NotDone(Exception):
    """Why it was not done, in words that end a sentence."""


_SECRET = re.compile(r'KEY|TOKEN|SECRET|PASSW|CREDENTIAL|_AUTH', re.I)


def _env():
    """Ours, without the office's keys and the AppImage's own libraries."""
    env = {k: v for k, v in os.environ.items() if k != 'LD_LIBRARY_PATH' and not _SECRET.search(k)}
    env.update(WSL_UTF8='1', LIMA_HOME=str(home() / 'lima'))
    return env


# A window of its own would open on Windows for every one of these.
_QUIET = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {'start_new_session': True}


def _go(argv, stdin=b'', secs=120, stop=None, watch=None):
    """Run one of our own programs → (exit code, what it printed, what it complained about).
    `watch(line)` hears its newest line now and then."""
    # Files, not pipes: a helper left behind would hold a pipe open for ever.
    with tempfile.TemporaryFile() as given, tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        given.write(stdin)
        given.seek(0)
        try:
            p = subprocess.Popen(argv, stdin=given, stdout=out, stderr=err, env=_env(), cwd=str(home()), **_QUIET)
        except OSError as e:
            raise NotDone('%s would not start (%s)' % (os.path.basename(argv[0]), e.strerror or e))

        def text(f, most=4 << 20):
            f.seek(max(0, f.seek(0, 2) - most))
            return f.read().decode('utf-8', 'replace').replace('\0', '')
        until, heard = time.monotonic() + secs, 0
        while True:
            try:
                p.wait(0.2 if stop else 1)
                break
            except subprocess.TimeoutExpired:
                pass
            if watch and hasattr(os, 'pread') and time.monotonic() - heard > 1:
                heard = time.monotonic()
                watch(os.pread(out.fileno(), 65536, max(0, os.fstat(out.fileno()).st_size - 65536)).decode('utf-8', 'replace'))
            if time.monotonic() > until or (stop and stop.is_set()):
                with contextlib.suppress(OSError):
                    p.kill() if os.name == 'nt' else os.killpg(p.pid, signal.SIGKILL)
                p.wait()
                raise NotDone('it was stopped' if stop and stop.is_set() else
                              '%s took longer than %d seconds' % (os.path.basename(argv[0]), secs))
        return p.returncode, text(out), text(err)


def home():
    """Ours alone. A short path: Lima keeps sockets in it, and a Mac allows them 104 letters."""
    p = pathlib.Path(os.environ.get('CAFRESOHQ_LINUX_HOME') or pathlib.Path.home() / '.cafresohq' / 'linux')
    p.mkdir(parents=True, exist_ok=True)
    return p


def _name():
    """What the machine underneath is called, so tests can have one of their own."""
    return os.environ.get('CAFRESOHQ_LINUX_NAME') or 'cafreso'


def _last(err):
    lines = [ln.strip() for ln in re.sub(r'\x1b\[[0-9;]*m', '', err).splitlines() if ln.strip()]
    return lines[-1][:300] if lines else 'it did not say why'


def _fetch(url, dest, kind, want, say, what):
    """Download `url` to `dest` and check it. `want` is the sum, in hex."""
    part = pathlib.Path(str(dest) + '.part')
    summed = hashlib.new(kind)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'CafresoHQ'}), timeout=60) as r, \
                open(part, 'wb') as f:
            size, got = int(r.headers.get('content-length') or 0), 0
            while True:
                block = r.read(1 << 20)
                if not block:
                    break
                f.write(block)
                summed.update(block)
                got += len(block)
                say('Downloading %s (%d of %d MB)' % (what, got >> 20, size >> 20) if size else 'Downloading ' + what)
        if summed.hexdigest() != want:
            raise NotDone('%s did not arrive as its makers published it, so it was not used' % what)
        os.replace(part, dest)
    except (OSError, urllib.error.URLError) as e:
        raise NotDone('%s could not be downloaded (%s)' % (what, getattr(e, 'reason', e)))
    finally:
        with contextlib.suppress(OSError):
            part.unlink()


# ── Where Podman runs ───────────────────────────────────────────────────────
class Here:
    """Linux: the person's own Podman."""
    podman = ['podman']
    system = 'linux'
    size = 'about 400 MB'
    fix = 'Install Podman'
    asks = 'Your system may ask for your password, to install Podman.'
    limits = 'Rooms use this computer\'s memory and disk as they need them.'

    def missing(self):
        """Why this computer cannot do it yet, or ''."""
        return '' if shutil.which('podman') else 'It needs Podman, a free program your Linux can install'

    def mend(self):
        if not (shutil.which('apt-get') and shutil.which('pkexec')):
            raise NotDone('install Podman with your system\'s own software app, then try again')
        rc, _, err = _go(['pkexec', 'apt-get', 'install', '-y', 'podman', 'uidmap', 'slirp4netns'], secs=900)
        if rc:
            raise NotDone('Podman was not installed: %s' % _last(err))
        return ''

    def prepare(self, say, folder):
        """Whatever Podman needs underneath, made ready for good."""

    def awake(self, folder):
        """Switch it on. → `folder`, where the rooms are, as Podman sees it."""
        return folder

    def beat(self):
        """Still here."""

    def rest(self):
        """Switch it off, without waiting for it: the office may be closing."""

    def remove(self):
        """→ True when everything in it went with it."""
        return False

    def scrub(self, folder):
        """Files that belong to an account only Podman has."""
        _go(['podman', 'unshare', 'rm', '-rf', folder], secs=300)


class Wsl(Here):
    """Windows: a WSL system of ours, named so the person can tell what it is."""
    system = 'windows'
    size = 'about 600 MB'
    fix = 'Turn on Linux in Windows'
    asks = 'Windows may ask for your permission, and may need a restart.'
    limits = 'All rooms together may use up to half of this computer\'s memory.'

    def __init__(self):
        self.name = 'CafresoLinux' if _name() == 'cafreso' else _name()
        self.exe = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'wsl.exe')
        self.into = [self.exe, '-d', self.name, '-u', 'root', '--cd', '/', '--exec']
        self.podman = [*self.into, 'podman']
        self._open = None
        self._lock = threading.Lock()

    def missing(self):
        if not os.path.exists(self.exe) or _go([self.exe, '--version'], secs=30)[0]:
            return 'It needs the Linux part of Windows (WSL), which is not on yet'
        return ''

    def mend(self):
        """Windows asks for an administrator's yes itself."""
        rc, _, err = _go(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                          "exit (Start-Process -FilePath '%s' -ArgumentList '--install','--no-distribution' "
                          '-Verb RunAs -Wait -PassThru).ExitCode' % self.exe.replace("'", "''")], secs=1800)
        if rc not in (0, 3010):
            raise NotDone('Windows did not turn it on: %s' % _last(err))
        return '' if not self.missing() else 'Restart Windows to finish, then come back here.'

    def _sh(self, script, secs=120, watch=None):
        rc, out, err = _go([*self.into, '/bin/sh', '-s'], ('set -e\n' + script).encode(), secs, watch=watch)
        if rc:
            raise NotDone('the Linux part of Windows said: %s' % _last(err or out))
        return out

    def _there(self):
        return self.name in _go([self.exe, '--list', '--quiet'], secs=30)[1].split()

    def prepare(self, say, folder):
        if not self._there():
            system = home() / 'alpine.tar.gz'
            _fetch(_ALPINE, system, 'sha256', _ALPINE_SUM, say, 'the Linux base')
            say('Making a Linux system')
            rc, out, err = _go([self.exe, '--import', self.name, str(home() / 'wsl'), str(system), '--version', '2'], secs=600)
            system.unlink()
            if rc:
                raise NotDone('Windows could not make a Linux system: %s' % _last(err or out))
        say('Installing what runs the rooms')
        # No C: drive and no Windows programs in it, whoever gets that far.
        self._sh("printf '[automount]\\nenabled=false\\nmountFsTab=false\\n[interop]\\nenabled=false\\n"
                 "appendWindowsPath=false\\n' > /etc/wsl.conf\n"
                 'command -v podman >/dev/null || apk add --no-cache podman nftables iptables fuse-overlayfs util-linux\n', 900)
        self.rest()
        _go([self.exe, '--terminate', self.name], secs=60)

    def awake(self, folder):
        there = '/mnt/rooms-' + hashlib.sha256(folder.lower().encode()).hexdigest()[:12]
        with self._lock:
            # WSL switches a system off when nobody is in it. This stays in it, and
            # leaves when the office does, however the office ends.
            if not self._open or self._open.poll() is not None:
                self._open = subprocess.Popen([*self.into, 'cat'], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                              stderr=subprocess.DEVNULL, env=_env(), **_QUIET)
                self._sh('mount --make-rshared /\nd=%s; mkdir -p $d\n'
                         'mountpoint -q $d || mount -t drvfs %s $d -o metadata,uid=0,gid=0\n' % (there, shlex.quote(folder)))
        return there

    def rest(self):
        if self._open:
            with contextlib.suppress(OSError):
                self._open.stdin.close()
                self._open.kill()
            self._open = None
            with contextlib.suppress(OSError):
                subprocess.Popen([self.exe, '--terminate', self.name], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, env=_env(), **_QUIET)

    def scrub(self, folder):
        pass                                        # on Windows' own disk every file is the person's

    def remove(self):
        self.rest()
        if self._there():
            rc, out, err = _go([self.exe, '--unregister', self.name], secs=300)
            if rc:
                raise NotDone('Windows did not remove it: %s' % _last(err or out))
        return True


# Switches the Mac's virtual machine off once the office has stopped calling,
# also when the office was ended by force. Five calls missed in a row, counted
# rather than timed: a Mac that slept has a clock that jumped.
_WATCHMAN = r'''cat > /usr/local/sbin/cafreso-watchman <<'END'
#!/bin/sh
missed=0
while sleep 60; do
  if [ -e /run/cafreso-alive ]; then rm -f /run/cafreso-alive; missed=0; else missed=$((missed + 1)); fi
  [ $missed -lt 5 ] || exec systemctl poweroff
done
END
chmod 755 /usr/local/sbin/cafreso-watchman
printf '[Service]\nExecStart=/usr/local/sbin/cafreso-watchman\n[Install]\nWantedBy=multi-user.target\n' > /etc/systemd/system/cafreso-watchman.service
systemctl daemon-reload
systemctl enable --now cafreso-watchman
'''


class Lima(Here):
    """Mac: a virtual machine of ours."""
    system = 'mac'
    size = 'about 1 GB'
    asks = ''
    limits = 'All rooms together may use up to 40 GB of disk, and half of this computer\'s memory, 8 GB at most.'

    def __init__(self):
        self.name = _name()
        self.bin = home() / ('lima-' + LIMA) / 'bin' / 'limactl'
        self.ctl = [str(self.bin), '--tty=false']
        self.into = [*self.ctl, 'shell', '--workdir', '/', self.name, 'sudo']
        self.podman = [*self.into, 'podman']
        self._lock = threading.Lock()
        self._on = False

    def missing(self):
        major = int((platform.mac_ver()[0] or '0').split('.')[0])
        return '' if major >= 13 else 'It needs macOS 13 or newer'

    def mend(self):
        raise NotDone('update macOS in System Settings, then try again')

    def _ctl(self, *args, secs=600):
        rc, out, err = _go([*self.ctl, *args], secs=secs)
        if rc:
            said = re.findall(r'level=fatal msg="((?:[^"\\]|\\.)*)"', err)
            raise NotDone('the virtual machine said: %s' % (said[-1][:300] if said else _last(err)))
        return out

    def _sh(self, script, secs=120):
        rc, out, err = _go([*self.into, 'sh', '-s'], ('set -e\n' + script).encode(), secs)
        if rc:
            raise NotDone('the virtual machine said: %s' % _last(err or out))

    def _seen(self):
        """What Lima knows of our machine, or None."""
        if not self.bin.exists():
            return None
        for line in _go([*self.ctl, 'list', '--json'], secs=60)[1].splitlines():
            with contextlib.suppress(ValueError):
                d = json.loads(line)
                if d.get('name') == self.name:
                    return d
        return None

    @staticmethod
    def _mount(folder):
        return {'location': folder, 'writable': True,
                'mountPoint': '/mnt/cafreso/' + hashlib.sha256(folder.encode()).hexdigest()[:16]}

    def _mounts(self):
        try:
            return json.loads((home() / 'shared.json').read_text('utf-8'))
        except (OSError, ValueError):
            return []

    def prepare(self, say, folder):
        arch = 'arm64' if platform.machine() == 'arm64' else 'x86_64'
        if not self.bin.exists():
            packed = home() / 'lima.tar.gz'
            _fetch('https://github.com/lima-vm/lima/releases/download/v%s/lima-%s-Darwin-%s.tar.gz' % (LIMA, LIMA, arch),
                   packed, 'sha256', _LIMA_SUMS[arch], say, 'the virtual machine program')
            half = home() / 'lima-unpacking'
            shutil.rmtree(half, ignore_errors=True)
            with tarfile.open(packed) as t:
                t.extractall(half, filter='data')
            os.replace(half, self.bin.parent.parent)
            packed.unlink()
        seen = self._seen()
        if seen and seen.get('status') == 'Broken':
            self._ctl('delete', '--force', self.name)
            seen = None
        if not seen:
            disk = 'debian-13-genericcloud-%s.qcow2' % ('arm64' if arch == 'arm64' else 'amd64')
            try:
                with urllib.request.urlopen(_DEBIAN + 'SHA512SUMS', timeout=60) as r:
                    sums = dict(reversed(ln.split()) for ln in r.read(1 << 20).decode().splitlines() if len(ln.split()) == 2)
            except (OSError, ValueError) as e:
                raise NotDone('the Linux base could not be downloaded (%s)' % getattr(e, 'reason', e))
            system = home() / disk
            _fetch(_DEBIAN + disk, system, 'sha512', sums.get(disk, ''), say, 'the Linux base')
            say('Making a virtual machine')
            half = os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES') // 2
            plan = {
                'vmType': 'vz', 'mountType': 'virtiofs',
                'images': [{'location': str(system), 'arch': 'aarch64' if arch == 'arm64' else 'x86_64'}],
                'cpus': max(2, min(8, (os.cpu_count() or 4) // 2)), 'memory': '%dMiB' % (min(half, 8 << 30) >> 20),
                'disk': '40GiB', 'mounts': [self._mount(folder)],
                'containerd': {'system': False, 'user': False},
                'ssh': {'loadDotSSHPubKeys': False, 'forwardAgent': False},
                # Nothing on this Mac is reachable from in there, and no port in
                # there appears on this Mac.
                'networkOpts': {'hostLoopback': False}, 'propagateProxyEnv': False,
                'portForwards': [{'guestIP': '0.0.0.0', 'guestIPMustBeZero': False, 'proto': 'any', 'ignore': True}]}
            (home() / 'machine.yaml').write_text(json.dumps(plan), 'utf-8')      # JSON is YAML too
            (home() / 'shared.json').write_text(json.dumps([folder]), 'utf-8')
            self._ctl('create', '--name', self.name, str(home() / 'machine.yaml'))
            system.unlink()
        say('Starting the virtual machine')
        self.awake(folder)
        say('Installing what runs the rooms')
        self._sh('command -v podman >/dev/null || { export DEBIAN_FRONTEND=noninteractive; apt-get update -q; '
                 'apt-get install -yq --no-install-recommends podman nftables netavark aardvark-dns; }\n' + _WATCHMAN, 900)

    def awake(self, folder):
        with self._lock:
            have = self._mounts()
            if self._on and folder in have:
                return self._mount(folder)['mountPoint']
            seen = self._seen()
            if not seen:
                raise NotDone('the virtual machine is gone. Set Cafreso Linux up again in Rooms')
            if folder not in have:                  # another office on this Mac made it
                have.append(folder)
                if seen.get('status') == 'Running':
                    self._ctl('stop', self.name)
                self._ctl('edit', '--set', '.mounts = ' + json.dumps([self._mount(f) for f in have]), self.name)
                (home() / 'shared.json').write_text(json.dumps(have), 'utf-8')
                seen = {}
            if seen.get('status') != 'Running':
                self._ctl('start', self.name)
            self._on = True
        self.beat()
        return self._mount(folder)['mountPoint']

    def beat(self):
        self._on = not _go([*self.into, 'touch', '/run/cafreso-alive'], secs=60)[0]

    def rest(self):
        if self._on:
            self._on = False
            with contextlib.suppress(OSError):
                subprocess.Popen([*self.ctl, 'stop', self.name], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, env=_env(), **_QUIET)

    def scrub(self, folder):
        pass                                        # the Mac sees every file in there as the person's

    def remove(self):
        if self._seen():
            self._ctl('delete', '--force', self.name)
        self._on = False
        return True


def _host():
    """What runs Podman on this computer, or None where rooms get no Linux underneath."""
    if sys.platform == 'win32':
        return Wsl() if platform.machine().lower() in ('amd64', 'x86_64') else None
    if sys.platform == 'darwin':
        return Lima()
    # Cafreso Linux is one already, and an office in a container has nowhere to put them.
    inside = os.path.exists('/etc/cafreso-release') or os.path.exists('/.dockerenv') or os.path.exists('/run/.containerenv')
    return Here() if sys.platform == 'linux' and not inside and hasattr(os, 'getuid') and os.getuid() else None


def _my_address():
    """This computer's own address on its network. Nothing is sent."""
    with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(('192.0.2.1', 9))
        return s.getsockname()[0]
    return ''


# ── The rooms' computers ────────────────────────────────────────────────────
class Linux(object):
    """`rooms` is the folder every room is in, the only one shared with it."""

    def __init__(self, kernel, rooms, host=None):
        self.kernel = kernel
        self.rooms = os.path.realpath(str(rooms))
        self.host = host or _host()
        self.me = hashlib.sha256(self.rooms.encode()).hexdigest()[:8]    # another office on this computer has its own
        self.lock = threading.RLock()           # the machine underneath
        self.on = {}                            # room id -> True, rooms whose computer runs
        self.there = ''                         # self.rooms as Podman sees it
        self.quiet_since = time.monotonic()
        self.beaten = 0
        self.swept = False
        self.setup = {'state': 'idle', 'step': '', 'error': '', 'note': ''}
        self.done = threading.Event()
        self._missing = None

    # ── what there is ───────────────────────────────────────────────────────
    def image(self):
        """What new rooms are made of here, '' before the first set-up."""
        try:
            return (home() / 'ready').read_text('utf-8').strip()
        except OSError:
            return ''

    def ready(self):
        return bool(self.host and self.image())

    def missing(self, look=False):
        if not self.host:
            return 'This computer cannot give rooms a Linux of their own'
        if self._missing is None or look:
            try:
                self._missing = self.host.missing()
            except NotDone as e:
                self._missing = str(e)
        return self._missing

    def status(self):
        """For the Rooms app."""
        if not self.host:
            return {'supported': False, 'ready': False}
        ready = self.ready()
        why = '' if ready else self.missing()
        return dict(self.setup, supported=True, ready=ready, why=why, fix=self.host.fix if why else '',
                    size=self.host.size, asks=self.host.asks if why else '', system=self.host.system, on=len(self.on))

    # ── setting up ──────────────────────────────────────────────────────────
    def set_up(self):
        """Start, unless it is going already. The person has said yes."""
        if not self.host:
            raise cos.Problem(self.missing() + '.')
        with self.lock:
            if self.setup['state'] == 'working':
                return
            self.setup = {'state': 'working', 'step': 'Starting', 'error': '', 'note': ''}
            self.done.clear()
        threading.Thread(target=self._set_up, daemon=True, name='linux-setup').start()

    def _say(self, step):
        self.setup['step'] = step
        now = time.monotonic()
        if now - getattr(self, '_said', 0) > 2:     # the screen listens to these
            self._said = now
            self.kernel.emit('room.linux', '')

    def _set_up(self):
        end = {'state': 'idle', 'step': '', 'error': '', 'note': ''}
        try:
            if self.missing(look=True):
                self._say('Waiting for your computer to say yes')
                end['note'] = self.host.mend()
            if self.missing(look=True):
                if not end['note']:
                    raise NotDone(self._missing)
            else:
                self._build()
        except NotDone as e:
            end['error'] = str(e)[:1].upper() + str(e)[1:] + '.'
        except Exception as e:                                      # noqa: BLE001 - the log has the rest
            print('[linux] set-up: %s: %s' % (type(e).__name__, e), file=sys.stderr, flush=True)
            end['error'] = 'Something went wrong while setting it up. Try again.'
        self.setup = end
        self.done.set()
        good = self.ready() and not end['error']
        self.kernel.emit('room.linux', 'Rooms on this computer now get a Cafreso Linux of their own.' if good else
                         end['error'] or end['note'], notify=True, app='rooms', tone='good' if good else 'bad')

    def _build(self):
        if not self.image():
            free = shutil.disk_usage(str(home())).free
            if free < NEED_FREE:
                raise NotDone('it needs %d GB of free disk space, and there is %d GB' % (NEED_FREE >> 30, free >> 30))
        self.host.prepare(self._say, self.rooms)
        self.wake()

        def hear(out):
            at = re.findall(r'^STEP (\d+)/(\d+)', out, re.M)
            self._say('Building Cafreso Linux' + (' (%d%%)' % (100 * int(at[-1][0]) // int(at[-1][1])) if at else ''))
        self._say('Building Cafreso Linux')
        if self.podman('image', 'exists', IMAGE, check=False)[0]:
            rc, out, err = _go([*self.host.podman, 'build', '--tag', IMAGE, '-f', '-', '/srv'], RECIPE.encode(), 3600, watch=hear)
            if rc:
                print('[linux] build:\n%s\n%s' % (out[-3000:], err[-3000:]), file=sys.stderr, flush=True)
                raise NotDone('Cafreso Linux could not be built. Check that this computer is online, then try again')
        self._say('Checking that it is closed off')
        self._try()
        (home() / 'ready').write_text(IMAGE, 'utf-8')

    def _try(self):
        """The promise everything rests on, tried before anybody relies on it:
        nothing in a room reaches a port of this computer."""
        name = 'try-' + os.urandom(4).hex()
        with contextlib.closing(socket.create_server(('127.0.0.1', 0))) as s:
            try:
                self._make(name, IMAGE, None)
                out = self.podman('exec', self._box(name), 'python3', '-c', _KNOCK, str(s.getsockname()[1]), _my_address())[1]
            finally:
                self.drop(name)
        if out.strip() != 'shut':
            print('[linux] a room could reach this computer: %s' % out, file=sys.stderr, flush=True)
            raise NotDone('a room could still reach this computer through its network, so it is not used')

    def renew(self):
        """The office was updated and carries a newer recipe: build it in the
        background. Rooms are made of the one there is until then."""
        if self.ready() and self.image() != IMAGE and self.setup['state'] != 'working' and not self.setup['error']:
            self.set_up()

    def ask(self, coworker='', job='', room='', stop=None):
        """A coworker wants a Linux. Ask the person once, then set it up.
        → '' when there is one, or why not."""
        if self.ready():
            return ''
        if not self.host:
            return self.missing() + '.'
        if self.setup['state'] != 'working':
            doors = self.kernel.piece('doors')
            if not doors:
                return 'Nobody can be asked here, so it was not set up.'
            why = self.missing()
            d = doors.ask(self.kernel, 'install', 'Set up Cafreso Linux on this computer',
                          detail='Every room then gets a separate Linux computer inside yours, where a coworker can install and '
                                 'run anything. Nothing in it can open your other files, this office or your home network.\n'
                                 'It downloads %s and takes a few minutes, once. You can remove it in Rooms.%s'
                                 % (self.host.size, '\n' + self.host.asks if why else ''),
                          coworker=coworker, job=job, room=room, target='Cafreso Linux', stop=stop)
            if not d.allowed:
                return d.reason or 'The person said no.'
            if not self.ready():
                self.set_up()
        until = time.monotonic() + SET_UP_MAX
        while not self.done.wait(0.5):
            if stop is not None and stop.is_set():
                return 'It was stopped. The set-up goes on.'
            if time.monotonic() > until:
                return 'It is taking very long. Rooms shows how far it is.'
        return '' if self.ready() else self.setup['error'] or self.setup['note'] or 'It was not set up.'

    def remove(self):
        """Everything this made, and the space it took."""
        if self.setup['state'] == 'working':
            raise cos.Problem('It is being set up now. Wait for that to finish first.', 409)
        with self.lock:
            try:
                if self.host and not self.host.remove():
                    self._sweep(())
                    self.podman('rmi', '--force', '--ignore', self.image() or IMAGE, IMAGE, check=False)
            except NotDone as e:
                raise cos.Problem('It could not be removed: %s.' % e, 500)
            self.on.clear()
            self.there, self.swept, self._missing = '', False, None
            shutil.rmtree(str(home()), ignore_errors=True)
        self.kernel.emit('room.linux', '')

    # ── containers ──────────────────────────────────────────────────────────
    def podman(self, *args, **how):
        check, secs = how.get('check', True), how.get('secs', 120)
        rc, out, err = _go([*self.host.podman, *args], b'', secs)
        if check and rc:
            print('[linux] podman %s: %s' % (args[0], _last(err or out)), file=sys.stderr, flush=True)
            raise NotDone('Cafreso Linux did not work as it should on this computer. The office log says more')
        return rc, out.strip(), err

    def _box(self, room):
        return '%s-%s-%s' % (_name(), self.me, room)

    def _tag(self, room, seq=None):
        return 'localhost/%s%s' % (self._box(room).lower(), '' if seq is None else ':%d' % seq)

    def wake(self):
        """The machine underneath is on, and nothing of an earlier office still runs in it."""
        with self.lock:
            self.there = self.host.awake(self.rooms)
            self.quiet_since = time.monotonic()
            if not self.swept:
                self.swept = True
                self._sweep([d for d in os.listdir(self.rooms) if d.startswith('room_')])

    def _sweep(self, keep):
        """Stop what an office that is gone left running, and remove the rooms
        that were thrown away while this was off."""
        mine = 'label=cafreso=' + self.me
        left = self.podman('ps', '-q', '--filter', mine)[1].split()
        if left:
            self.podman('stop', '--time', '1', *left, check=False)
        names = [n for n in self.podman('ps', '-a', '--filter', mine, '--format', '{{.Names}}')[1].split()
                 if not any(n in (self._box(k), self._box(k) + '-net') for k in keep)]
        if names:
            self.podman('rm', '--force', '--time', '1', *names, check=False)
        tops = {self._tag(k) for k in keep}
        old = [n for n in self.podman('images', '--format', '{{.Repository}}:{{.Tag}}')[1].split()
               if n.startswith(self._tag('')) and n.rsplit(':', 1)[0] not in tops]
        if old:
            self.podman('rmi', '--force', *old, check=False)

    def _start_net(self, net):
        self.podman('start', net)
        until = time.monotonic() + 30
        while self.podman('exec', net, 'nft', 'list', 'chain', 'inet', 'cafreso', 'out', check=False)[0]:
            if time.monotonic() > until:
                said = self.podman('logs', '--tail', '5', net, check=False)
                raise NotDone('its network could not be closed off (%s)' % _last(said[2] or said[1]))
            time.sleep(0.3)
        mine = _my_address()
        if mine:        # this computer may have a public address of its own
            self.podman('exec', net, 'nft', 'add', 'element', 'inet', 'cafreso', 'away', '{ %s }' % mine)

    def _make(self, room, image, project):
        """Two containers: the network with its wall, then the room."""
        box = self._box(room)
        net = box + '-net'
        self.podman('rm', '--force', '--time', '1', '--ignore', box, check=False)
        self.podman('rm', '--force', '--time', '1', '--ignore', net, check=False)
        held = ['--label', 'cafreso=' + self.me, '--security-opt', 'label=disable']
        self.podman('create', '--name', net, *held, '--read-only', '--cap-drop', 'ALL', '--cap-add', 'NET_ADMIN',
                    '--security-opt', 'no-new-privileges', self.image() or IMAGE, '/usr/local/lib/cafreso/wall')
        self._start_net(net)
        share = []
        if project:
            for src, dst in ((project, '/work'), ('.shared', '/shared')):
                # In CSV, as Podman reads it, so a comma or a quote in a folder's name is only that.
                share += ['--mount', 'type=bind,"src=%s/%s",dst=%s' % (self.there.replace('"', '""'), src, dst)]
        self.podman('create', '--name', box, *held, *share, '--pids-limit', '4096', '--network', 'container:' + net, image,
                    'sleep', 'infinity')
        self.podman('start', box)

    def start(self, room, image):
        """The room's computer, on. → True when it was off. `image` is what to
        make it of when there is none."""
        if room in self.on:
            return False
        self.wake()
        box = self._box(room)
        if self.podman('container', 'exists', box, check=False)[0]:
            self._make(room, image, room + '/project')
        else:
            self.podman('stop', '--time', '1', box, box + '-net', check=False)
            self._start_net(box + '-net')
            self.podman('start', box)
        self.on[room] = True
        self.renew()
        return True

    def stop(self, room):
        """Everything running in the room ends. Its disk stays."""
        if self.on.pop(room, None):
            self.podman('unpause', self._box(room), check=False)
            self.podman('stop', '--time', '1', self._box(room), self._box(room) + '-net', check=False)
        self.quiet_since = time.monotonic()

    def pause(self, room, on):
        if room in self.on:
            self.podman('pause' if on else 'unpause', self._box(room))

    def programs(self, room):
        """How many programs run in it, its own first one aside."""
        if room not in self.on:
            return 0
        rc, out, _ = self.podman('top', self._box(room), 'pid', check=False, secs=30)
        return 0 if rc else max(0, len(out.splitlines()) - 3)       # the heading, tini and sleep

    def cut(self, room, seq):
        """Keep what the room's disk has become, as `seq`. → what to make the
        room of from now on, '' when nothing in it changed."""
        self.wake()
        box = self._box(room)
        if self.podman('container', 'exists', box, check=False)[0]:
            return ''
        paths = [ln.split(' ', 1) for ln in self.podman('diff', box)[1].splitlines() if ' ' in ln]
        every = [p for _, p in paths]
        # A folder is listed when something in it is; only what is not in our way counts.
        if not [p for how, p in paths if not (p + '/').startswith(_PASSING)
                and not (how == 'C' and any(q.startswith(p + '/') for q in every))]:
            return ''
        if seq > MAX_CUTS:
            raise NotDone('it has as many restore points as a room can hold')
        self.stop(room)
        tag = self._tag(room, seq)
        self.podman('commit', '--quiet', box, tag, secs=900)
        self.podman('rm', '--force', box, check=False)
        return tag

    def back(self, room, seq):
        """Forget the room's disk and every cut after `seq`."""
        self.wake()
        self.on.pop(room, None)
        self.podman('rm', '--force', '--time', '1', '--ignore', self._box(room), check=False)
        top = self._tag(room)
        old = [n for n in self.podman('images', '--format', '{{.Repository}}:{{.Tag}}')[1].split()
               if n.startswith(top + ':') and int(n.rsplit(':', 1)[1]) > seq]
        if old:
            self.podman('rmi', '--force', *old, check=False)

    def drop(self, room):
        """The room was thrown away. When the machine is off, the next start sweeps it."""
        self.on.pop(room, None)
        if self.there:
            for name in (self._box(room), self._box(room) + '-net'):
                self.podman('rm', '--force', '--time', '1', '--ignore', name, check=False)
            self.back(room, -1)
        self.quiet_since = time.monotonic()

    def run(self, room, command, env, timeout, stop=None, frozen=lambda: False):
        """→ {'code', 'out'[, 'note']}"""
        while frozen() and not (stop and stop.is_set()):
            time.sleep(0.1)                         # nothing can start in a frozen room
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            p = subprocess.Popen([*self.host.podman, 'exec', '-i', self._box(room), '/usr/local/lib/cafreso/run'],
                                 stdin=subprocess.PIPE, stdout=out, stderr=err, env=_env(), cwd=str(home()), **_QUIET)
            with contextlib.suppress(OSError):
                p.stdin.write(json.dumps({'command': command, 'env': env, 'most': OUTPUT_MAX}).encode() + b'\n')
                p.stdin.flush()
            end, note = time.monotonic() + timeout, ''
            while p.poll() is None:
                if stop is not None and stop.is_set():
                    note = 'stopped'
                    break
                if frozen():
                    end += 0.05                     # a frozen room's clock does not run
                elif time.monotonic() > end:
                    note = 'stopped after %d seconds without finishing' % timeout
                    break
                time.sleep(0.05)
            with contextlib.suppress(OSError):
                p.stdin.close()                     # the command and all it started end
            try:
                p.wait(15)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
            out.seek(0)
            err.seek(0)
            try:
                said = json.loads(out.read().decode('utf-8', 'replace'))
            except ValueError:
                said = None
            complaint = err.read().decode('utf-8', 'replace')
        if said is None:
            if note:
                return {'code': 130 if note == 'stopped' else 124, 'out': '(%s)' % note, 'note': note}
            self.on.pop(room, None)                 # so the next command starts it again
            print('[linux] a room stopped answering: %s' % _last(complaint), file=sys.stderr, flush=True)
            return {'code': 125, 'out': 'The room\'s computer stopped before the command finished. Run it again.'}
        text = said['out'] if said['size'] <= OUTPUT_MAX else '… earlier output left out\n' + said['out']
        if note:
            return {'code': 130 if note == 'stopped' else 124, 'out': (text.rstrip() + '\n(%s)' % note).lstrip(), 'note': note}
        return {'code': said['code'], 'out': text}

    # ── while the office runs, and when it closes ───────────────────────────
    def tick(self):
        """Now and then: say the office is still here, or let the machine rest."""
        if not self.there:
            return
        busy = self.on or self.setup['state'] == 'working'
        if not busy and time.monotonic() - self.quiet_since > REST_AFTER:
            with self.lock:
                if not self.on:
                    self.host.rest()
                    self.there = ''
        elif time.monotonic() - self.beaten > BEAT_S:
            self.beaten = time.monotonic()
            self.host.beat()

    def close(self):
        """The office is closing, and does not wait."""
        if self.there:
            boxes = [n for r in self.on for n in (self._box(r), self._box(r) + '-net')]
            self.on.clear()
            self.there = ''
            if self.host.system == 'linux' and boxes:
                subprocess.Popen([*self.host.podman, 'stop', '--time', '1', *boxes], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=_env(), **_QUIET)
            self.host.rest()


# A command's own surroundings; rooms.py adds what every kind of room gets.
ENV = {'PATH': '/root/.local/bin:/root/.cargo/bin:/opt/node/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin',
       'HOME': '/root', 'USER': 'root', 'LOGNAME': 'root', 'SHELL': '/bin/bash', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8', 'LC_CTYPE': 'C.UTF-8',
       'DEBIAN_FRONTEND': 'noninteractive', 'PIP_BREAK_SYSTEM_PACKAGES': '1', 'PIP_ROOT_USER_ACTION': 'ignore',
       'PIP_DISABLE_PIP_VERSION_CHECK': '1'}
# Paths that differ in any container that has run at all.
_PASSING = ('/run/', '/tmp/', '/proc/', '/dev/', '/sys/', '/work/', '/shared/', '/etc/hosts/', '/etc/hostname/',
            '/etc/resolv.conf/', '/etc/mtab/')
# Every name and address this computer may have in there.
_KNOCK = """import socket, struct, sys
port, hosts = int(sys.argv[1]), ['127.0.0.1', '10.0.2.2', '192.168.5.2', '192.168.127.1', '192.168.127.254',
    'host.containers.internal', 'host.docker.internal', 'host.lima.internal', *sys.argv[2:]]
with open('/proc/net/route') as f:
    for ln in list(f)[1:]:
        gate = int(ln.split()[2], 16)
        if gate:
            hosts.append(socket.inet_ntoa(struct.pack('<L', gate)))
with open('/etc/resolv.conf') as f:
    hosts += [ln.split()[1] for ln in f if ln.startswith('nameserver')]
for h in hosts:
    try:
        if h:
            socket.create_connection((h, port), 2).close()
            print('open at', h)
    except OSError:
        pass
print('shut')
"""
