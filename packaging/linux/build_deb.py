#!/usr/bin/env python3
"""Build the CafresoHQ .deb for Cafreso Linux, Ubuntu and Debian.

    python3 packaging/linux/build_deb.py [--version 1.2.3] [--out dist] [--skip-ui]

Needs node and npm for the UI. It does not need dpkg: a .deb is an `ar` file
holding two tar files, written here with the standard library, so the package
can be built on a Mac too (that is where Cafreso Linux images are built from).

The office's files come from electron/app-files.json, the list the desktop
installers use and that a test checks against serve.py's imports. There is no
second list to forget a module in.
"""
import argparse
import hashlib
import io
import json
import lzma
import gzip
import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
STAGE = ROOT / 'electron' / 'app-files'

CONTROL = """\
Package: cafresohq
Version: {version}
Architecture: all
Maintainer: Cafreso <contact@cafreso.com>
Installed-Size: {size}
Depends: python3 (>= 3.9), init-system-helpers (>= 1.62), util-linux
Recommends: git, xdg-utils, libpam-systemd, dbus-user-session
Suggests: nodejs, npm, ripgrep
Section: misc
Priority: optional
Homepage: https://cafreso.com
Description: your own office of AI agents, on your own computer
 CafresoHQ is one office where all your AIs work together. This package runs
 the office as you, in your own account, starts it with the computer, and adds
 CafresoHQ to the apps menu.
"""


def git(*args):
    try:
        return subprocess.check_output(['git', '-C', str(ROOT), *args], text=True,
                                       stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return ''


def default_version():
    base = json.loads((ROOT / 'electron' / 'package.json').read_text())['version']
    stamp = git('log', '-1', '--format=%cd.%h', '--date=format:%Y%m%d%H%M%S')
    # "~" sorts before the plain version, so the real 1.0.0 upgrades any build made before it.
    return f'{base}~git{stamp}' if stamp else base


def deb_version(v):
    v = v.lstrip('v').replace('-', '~')   # 1.2.0-beta.1 is older than 1.2.0
    if not re.fullmatch(r'[0-9][0-9A-Za-z.+~]*', v):
        sys.exit(f'build_deb.py: {v!r} is not a package version')
    return v


def tar_bytes(entries, epoch):
    """entries: {path: (bytes, mode)}. Root-owned, sorted, one timestamp: the
    same commit always makes the same package."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w', format=tarfile.GNU_FORMAT) as tar:
        made = set()

        def info(name, mode):
            t = tarfile.TarInfo(name)
            t.mode, t.mtime = mode, epoch
            t.uname = t.gname = 'root'
            return t

        for path in sorted(entries):
            data, mode = entries[path]
            parts = path.split('/')[:-1]
            for i in range(len(parts) + 1):
                d = './' + '/'.join(parts[:i])
                d = d.rstrip('/') + '/'
                if d not in made:
                    made.add(d)
                    t = info(d, 0o755)
                    t.type = tarfile.DIRTYPE
                    tar.addfile(t)
            t = info('./' + path, mode)
            t.size = len(data)
            tar.addfile(t, io.BytesIO(data))
    return buf.getvalue()


def ar(members, epoch):
    out = [b'!<arch>\n']
    for name, data in members:
        out.append(f'{name:<16}{epoch:<12}{0:<6}{0:<6}{"100644":<8}{len(data):<10}`\n'.encode())
        out.append(data + (b'\n' if len(data) % 2 else b''))
    return b''.join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--version', help='package version (default: from electron/package.json and git)')
    ap.add_argument('--out', default=str(ROOT / 'dist'), help='folder to write the .deb into')
    ap.add_argument('--skip-ui', action='store_true', help='use the dist-ui/ that is already built')
    a = ap.parse_args()
    version = deb_version(a.version or default_version())
    commit = git('rev-parse', '--short', 'HEAD') or 'unknown'
    epoch = int(os.environ.get('SOURCE_DATE_EPOCH') or git('log', '-1', '--format=%ct') or 0)

    prepare = ['node', str(ROOT / 'electron' / 'scripts' / 'prepare.mjs'), '--skip-python']
    subprocess.run(prepare + (['--skip-ui'] if a.skip_ui else []), check=True)

    files = {}
    for p in sorted(STAGE.rglob('*')):
        if p.is_file() and '__pycache__' not in p.parts:
            files['usr/lib/cafresohq/' + p.relative_to(STAGE).as_posix()] = (p.read_bytes(), 0o644)
    files['usr/lib/cafresohq/OFFICE_COMMIT'] = (f'{commit}\n'.encode(), 0o644)
    for src, dest, mode in [
        (HERE / 'cafresohq', 'usr/bin/cafresohq', 0o755),
        (HERE / 'cafresohq.service', 'usr/lib/systemd/user/cafresohq.service', 0o644),
        (HERE / 'cafresohq.desktop', 'usr/share/applications/cafresohq.desktop', 0o644),
        (HERE / 'cafresohq-office.desktop', 'etc/xdg/autostart/cafresohq-office.desktop', 0o644),
        (HERE / 'office.env', 'etc/cafresohq/office.env', 0o644),
        (ROOT / 'assets' / 'icon-512.png', 'usr/share/icons/hicolor/512x512/apps/cafresohq.png', 0o644),
        (ROOT / 'docs' / 'LINUX_PACKAGE.md', 'usr/share/doc/cafresohq/README.md', 0o644),
    ]:
        files[dest] = (src.read_bytes(), mode)

    conffiles = [p for p in sorted(files) if p.startswith('etc/')]
    size = sum((len(d) + 1023) // 1024 for d, _ in files.values())
    control = {
        'control': (CONTROL.format(version=version, size=size).encode(), 0o644),
        'conffiles': (''.join(f'/{p}\n' for p in conffiles).encode(), 0o644),
        'md5sums': (''.join(f'{hashlib.md5(d).hexdigest()}  {p}\n'
                            for p, (d, _) in sorted(files.items()) if p not in conffiles).encode(), 0o644),
    }
    for name in ('postinst', 'prerm', 'postrm'):
        control[name] = ((HERE / 'debian' / name).read_bytes(), 0o755)

    deb = ar([
        ('debian-binary', b'2.0\n'),
        ('control.tar.gz', gzip.compress(tar_bytes(control, epoch), mtime=epoch)),
        ('data.tar.xz', lzma.compress(tar_bytes(files, epoch))),
    ], epoch)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f'cafresohq_{version}_all.deb'
    path.write_bytes(deb)
    print(f'{path}  {len(deb) / 1e6:.1f} MB, office {commit}')


if __name__ == '__main__':
    main()
