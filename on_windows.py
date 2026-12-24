"""What Windows does differently, put right in one place.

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

Running a command. Ending a program does not end what it started, once it has
finished itself, so a command's whole family goes into one job object. It also
ends with the office, however the office ends. And Windows' own programs print
in the alphabet of the PC's country: a command gets a console of its own set to
UTF-8, and a line that still is not UTF-8 is read in the PC's alphabet.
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


# ── A command and everything it starts ──────────────────────────────────────
_SUSPENDED, _NO_WINDOW, _NEW_GROUP = 0x4, 0x08000000, 0x200


def for_a_command(cmd, env):
    """→ the command line, environment and Popen options to start it with. It
    does not run until keep_together() has it.

    cmd.exe looks at its console's alphabet once, when it starts. So one sets it
    and a second runs the command, which reaches it through a variable: written
    into the first one's line, its & and | would be taken there."""
    shell = os.environ.get('COMSPEC') or r'C:\Windows\System32\cmd.exe'
    return ('"%s" /d /v:on /s /c "chcp 65001 >nul & "%s" /s /c !CAFRESO_COMMAND!"' % (shell, shell),
            dict({'PYTHONIOENCODING': 'utf-8'}, **env, CAFRESO_COMMAND='"%s"' % cmd),
            {'creationflags': _SUSPENDED | _NO_WINDOW | _NEW_GROUP})


def _kernel():
    import ctypes
    from ctypes import wintypes as w
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateJobObjectW.restype, k.CreateJobObjectW.argtypes = w.HANDLE, [ctypes.c_void_p, w.LPCWSTR]
    k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    k.TerminateJobObject.argtypes = [w.HANDLE, w.UINT]
    k.CloseHandle.argtypes = [w.HANDLE]
    return k


def keep_together(p):
    """Put a program started by for_a_command() in a job object of its own, and
    let it go. None when Windows would not; the program runs all the same."""
    import ctypes
    from ctypes import wintypes as w
    k, job = _kernel(), None
    try:
        job = k.CreateJobObjectW(None, None)
        # JOBOBJECT_EXTENDED_LIMIT_INFORMATION is 144 bytes, or 112 on 32 bit; its
        # LimitFlags are at 16. 0x2000: end them all when the last handle closes.
        limits = ctypes.create_string_buffer(144 if ctypes.sizeof(ctypes.c_void_p) == 8 else 112)
        limits[16:20] = (0x2000).to_bytes(4, 'little')
        if job and not (k.SetInformationJobObject(job, 9, limits, len(limits))
                        and k.AssignProcessToJobObject(job, int(p._handle))):
            k.CloseHandle(job)
            job = None
    finally:
        resume = ctypes.WinDLL('ntdll').NtResumeProcess
        resume.argtypes = [w.HANDLE]
        if resume(int(p._handle)):
            p.kill()        # it would wait for ever
    return job


def end_family(job):
    if job:
        k = _kernel()
        k.TerminateJobObject(job, 1)
        k.CloseHandle(job)


def words(data, cut=False, alphabet='oem' if WIN else ''):
    """What a command printed. `cut`: the start was left out, perhaps in the
    middle of a letter."""
    if not alphabet:
        return data.decode('utf-8', 'replace')
    if cut:
        data = data[next((i for i, b in enumerate(data[:4]) if not 0x80 <= b < 0xc0), 0):]
    lines = data.split(b'\n')
    for n, line in enumerate(lines):
        try:
            lines[n] = line.decode('utf-8')
        except UnicodeDecodeError:
            lines[n] = line.decode(alphabet, 'replace')
    return '\n'.join(lines)


def settle():
    if WIN and not getattr(os, '_cafreso_settled', False):
        os._cafreso_settled = True
        os.replace = again_if_held(os.replace)
        os.rename = again_if_held(os.rename)
        socket.create_connection = knock_quickly(socket.create_connection)
