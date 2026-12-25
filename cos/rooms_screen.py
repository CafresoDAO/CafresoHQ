"""A screen for a room: a display nobody sits at, started inside the room.

Only container rooms have one. The display's socket lives in the room's own
folder, so the office can reach it as a file while nothing on any network can.
"""
import os
import shutil
import socket
import tempfile
import threading
import time

from . import rooms_box as box

INSIDE = ':1'
SIZE = (1280, 800)


def _answers(path):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    fd = -1
    try:
        fd = os.open(os.path.dirname(path), os.O_RDONLY)
        s.settimeout(1)
        s.connect('/proc/self/fd/%d/%s' % (fd, os.path.basename(path)))
        return True
    except OSError:
        return False
    finally:
        s.close()
        if fd >= 0:
            os.close(fd)


class _Relay(object):
    """127.0.0.1:<port> in the office leads to one socket file in a room."""

    def __init__(self, path):
        self.path = path
        self.sock = socket.create_server(('127.0.0.1', 0))
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            out = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            fd = -1
            try:
                fd = os.open(os.path.dirname(self.path), os.O_RDONLY)
                out.connect('/proc/self/fd/%d/%s' % (fd, os.path.basename(self.path)))
            except OSError:
                conn.close()
                out.close()
                continue
            finally:
                if fd >= 0:
                    os.close(fd)
            threading.Thread(target=box._pump, args=(conn, out), daemon=True).start()

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def _has(rooms, r, program):
    if r.get('base'):
        return any(os.path.exists(os.path.join(r['base'], d, program)) for d in ('usr/bin', 'usr/local/bin', 'bin'))
    return bool(shutil.which(program))


def _link_display(sock):
    """Give the room's display a number in the office too, so the office's own
    recorder can look at it. → ':N' or ''."""
    top = '/tmp/.X11-unix'
    try:
        os.makedirs(top, exist_ok=True)
        for n in range(800, 900):
            link = os.path.join(top, 'X%d' % n)
            if os.path.islink(link) and not os.path.exists(link):
                os.unlink(link)                 # left by a room that has gone
            if not os.path.lexists(link):
                os.symlink(sock, link)
                return ':%d' % n
    except OSError:
        pass
    return ''


def screen(rooms, r):
    """→ {'kind': 'vnc'|'none', 'host', 'port', 'display', 'size', 'why'}"""
    live = rooms.live_of(r['id'])
    none = {'kind': 'none', 'host': '', 'port': 0, 'display': '', 'size': list(SIZE)}
    if r['kind'] != 'container':
        return dict(none, why='Rooms on this computer have no screen of their own.')
    if not _has(rooms, r, 'Xvfb'):
        return dict(none, why='This computer has nothing to draw a screen with.')
    with rooms.lock_of(r['id']):
        rooms.awake(r)
        r['used'] = int(time.time() * 1000)
        d = rooms.at(r['id'])
        sock = str(d / 'ctl/x11/X1')
        s = live['screen']
        if s and _answers(sock):
            return dict(s['told'])
        rooms._drop_screen(r)
        helpers = []
        if not _answers(sock):
            log = tempfile.TemporaryFile()
            helpers.append(rooms._enter(r, ['Xvfb', INSIDE, '-screen', '0', '%dx%dx24' % SIZE, '-nolisten', 'tcp', '-ac',
                                            '-fbdir', '/run/cafreso'], False, None, log))
            for _ in range(100):
                if _answers(sock) or helpers[0].poll() is not None:
                    break
                time.sleep(0.05)
            log.close()
            if not _answers(sock):
                return dict(none, why='The screen in that room would not start.')
        told = dict(none, display=_link_display(sock), frames=str(d / 'ctl/Xvfb_screen0'))
        relay = None
        if _has(rooms, r, 'x11vnc'):
            vnc = str(d / 'ctl/vnc.sock')
            log = tempfile.TemporaryFile()
            helpers.append(rooms._enter(r, ['x11vnc', '-display', INSIDE, '-forever', '-shared', '-nopw', '-quiet',
                                            '-rfbport', '0', '-unixsock', '/run/cafreso/vnc.sock'], False, None, log))
            for _ in range(100):
                if _answers(vnc) or helpers[-1].poll() is not None:
                    break
                time.sleep(0.05)
            log.close()
            if _answers(vnc):
                relay = _Relay(vnc)
                told.update(kind='vnc', host='127.0.0.1', port=relay.port)
        if told['kind'] == 'none':
            told['why'] = 'The room has a screen, but this computer has no program to show it live.'

        def close():
            if relay:
                relay.close()
            if told['display']:
                try:
                    os.unlink('/tmp/.X11-unix/X' + told['display'][1:])
                except OSError:
                    pass
        live['screen'] = {'told': told, 'inside': INSIDE, 'close': close, 'helpers': helpers}
        return dict(told)
