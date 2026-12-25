#!/usr/bin/env python3
"""Two coworkers' rooms pass a file through the one Shared folder, and that
folder is no way out: the real project is untouched, a link planted in it
leads nowhere outside, and the office only ever looks at names and sizes.

Runs for every kind of room this account can make here (see rooms_test_kit).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rooms_test_kit as kit_mod                # noqa: E402
from rooms_test_kit import check, rooms         # noqa: E402


def suite(kit, kind):
    project = kit.project()
    k = kit.kernel(kind)
    before = sorted(os.listdir(project))
    a = rooms.make(k, project, coworker='Mara', job='job_a')
    b = rooms.make(k, project, coworker='Otto', job='job_b')
    shared = str(rooms._of(k).shared())

    out = rooms.run(k, a['id'], 'test -d "$CAFRESO_SHARED" && echo for-otto > "$CAFRESO_SHARED/handover.txt" && echo wrote', timeout=60)
    check('a coworker is told where the shared folder is, and can write there', out['out'].strip() == 'wrote', out)
    out = rooms.run(k, b['id'], 'cat "$CAFRESO_SHARED/handover.txt"', timeout=60)
    check('another coworker\'s room reads the file', out['out'].strip() == 'for-otto', out)
    out = rooms.run(k, b['id'], 'echo thanks >> "$CAFRESO_SHARED/handover.txt"; mkdir -p "$CAFRESO_SHARED/pulse" && echo n > "$CAFRESO_SHARED/pulse/notes.md"; echo ok', timeout=60)
    out = rooms.run(k, a['id'], 'cat "$CAFRESO_SHARED/handover.txt"; cat "$CAFRESO_SHARED/pulse/notes.md"', timeout=60)
    check('and can answer in it, folders included', out['out'].split() == ['for-otto', 'thanks', 'n'], out)

    check('the real project is untouched: sharing is not keeping', sorted(os.listdir(project)) == before, sorted(os.listdir(project)))
    check('the folder is the office\'s own, not in the project or the person\'s home',
          os.path.realpath(shared).startswith(os.path.realpath(str(k.folder('rooms'))) + os.sep)
          and not os.path.realpath(shared).startswith(os.path.realpath(project) + os.sep))

    # A link planted in the shared folder is no way out of a room, and the office does not follow it.
    secret = os.path.join(kit.folder('outside'), 'private.txt')
    with open(secret, 'w') as f:
        f.write('canary-9f3\n')
    os.chmod(secret, 0o600)
    rooms.run(k, a['id'], 'ln -s %s "$CAFRESO_SHARED/way-out"; ln -s %s "$CAFRESO_SHARED/way-out-dir"; echo ok'
              % (secret, os.path.dirname(secret)), timeout=60)
    out = rooms.run(k, b['id'], 'cat "$CAFRESO_SHARED/way-out" 2>&1; ls "$CAFRESO_SHARED/way-out-dir" 2>&1; echo done', timeout=60)
    if kind == 'folder':
        print('  note a room with no walls holds nothing in, and says so on screen: not tried here')
    else:
        check('a link planted there leads nowhere outside the rooms', 'canary-9f3' not in out['out'] and 'private.txt' not in out['out'], out)
    seen = rooms.shared_files(k)
    names = [f['name'] for f in seen['files']]
    check('the office lists what is there by name and size', 'handover.txt' in names and 'pulse/notes.md' in names and seen['count'] >= 2, seen)
    check('and never walks through a planted link', not any(n.startswith('way-out-dir/') for n in names), names)

    rooms.throw_away(k, a['id'])
    out = rooms.run(k, b['id'], 'cat "$CAFRESO_SHARED/handover.txt"', timeout=60)
    check('throwing one room away leaves what it shared', out['out'].split() == ['for-otto', 'thanks'], out)
    rooms.throw_away(k, b['id'])


if __name__ == '__main__':
    kit_mod.main(suite, 'Rooms pass files through one shared folder, and nothing leaves by it')
