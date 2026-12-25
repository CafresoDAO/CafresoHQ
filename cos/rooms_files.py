"""The files of a room: copying a project in, restore points of a folder,
what changed, and bringing changes back out.

A restore point of a folder is a list of everything in it (kind, mode, size,
content hash) plus a store of file contents kept once each by their hash. A
second restore point costs only what changed since the first. Contents are
cloned where the disk can share blocks (APFS, btrfs, XFS) and copied where it
cannot; they are never hard links to the room's own files, because a program
that writes in place would then rewrite the restore point too.

Standard library only; loads on Windows, Mac and Linux.
"""
import difflib
import hashlib
import json
import os
import re
import shutil
import stat
import sys

# Folders that tools rebuild by themselves. They are copied into a room and
# are part of its restore points, but they are not "changes" and are never
# brought back out. `.git` is here too: a room may commit as it likes, and
# what comes back is the files, never hooks or settings that run programs.
QUIET_DIRS = frozenset(('.git', 'node_modules', '.venv', 'venv', '__pycache__', '.pytest_cache', '.mypy_cache',
                        '.cache', '.turbo', '.gradle', 'target', '.dfx', '.next', '.nuxt', 'Pods', 'DerivedData',
                        'coverage', '.tox', '.ruff_cache'))
# What looks like a key or a password stays out of a room altogether.
SECRET_FILE = re.compile(r'(^|/)(\.env(\..+)?|\.npmrc|\.pypirc|\.netrc|\.git-credentials|id_(rsa|dsa|ecdsa|ed25519)|'
                         r'[^/]*\.(pem|p12|pfx|key|keystore|jks)|credentials(\.json)?|\.ssh/.*|\.aws/.*|\.gnupg/.*)$', re.I)
ENV_SAMPLE = re.compile(r'(^|/)\.env\.(example|sample|template|dist)$', re.I)
_URL_LOGIN = re.compile(r'(://)[^/@\s:]+:[^/@\s]+@')

DIFF_ONE = 400 << 10            # a file bigger than this is named, not shown
DIFF_ALL = 300 << 10            # characters of diff handed to the screen
_CHUNK = 1 << 20


def is_secret(rel):
    rel = rel.replace(os.sep, '/')
    return bool(SECRET_FILE.search(rel)) and not ENV_SAMPLE.search(rel)


def is_quiet(rel):
    return any(part in QUIET_DIRS for part in rel.replace(os.sep, '/').split('/'))


def _clone(src, dst):
    """Share the blocks where the disk can; False when it cannot."""
    try:
        if sys.platform == 'linux':
            import fcntl
            with open(src, 'rb') as a, open(dst, 'wb') as b:
                fcntl.ioctl(b.fileno(), 0x40049409, a.fileno())         # FICLONE
            return True
        if sys.platform == 'darwin':
            import ctypes
            libc = ctypes.CDLL(None, use_errno=True)
            return libc.clonefile(os.fsencode(src), os.fsencode(dst), 0) == 0
    except (OSError, AttributeError, ImportError):
        pass
    try:
        os.unlink(dst)
    except OSError:
        pass
    return False


def _hash_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while True:
            chunk = f.read(_CHUNK)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


class Store(object):
    """File contents, once each, named by their hash."""

    def __init__(self, folder):
        self.dir = str(folder)
        os.makedirs(self.dir, exist_ok=True)

    def at(self, digest):
        return os.path.join(self.dir, digest[:2], digest[2:])

    def put(self, path, digest=None):
        digest = digest or _hash_file(path)
        to = self.at(digest)
        if not os.path.exists(to):
            os.makedirs(os.path.dirname(to), exist_ok=True)
            tmp = to + '.part'
            if not _clone(path, tmp):
                shutil.copyfile(path, tmp)
            os.replace(tmp, to)
        return digest

    def sweep(self, wanted):
        """Drop contents no restore point names any more."""
        for sub in os.listdir(self.dir):
            d = os.path.join(self.dir, sub)
            if not os.path.isdir(d):
                continue
            for name in os.listdir(d):
                if sub + name not in wanted:
                    try:
                        os.unlink(os.path.join(d, name))
                    except OSError:
                        pass


def scan(root, known=None, skip=None, store=None):
    """Everything under root: {rel: [kind, mode, size, stamp, hash, mtime_ns]}
    with kind 'f' (file), 'l' (link, hash is where it points) or 'd' (folder).
    `known` is an earlier scan of the same folder: a file with the same size
    and stamp keeps its hash without being read again. The stamp is the time
    the system last saw the file change, which a program cannot set back. `skip(rel)` leaves a path out. With `store`,
    every file's contents are kept there as well."""
    known = known or {}
    out = {}
    root = str(root)
    stack = ['']
    while stack:
        rel_dir = stack.pop()
        try:
            entries = sorted(os.scandir(os.path.join(root, rel_dir)), key=lambda e: e.name)
        except OSError:
            continue
        for e in entries:
            rel = (rel_dir + '/' + e.name) if rel_dir else e.name
            if skip and skip(rel):
                continue
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            mode = stat.S_IMODE(st.st_mode)
            if stat.S_ISLNK(st.st_mode):
                try:
                    out[rel] = ['l', 0o777, 0, 0, os.readlink(e.path), 0]
                except OSError:
                    pass
            elif stat.S_ISDIR(st.st_mode):
                out[rel] = ['d', mode, 0, 0, '', 0]
                stack.append(rel)
            elif stat.S_ISREG(st.st_mode):
                old = known.get(rel)
                digest = old[4] if old and old[0] == 'f' and old[2] == st.st_size and old[3] == _stamp(st) else ''
                try:
                    if store is not None:
                        digest = store.put(e.path, digest or None) if not digest or not os.path.exists(store.at(digest)) else digest
                    elif not digest:
                        digest = _hash_file(e.path)
                except OSError:
                    continue
                out[rel] = ['f', mode, st.st_size, _stamp(st), digest, st.st_mtime_ns]
            # sockets, pipes and devices are nobody's work: left out
    return out


def _stamp(st):
    return st.st_mtime_ns if os.name == 'nt' else st.st_ctime_ns


def same(a, b):
    """Two entries of a scan describe the same thing (time aside)."""
    if a is None or b is None:
        return a is b
    return a[0] == b[0] and a[4] == b[4] and (a[0] == 'l' or a[1] == b[1])


def _rm(path):
    try:
        st = os.lstat(path)
    except OSError:
        return
    if stat.S_ISDIR(st.st_mode):
        rmtree(path)
    else:
        try:
            os.unlink(path)
        except PermissionError:
            os.chmod(path, 0o600)
            os.unlink(path)


def rmtree(path):
    """Remove a folder whatever was done to the permissions inside it."""
    path = str(path)
    if not os.path.lexists(path):
        return
    if os.path.islink(path) or not os.path.isdir(path):
        os.unlink(path)
        return
    stack, dirs = [path], []
    while stack:
        d = stack.pop()
        dirs.append(d)
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    stack.append(e.path)
                else:
                    os.unlink(e.path)
            except OSError:
                pass
    for d in reversed(dirs):
        try:
            os.rmdir(d)
        except OSError:
            pass


def _own(path, owner):
    if owner and hasattr(os, 'lchown'):
        try:
            os.lchown(path, owner[0], owner[1])
        except OSError:
            pass


def _place(src, dst, mode, owner=None):
    """Put a copy of src at dst without ever leaving half a file there."""
    tmp = dst + '.cafreso-part'
    shutil.copyfile(src, tmp)
    os.chmod(tmp, mode)
    _own(tmp, owner)
    os.replace(tmp, dst)


def restore(root, listing, store, owner=None, skip=None):
    """Make root exactly what `listing` says: what is not in it goes, what is
    missing or different comes back from the store. Every file there is read
    again, so nothing is taken on trust. Returns the listing with the stamps
    the files have now."""
    root = str(root)
    now = scan(root, skip=skip)
    for rel in sorted(now, reverse=True):                   # deepest first
        want = listing.get(rel)
        if want is None or want[0] != now[rel][0]:
            _rm(os.path.join(root, rel))
    out = {}
    for rel in sorted(listing):
        kind, mode, size, _, digest = listing[rel][:5]
        full = os.path.join(root, rel)
        have = now.get(rel)
        if kind == 'd':
            if not os.path.isdir(full) or os.path.islink(full):
                os.makedirs(full, exist_ok=True)
                _own(full, owner)
            try:
                os.chmod(full, mode | 0o700)
            except OSError:
                pass
            out[rel] = listing[rel]
        elif kind == 'l':
            if not (have and have[0] == 'l' and have[4] == digest):
                _rm(full)
                os.symlink(digest, full)
                _own(full, owner)
            out[rel] = listing[rel]
        else:
            if not (have and have[0] == 'f' and have[4] == digest):
                _place(store.at(digest), full, mode, owner)
            elif have[1] != mode:
                os.chmod(full, mode)
            when = listing[rel][5] if len(listing[rel]) > 5 else 0
            if when and not (have and have[0] == 'f' and have[4] == digest and have[5] == when):
                try:
                    os.utime(full, ns=(when, when))
                except OSError:
                    pass
            st = os.lstat(full)
            out[rel] = ['f', mode, st.st_size, _stamp(st), digest, st.st_mtime_ns]
    return out


def copy_in(src, dst, store, owner=None):
    """Copy a project into a room. Returns (listing, real, left_out): the
    listing is the room's first restore point, `real` the same with the real
    folder's stamps; left_out names what looked like a key or a password and
    so was not copied."""
    src, dst = str(src), str(dst)
    left_out = []

    def skip(rel):
        if is_secret(rel):
            left_out.append(rel)
            return True
        return False
    real = scan(src, skip=skip, store=store)
    os.makedirs(dst, exist_ok=True)
    _own(dst, owner)
    listing = restore(dst, real, store, owner=owner)
    cfg = os.path.join(dst, '.git', 'config')
    if os.path.isfile(cfg) and not os.path.islink(cfg):     # a sign-in written into a remote's address
        try:
            with open(cfg, encoding='utf-8', errors='replace') as f:
                text = f.read()
            clean = _URL_LOGIN.sub(r'\1', text)
            if clean != text:
                with open(cfg, 'w', encoding='utf-8') as f:
                    f.write(clean)
                listing = scan(dst, known=listing, store=store)
        except OSError:
            pass
    return listing, real, sorted(left_out)


# ── What changed, and bringing it out ───────────────────────────────────────
def _tracked(rel):
    return not is_quiet(rel) and not is_secret(rel)


def _text_of(path):
    try:
        if os.path.getsize(path) > DIFF_ONE:
            return None
        with open(path, 'rb') as f:
            data = f.read()
    except OSError:
        return None
    if b'\0' in data[:8192]:
        return None
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        return None


def _size_words(n):
    for unit, size in (('GB', 1 << 30), ('MB', 1 << 20), ('KB', 1 << 10)):
        if n >= size:
            return '%.1f %s' % (n / float(size), unit)
    return '%d bytes' % n


def compare(base, room_root, real_root, room_known=None, real_known=None, with_diff=True, store=None):
    """What the room changed in the project since it was copied in, and
    whether the real folder moved underneath.

    Returns {'files': [{'path', 'kind', 'binary', 'plus', 'minus', 'clash'}],
             'diff': str, 'added': lines, 'removed': lines, 'clashes': [path],
             'room': scan, 'real': scan}
    kind is 'added', 'changed' or 'removed'. `clash` is true where the real
    file also changed since, in a different way."""
    room = scan(room_root, known=room_known or base, skip=lambda r: not _tracked(r))
    real = scan(real_root, known=real_known or base, skip=lambda r: not _tracked(r)) if real_root else {}
    files, parts, total, plus_all, minus_all, clashes = [], [], 0, 0, 0, []
    for rel in sorted(set(room) | {r for r in base if _tracked(r)}):
        was, now = base.get(rel), room.get(rel)
        if same(was, now):
            continue
        if (now or was)[0] == 'd' and (was is None or now is None or was[0] == now[0]):
            continue                                # a folder came or went: its files tell the story
        kind = 'added' if was is None else 'removed' if now is None else 'changed'
        there = real.get(rel) if real_root else was
        clash = bool(real_root) and not same(there, was) and not same(there, now)
        row = {'path': rel, 'kind': kind, 'binary': False, 'plus': 0, 'minus': 0, 'clash': clash}
        if clash:
            clashes.append(rel)
        if with_diff:
            old_path = store.at(was[4]) if was and was[0] == 'f' and store is not None else None
            a = '' if not was or was[0] != 'f' else _text_of(old_path) if old_path else None
            b = '' if not now or now[0] != 'f' else _text_of(os.path.join(room_root, rel))
            link = (was and was[0] == 'l') or (now and now[0] == 'l')
            if link:
                text = 'Link %s: %s\n' % (rel, 'removed' if now is None else 'now points to ' + now[4])
            elif a is None or b is None:
                row['binary'] = True
                text = 'Binary file %s %s (%s)\n' % (rel, kind, ' → '.join(
                    _size_words(x[2]) for x in (was, now) if x and x[0] == 'f'))
            else:
                lines = list(difflib.unified_diff(a.splitlines(), b.splitlines(), 'before/' + rel, 'after/' + rel,
                                                  lineterm='', n=3))
                row['plus'] = sum(1 for ln in lines[2:] if ln.startswith('+'))
                row['minus'] = sum(1 for ln in lines[2:] if ln.startswith('-'))
                text = '\n'.join(lines) + '\n' if lines else 'File %s: only what it may do changed\n' % rel
            plus_all += row['plus']
            minus_all += row['minus']
            if total < DIFF_ALL:
                parts.append(text[:DIFF_ALL - total])
                total += len(text)
            elif total != DIFF_ALL + 1:
                parts.append('… more changes than fit here; every file is in the list.\n')
                total = DIFF_ALL + 1
        files.append(row)
    return {'files': files, 'diff': ''.join(parts), 'added': plus_all, 'removed': minus_all,
            'clashes': clashes, 'room': room, 'real': real}


class Outside(Exception):
    """A change would have landed outside the project. Nothing was written."""


def _inside(real_root, rel):
    """The place rel has in the real folder, or Outside when a link in the
    real folder (or a made-up name) would carry it somewhere else."""
    parts = rel.split('/')
    if not rel or rel.startswith('/') or any(p in ('', '.', '..') for p in parts) or (os.sep != '/' and os.sep in rel):
        raise Outside(rel)
    top = os.path.realpath(real_root)
    parent = os.path.realpath(os.path.join(top, *parts[:-1]))
    if parent != top and not parent.startswith(top.rstrip(os.sep) + os.sep):
        raise Outside(rel)
    return os.path.join(parent, parts[-1])


def bring_out(found, room_root, real_root):
    """Copy exactly the changes in `found` (from compare) into the real folder.
    Every place is checked before the first write. Returns the paths written
    or removed."""
    if found['clashes']:
        raise ValueError('clashes')
    top = os.path.realpath(real_root)
    todo = [(row['path'], found['room'].get(row['path']), _inside(real_root, row['path'])) for row in found['files']]
    going = {to for _, now, to in todo if now is None}
    for rel, now, to in todo:           # a folder that becomes a file must hold nothing the room did not remove
        if now is not None and now[0] != 'd' and os.path.isdir(to) and not os.path.islink(to):
            for base, _, names in os.walk(to):
                for n in names:
                    if os.path.join(base, n) not in going:
                        found['clashes'].append(rel)
                        raise ValueError('clashes')
    owner = None
    if hasattr(os, 'geteuid') and os.geteuid() == 0:        # an office run as root leaves the person's files theirs
        st = os.stat(real_root)
        owner = (st.st_uid, st.st_gid)
    done = []
    for rel, now, to in sorted(todo, key=lambda t: t[0], reverse=True):
        if now is not None:
            continue
        if os.path.lexists(to) and not (os.path.isdir(to) and not os.path.islink(to)):
            os.unlink(to)
        d = os.path.dirname(to)
        while d != top:                 # folders the removal left empty
            try:
                os.rmdir(d)
            except OSError:
                break
            d = os.path.dirname(d)
        done.append(rel)
    for rel, now, to in sorted(todo, key=lambda t: t[0]):
        if now is None:
            continue
        if os.path.islink(to) or (os.path.lexists(to) and os.path.isdir(to) != (now[0] == 'd')):
            if os.path.isdir(to) and not os.path.islink(to):
                rmtree(to)              # checked above: only emptied folders are left in it
            else:
                os.unlink(to)           # never write through a link in the real folder
        made, d = [], os.path.dirname(to) if now[0] != 'd' else to
        while not os.path.isdir(d):
            made.append(d)
            d = os.path.dirname(d)
        for m in reversed(made):
            os.mkdir(m)
            _own(m, owner)
        if now[0] == 'l':
            os.symlink(now[4], to)
            _own(to, owner)
        elif now[0] == 'f':
            _place(os.path.join(room_root, rel), to, now[1], owner)
        done.append(rel)
    return done


def tree_size(path):
    """Bytes on disk under path."""
    total = 0
    stack = [str(path)]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    total += getattr(st, 'st_blocks', 0) * 512 or st.st_size
                    if stat.S_ISDIR(st.st_mode):
                        stack.append(e.path)
        except OSError:
            pass
    return total


def load(path, default=None):
    try:
        with open(str(path), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save(path, value):
    tmp = str(path) + '.part'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(value, f)
    os.replace(tmp, str(path))
