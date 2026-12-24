"""Three things Windows does differently, put right in one place.

The office is written for how Mac and Linux behave. `settle()` runs once, when
serve.py starts, and does nothing on any other system.

Replacing a file. Windows refuses to replace a file for the moment another
thread, a virus scanner or a sync program has it open, so one of two saves that
arrived together was lost. `os.replace` and `os.rename` now try again for up to
a second.

Calling a program on this computer. "localhost" is tried as ::1 first, and
Windows spends two seconds on a door nobody is behind before it says so. LM
Studio and Ollama listen on 127.0.0.1 only, so every call to them waited two
seconds. 127.0.0.1 now goes first, and a door on this computer that has not
opened in half a second is taken as closed.

Sharing a port. SO_REUSEADDR on Windows lets a second program take a port that is
in use, and one of the two then never hears a request. `own_the_port` asks for
the port alone.
"""
import errno
import os
import random
import socket
import sys
import time

WIN = sys.platform == 'win32'
KNOCK_S = 0.5               # a program on this computer answers in milliseconds
PATIENCE_S = 1.0
_HELD = (5, 32, 33)         # access denied, in use by another program, locked


def again_if_held(move, patience=PATIENCE_S):
    """`move` (os.replace or os.rename), tried again while the file is held."""
    def moved(src, dst, **kw):
        until = time.monotonic() + patience
        wait = 0.005
        while True:
            try:
                return move(src, dst, **kw)
            except PermissionError as e:
                if getattr(e, 'winerror', None) not in _HELD or time.monotonic() + wait > until:
                    raise
            time.sleep(wait * random.uniform(0.5, 1.5))
            wait = min(wait * 2, 0.1)
    return moved


def _doors(host):
    """The addresses to knock on for a name that means this computer, or None."""
    h = str(host or '').strip('[]').lower().rstrip('.')
    if h == 'localhost':
        return ('127.0.0.1', '::1')
    if h == '::1' or (h.startswith('127.') and h.replace('.', '').isdigit()):
        return (h,)
    return None


def knock_quickly(connect):
    """socket.create_connection that does not wait at a closed door here."""
    default = socket.getdefaulttimeout

    def connected(address, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, *args, **kw):
        doors = _doors(address[0])
        if not doors:
            return connect(address, timeout, *args, **kw)
        asked = default() if timeout is socket._GLOBAL_DEFAULT_TIMEOUT else timeout
        for door in doors:
            try:
                s = connect((door, address[1]), KNOCK_S if asked is None else min(asked, KNOCK_S), *args, **kw)
            except OSError:
                continue
            s.settimeout(asked)
            return s
        raise ConnectionRefusedError(errno.ECONNREFUSED, 'Connection refused')
    return connected


def own_the_port(server):
    """Before a server binds: nobody else on this port, on Windows."""
    if WIN:
        server.allow_reuse_address = False
        server.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)


def settle():
    if WIN and not getattr(os, '_cafreso_settled', False):
        os._cafreso_settled = True
        os.replace = again_if_held(os.replace)
        os.rename = again_if_held(os.rename)
        socket.create_connection = knock_quickly(socket.create_connection)
