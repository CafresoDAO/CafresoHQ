"""A sandbox for commands on Windows: a limited account that owns nothing.

Windows has no way for an ordinary program to shut a command out of the
person's files and still have git and npm work in it. (An AppContainer needs no
setup, but refuses NUL, and git will not start without it.) So the person
approves a setup once, as an administrator, and it makes:

  * an account of its own for each person's office, hidden from the sign-in
    screen, that nobody can use over the network. Windows keeps it out of the
    person's home folder like any other account;
  * a group with only that account in it. Job folders are opened to the group,
    so that naming the account itself says "what it made", and no more;
  * rules in Windows' own network filter: that account cannot reach this
    computer (so not the office) or the home network, only the internet.
    Ports from 49152 on this computer stay open, because Python and others
    talk to themselves there.

A command then runs in three steps, and no step needs an administrator:

    --run     as the person: opens the job's folder to the account, makes a
              desktop nobody sees, and signs the account in. Everything it
              starts is in one job object, which ends with this process.
    --inside  as the account: gives up its privileges, and the right to write
              anywhere that is not named for this very folder.
    the command

What does not work in it: Windows' own secure connections (its curl, https in
PowerShell, .NET, cargo). Windows refuses them to any program that is limited in
where it may write. Node, npm, Python and git bring their own.

What this does not stop: reading files outside the person's home folder that
every account may read, such as on another drive, and reading the folders of
earlier jobs. The permissions on job folders stay after a job.

If any step fails the command does not run. Standard library only.

    os_sandbox_win.py --setup REQUEST | --remove REQUEST     as an administrator
    os_sandbox_win.py --run SPEC | --inside
"""
import base64
import ctypes
import hashlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import uuid

WIN = sys.platform == 'win32'
FAILED = 0x5AFE             # --run's exit code when the command was not started
VERSION = 1                 # raise it when setup has to be run again


class SandboxError(Exception):
    """The sandbox could not be used. The command was not run."""


if WIN:
    import ctypes.wintypes as w
    import msvcrt
    import winreg

    _P, _SZ, _S, _D, _H, _B = ctypes.c_void_p, ctypes.c_size_t, w.LPCWSTR, w.DWORD, w.HANDLE, w.BOOL
    _dll = {n: ctypes.WinDLL(n, use_last_error=True)
            for n in ('kernel32', 'advapi32', 'user32', 'crypt32', 'netapi32', 'shell32', 'fwpuclnt')}

    def _f(dll, name, res, *args):
        fn = getattr(_dll[dll], name)
        fn.restype, fn.argtypes = res, args
        return fn

    _close = _f('kernel32', 'CloseHandle', _B, _H)
    _free = _f('kernel32', 'LocalFree', _P, _P)
    _me = _f('kernel32', 'GetCurrentProcess', _H)
    _wait = _f('kernel32', 'WaitForSingleObject', _D, _H, _D)
    _code = _f('kernel32', 'GetExitCodeProcess', _B, _H, _P)
    _resume = _f('kernel32', 'ResumeThread', _D, _H)
    _end = _f('kernel32', 'TerminateProcess', _B, _H, w.UINT)
    _job_new = _f('kernel32', 'CreateJobObjectW', _H, _P, _S)
    _job_set = _f('kernel32', 'SetInformationJobObject', _B, _H, ctypes.c_int, _P, _D)
    _job_add = _f('kernel32', 'AssignProcessToJobObject', _B, _H, _H)
    _open_file = _f('kernel32', 'CreateFileW', _H, _S, _D, _D, _P, _D, _D, _H)
    _volume = _f('kernel32', 'GetVolumePathNameW', _B, _S, w.LPWSTR, _D)
    _volume_info = _f('kernel32', 'GetVolumeInformationW', _B, _S, w.LPWSTR, _D, _P, _P, _P, w.LPWSTR, _D)
    _token = _f('advapi32', 'OpenProcessToken', _B, _H, _D, _P)
    _token_get = _f('advapi32', 'GetTokenInformation', _B, _H, ctypes.c_int, _P, _D, _P)
    _token_set = _f('advapi32', 'SetTokenInformation', _B, _H, ctypes.c_int, _P, _D)
    _restrict = _f('advapi32', 'CreateRestrictedToken', _B, _H, _D, _D, _P, _D, _P, _D, _P, _P)
    _start_as = _f('advapi32', 'CreateProcessAsUserW', _B, _H, _S, w.LPWSTR, _P, _P, _B, _D, _P, _S, _P, _P)
    _start_logon = _f('advapi32', 'CreateProcessWithLogonW', _B, _S, _S, _S, _D, _S, w.LPWSTR, _D, _P, _S, _P, _P)
    _sid_from = _f('advapi32', 'ConvertStringSidToSidW', _B, _S, _P)
    _sid_text = _f('advapi32', 'ConvertSidToStringSidW', _B, _P, _P)
    _account = _f('advapi32', 'LookupAccountNameW', _B, _S, _S, _P, _P, w.LPWSTR, _P, _P)
    _name_of = _f('advapi32', 'LookupAccountSidW', _B, _S, _P, w.LPWSTR, _P, w.LPWSTR, _P, _P)
    _sd_from = _f('advapi32', 'ConvertStringSecurityDescriptorToSecurityDescriptorW', _B, _S, _D, _P, _P)
    _sd_text = _f('advapi32', 'ConvertSecurityDescriptorToStringSecurityDescriptorW', _B, _P, _D, _D, _P, _P)
    _sd_dacl = _f('advapi32', 'GetSecurityDescriptorDacl', _B, _P, _P, _P, _P)
    _sec_get = _f('advapi32', 'GetKernelObjectSecurity', _B, _H, _D, _P, _D, _P)
    _sec_set = _f('advapi32', 'SetKernelObjectSecurity', _B, _H, _D, _P)
    _set_named = _f('advapi32', 'SetNamedSecurityInfoW', _D, _S, ctypes.c_int, _D, _P, _P, _P, _P)
    _lsa_open = _f('advapi32', 'LsaOpenPolicy', ctypes.c_long, _P, _P, _D, _P)
    _lsa_add = _f('advapi32', 'LsaAddAccountRights', ctypes.c_long, _P, _P, _P, _D)
    _lsa_close = _f('advapi32', 'LsaClose', ctypes.c_long, _P)
    _station_new = _f('user32', 'CreateWindowStationW', _H, _S, _D, _D, _P)
    _station_use = _f('user32', 'SetProcessWindowStation', _B, _H)
    _station_now = _f('user32', 'GetProcessWindowStation', _H)
    _desktop_new = _f('user32', 'CreateDesktopW', _H, _S, _P, _P, _D, _D, _P)
    _object_info = _f('user32', 'GetUserObjectInformationW', _B, _H, ctypes.c_int, _P, _D, _P)
    _protect = _f('crypt32', 'CryptProtectData', _B, _P, _S, _P, _P, _P, _D, _P)
    _unprotect = _f('crypt32', 'CryptUnprotectData', _B, _P, _P, _P, _P, _P, _D, _P)
    _user_add = _f('netapi32', 'NetUserAdd', _D, _S, _D, _P, _P)
    _user_set = _f('netapi32', 'NetUserSetInfo', _D, _S, _S, _D, _P, _P)
    _user_del = _f('netapi32', 'NetUserDel', _D, _S, _S)
    _group_add = _f('netapi32', 'NetLocalGroupAddMembers', _D, _S, _S, _D, _P, _D)
    _group_new = _f('netapi32', 'NetLocalGroupAdd', _D, _S, _D, _P, _P)
    _group_del = _f('netapi32', 'NetLocalGroupDel', _D, _S, _S)
    _elevate = _f('shell32', 'ShellExecuteExW', _B, _P)
    _is_admin = _f('shell32', 'IsUserAnAdmin', _B)
    _fw_open = _f('fwpuclnt', 'FwpmEngineOpen0', _D, _S, _D, _P, _P, _P)
    _fw_close = _f('fwpuclnt', 'FwpmEngineClose0', _D, _H)
    _fw_layer_add = _f('fwpuclnt', 'FwpmSubLayerAdd0', _D, _H, _P, _P)
    _fw_layer_del = _f('fwpuclnt', 'FwpmSubLayerDeleteByKey0', _D, _H, _P)
    _fw_add = _f('fwpuclnt', 'FwpmFilterAdd0', _D, _H, _P, _P, _P)
    _fw_del = _f('fwpuclnt', 'FwpmFilterDeleteByKey0', _D, _H, _P)

    class _SidAttr(ctypes.Structure):
        _fields_ = [('sid', _P), ('attributes', _D)]

    class _Blob(ctypes.Structure):
        _fields_ = [('size', _D), ('data', _P)]

    class _StartupInfo(ctypes.Structure):
        _fields_ = [('cb', _D), ('reserved', w.LPWSTR), ('desktop', w.LPWSTR), ('title', w.LPWSTR),
                    ('numbers', _D * 7), ('flags', _D), ('show', w.WORD), ('cb2', w.WORD), ('reserved2', _P),
                    ('stdin', _H), ('stdout', _H), ('stderr', _H)]

    class _ProcessInfo(ctypes.Structure):
        _fields_ = [('process', _H), ('thread', _H), ('pid', _D), ('tid', _D)]

    class _SecurityAttributes(ctypes.Structure):
        _fields_ = [('size', _D), ('descriptor', _P), ('inherit', _B)]

    class _Execute(ctypes.Structure):
        _fields_ = [('cb', _D), ('mask', w.ULONG), ('window', _H), ('verb', _S), ('file', _S), ('args', _S),
                    ('folder', _S), ('show', ctypes.c_int), ('instance', _H), ('idlist', _P), ('cls', _S),
                    ('key', _H), ('hotkey', _D), ('icon', _H), ('process', _H)]

    class _User(ctypes.Structure):
        _fields_ = [('name', w.LPWSTR), ('password', w.LPWSTR), ('age', _D), ('priv', _D), ('home', w.LPWSTR),
                    ('comment', w.LPWSTR), ('flags', _D), ('script', w.LPWSTR)]

    class _LsaString(ctypes.Structure):
        _fields_ = [('length', w.USHORT), ('maximum', w.USHORT), ('text', w.LPWSTR)]

    class _LsaAttributes(ctypes.Structure):
        _fields_ = [('length', w.ULONG), ('root', _H), ('name', _P), ('attributes', w.ULONG), ('sd', _P), ('qos', _P)]

    _Guid = ctypes.c_ubyte * 16

    class _FwValue(ctypes.Structure):
        _fields_ = [('type', ctypes.c_int), ('value', ctypes.c_uint64)]

    class _FwCondition(ctypes.Structure):
        _fields_ = [('field', _Guid), ('match', ctypes.c_int), ('value', _FwValue)]

    class _FwSubLayer(ctypes.Structure):
        _fields_ = [('key', _Guid), ('name', _S), ('description', _S), ('flags', _D), ('provider', _P),
                    ('data', _Blob), ('weight', w.USHORT)]

    class _FwFilter(ctypes.Structure):
        _fields_ = [('key', _Guid), ('name', _S), ('description', _S), ('flags', _D), ('provider', _P),
                    ('data', _Blob), ('layer', _Guid), ('sublayer', _Guid), ('weight', _FwValue), ('count', _D),
                    ('conditions', _P), ('action', _D), ('action_key', _Guid), ('context', ctypes.c_uint64 * 2),
                    ('reserved', _P), ('id', ctypes.c_uint64), ('effective', _FwValue)]


def _need(ok, doing):
    if not ok:
        e = ctypes.get_last_error()
        raise SandboxError('%s (%s)' % (doing, ctypes.FormatError(e).strip().rstrip('.') or e))


def _zero(status, doing):
    if status:
        raise SandboxError('%s (0x%x)' % (doing, status & 0xFFFFFFFF))


def _sid(text):
    p = _P()
    _need(_sid_from(text, ctypes.byref(p)), 'a Windows account id was not understood')
    return p                    # small, few, and this process is short-lived


def _text_of(sid):
    p = _P()
    _need(_sid_text(sid, ctypes.byref(p)), 'a Windows account id was not understood')
    try:
        return ctypes.wstring_at(p.value)
    finally:
        _free(p)


def _descriptor(sddl):
    p = _P()
    _need(_sd_from(sddl, 1, ctypes.byref(p), None), 'Windows did not take the permissions')
    return p


def _token_info(token, what):
    n = _D()
    _token_get(token, what, None, 0, ctypes.byref(n))
    buf = ctypes.create_string_buffer(n.value)
    _need(_token_get(token, what, buf, n, ctypes.byref(n)), 'Windows would not say who this is')
    return buf


def _own_token():
    t = _H()
    _need(_token(_me(), 0xF01FF, ctypes.byref(t)), 'Windows would not say who this is')
    return t


def _my_sid():
    buf = _token_info(_own_token(), 1)
    return _text_of(ctypes.cast(buf, ctypes.POINTER(_SidAttr)).contents.sid)


def account_for(person):
    """The account for this person's office. One each, so two people sharing a
    computer do not share a sandbox."""
    return 'CafresoHQ_' + hashlib.sha256(person.encode()).hexdigest()[:8]


def _group_of(account):
    return account + '_folders'


def _sid_of_account(name):
    n, m, use = _D(256), _D(256), _D()
    buf, dom = ctypes.create_string_buffer(256), ctypes.create_unicode_buffer(256)
    if not _account(None, name, buf, ctypes.byref(n), dom, ctypes.byref(m), ctypes.byref(use)):
        return ''
    return _text_of(ctypes.addressof(buf))


def _mark(text):
    """An id that belongs to no account. It means only what we name it on."""
    h = struct.unpack('<4I', hashlib.sha256(text.encode('utf-8')).digest()[:16])
    return 'S-1-5-21-%d-%d-%d-%d' % h


# ── What the person's side remembers ────────────────────────────────────────
def _config_path():
    return os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'), 'CafresoHQ', 'sandbox.json')


def _config():
    try:
        with open(_config_path(), encoding='utf-8') as f:
            c = json.load(f)
        return c if c.get('version') == VERSION else {}
    except (OSError, ValueError, AttributeError):
        return {}


def _dpapi(call, data):
    buf = ctypes.create_string_buffer(data, len(data))
    given, got = _Blob(len(data), ctypes.addressof(buf)), _Blob()
    _need(call(ctypes.byref(given), None, None, None, None, 1, ctypes.byref(got)), 'Windows could not keep the password')
    try:
        return ctypes.string_at(got.data, got.size)
    finally:
        _free(got.data)


def supported():
    return WIN and sys.getwindowsversion().build >= 17763


def ready():
    """Whether setup has been done for this person and the account is there."""
    c = _config() if supported() else {}
    return bool(c and _sid_of_account(c['account']) == c['sid'])


# ── Setup, asked for by the person ──────────────────────────────────────────
def _as_admin(what, request):
    """Run this file as an administrator. Windows asks the person itself."""
    fd, path = tempfile.mkstemp(prefix='cafreso-', suffix='.json')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(request, f)
        x = _Execute(cb=ctypes.sizeof(_Execute), mask=0x40 | 0x400, verb='runas', file=_python(), show=0,
                     args=subprocess.list2cmdline(['-I', os.path.abspath(__file__), what, path]))
        if not _elevate(ctypes.byref(x)):
            if ctypes.get_last_error() == 1223:
                raise SandboxError('Windows asked for permission and the answer was no')
            _need(False, 'Windows would not start the setup')
        _wait(x.process, 180000)
        code = _D()
        _code(x.process, ctypes.byref(code))
        _close(x.process)
        with open(path, encoding='utf-8') as f:
            said = json.load(f)
        if code.value or not said.get('done'):
            raise SandboxError(said.get('error') or 'the setup did not finish')
        return said
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def set_up():
    """Ask Windows for an administrator's yes, once, and make the account."""
    if not supported():
        raise SandboxError('this sandbox needs Windows 10 version 1809 or later')
    person = _my_sid()
    password = secrets.token_urlsafe(32) + 'aA1!'       # any password policy
    said = _as_admin('--setup', {'person': person, 'password': password})
    keep = {'version': VERSION, 'account': account_for(person), 'sid': said['sid'], 'group': said['group'],
            'password': base64.b64encode(_dpapi(_protect, password.encode())).decode()}
    os.makedirs(os.path.dirname(_config_path()), exist_ok=True)
    with open(_config_path() + '.new', 'w', encoding='utf-8') as f:
        json.dump(keep, f)
    os.replace(_config_path() + '.new', _config_path())
    problem = _try_out()
    if problem:
        # On, it would refuse every command from now on. The account that was
        # made can do nothing by itself, and the next try uses it again.
        os.unlink(_config_path())
        sys.stderr.write('[sandbox] the first command did not run: %s\n' % problem)
        raise SandboxError('Windows on this PC would not run a command in the sandbox, so it stays off')


def _try_out():
    """One command that does nothing, all the way through. '' when it ran."""
    top = tempfile.mkdtemp(prefix='cafreso-')
    try:
        cwd, home, path = (os.path.join(top, n) for n in ('job', 'home', 'spec.json'))
        os.mkdir(cwd)
        os.mkdir(home)
        root = os.environ.get('SystemRoot', r'C:\Windows')
        env = {'SystemRoot': root, 'PATH': os.path.join(root, 'System32'), 'TEMP': home, 'TMP': home}
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({'line': '"%s" /d /s /c "exit 0"' % os.path.join(root, 'System32', 'cmd.exe'),
                       'cwd': cwd, 'home': home, 'env': env, 'reads': []}, f)
        r = subprocess.run(argv(path), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=60, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return '' if r.returncode == 0 else 'code 0x%x: %s' % (r.returncode & 0xFFFFFFFF, r.stdout.decode('utf-8', 'replace')[-2000:])
    except (OSError, subprocess.SubprocessError) as e:
        return str(e)
    finally:
        shutil.rmtree(top, ignore_errors=True)


def remove():
    _as_admin('--remove', {'person': _my_sid()})
    try:
        os.unlink(_config_path())
    except OSError:
        pass


# ── Setup, the administrator's side ─────────────────────────────────────────
_NEARBY4 = ('0.0.0.0/8', '10.0.0.0/8', '100.64.0.0/10', '169.254.0.0/16', '172.16.0.0/12', '192.168.0.0/16',
            '224.0.0.0/4', '240.0.0.0/4')
_NEARBY6 = ('fc00::/7', 'fe80::/10', 'ff00::/8')
_CONNECT = {4: 'c38d57d1-05a7-4c33-904f-7fbceee60e82', 6: '4a72393b-319f-44bc-84c3-ba54dcb3b6b4'}
_BY_USER = 'af043a0a-b34d-4f86-979c-c90371af6e66'
_BY_ADDRESS = 'b235ae9a-1d64-49b8-a44c-5ff3d9095045'
_BY_PORT = 'c35a604d-d22b-4e1a-91b4-68f674ee674b'
_BY_FLAGS = '632ce23b-5167-435c-86d7-e903684aa80c'
_HIDE = r'SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon\SpecialAccounts\UserList'


def _guid(g):
    return _Guid(*uuid.UUID(str(g)).bytes_le)


def _keys(account):
    space = uuid.uuid5(uuid.NAMESPACE_DNS, 'cafreso.com/sandbox/' + account)
    return space, [uuid.uuid5(space, 'rule-%d' % n) for n in range(4)]


def _network_rules(account, sid=''):
    """Replace the account's rules, or with no sid take them away."""
    space, keys = _keys(account)
    engine = _H()
    _zero(_fw_open(None, 10, None, None, ctypes.byref(engine)), 'the network rules could not be changed')
    try:
        for k in keys:
            _fw_del(engine, ctypes.byref(_guid(k)))
        _fw_layer_del(engine, ctypes.byref(_guid(space)))
        if not sid:
            return
        layer = _FwSubLayer(key=_guid(space), name='CafresoHQ sandbox', flags=1, weight=0xFFFF)
        _zero(_fw_layer_add(engine, ctypes.byref(layer), None), 'the network rules could not be made')
        # The command's token is a restricted one, which Windows checks twice:
        # as the account, and again by what it is restricted to (RC).
        sd, size = _P(), _D()
        _need(_sd_from('O:SYG:SYD:(A;;CC;;;%s)(A;;CC;;;RC)' % sid, 1, ctypes.byref(sd), ctypes.byref(size)),
              'the network rules could not be made')
        who = _Blob(size.value, sd)
        user = _FwCondition(_guid(_BY_USER), 0, _FwValue(14, ctypes.addressof(who)))
        n = iter(keys)
        for version, nearby in ((4, _NEARBY4), (6, _NEARBY6)):
            here = [user, _FwCondition(_guid(_BY_FLAGS), 6, _FwValue(3, 1)),
                    _FwCondition(_guid(_BY_PORT), 2, _FwValue(2, 49152))]
            held, near = [], [user]
            for net in map(ipaddress.ip_network, nearby):
                raw = struct.pack('=II', int(net.network_address), int(net.netmask)) if version == 4 else \
                    net.network_address.packed + bytes([net.prefixlen])
                held.append(ctypes.create_string_buffer(raw, len(raw)))
                near.append(_FwCondition(_guid(_BY_ADDRESS), 0,
                                         _FwValue(0x100 if version == 4 else 0x101, ctypes.addressof(held[-1]))))
            for name, conditions in (('this computer', here), ('the home network', near)):
                array = (_FwCondition * len(conditions))(*conditions)
                rule = _FwFilter(key=_guid(next(n)), name='CafresoHQ sandbox: not ' + name, flags=1,
                                 layer=_guid(_CONNECT[version]), sublayer=_guid(space), count=len(conditions),
                                 conditions=ctypes.addressof(array), action=0x1001)
                _zero(_fw_add(engine, ctypes.byref(rule), None, None), 'the network rules could not be made')
    finally:
        _fw_close(engine)


def _setup(request):
    person, password = str(request['person']), str(request['password'])
    if not re.fullmatch(r'S-1-[\d-]{5,180}', person) or len(password) < 32:
        raise SandboxError('the setup was asked for in a way it does not know')
    name = account_for(person)
    user = _User(name=name, password=password, priv=1, flags=0x1 | 0x40 | 0x10000,
                 comment='Runs commands for CafresoHQ, kept away from your files. Remove it from CafresoHQ.')
    status = _user_add(None, 1, ctypes.byref(user), None)
    if status == 2224:                          # there already: a new password for it
        fresh = ctypes.c_wchar_p(password)
        status = _user_set(None, name, 1003, ctypes.byref(fresh), None)
    _zero(status, 'the account could not be made')
    try:
        sid = _sid_of_account(name)
        member = ctypes.c_void_p(_sid(sid).value)
        own = ctypes.c_wchar_p(_group_of(name))
        status = _group_new(None, 0, ctypes.byref(own), None)
        _zero(0 if status == 1379 else status, 'its group could not be made')
        status = _group_add(None, _group_of(name), 0, ctypes.byref(member), 1)
        _zero(0 if status == 1378 else status, 'its group could not be made')
        group, n, m, use = ctypes.create_unicode_buffer(256), _D(256), _D(256), _D()
        _need(_name_of(None, _sid('S-1-5-32-545'), group, ctypes.byref(n), ctypes.create_unicode_buffer(256),
                       ctypes.byref(m), ctypes.byref(use)), 'the account could not be made')
        status = _group_add(None, group.value, 0, ctypes.byref(member), 1)
        _zero(0 if status == 1378 else status, 'the account could not be made')
        policy = _H()
        _zero(_lsa_open(None, ctypes.byref(_LsaAttributes()), 0x810, ctypes.byref(policy)), 'the account could not be limited')
        names = ('SeDenyNetworkLogonRight', 'SeDenyRemoteInteractiveLogonRight')
        rights = (_LsaString * 2)(*[_LsaString(2 * len(r), 2 * len(r) + 2, r) for r in names])
        _zero(_lsa_add(policy, _sid(sid), rights, 2), 'the account could not be limited')
        _lsa_close(policy)
        with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, _HIDE, 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as k:
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, 0)
        _network_rules(name, sid)
    except BaseException:
        _remove(request)                        # all of it or none of it
        raise
    return {'sid': sid, 'group': _sid_of_account(_group_of(name))}


def _remove(request):
    name = account_for(str(request['person']))
    _network_rules(name)
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _HIDE, 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as k:
            winreg.DeleteValue(k, name)
    except OSError:
        pass
    status = _user_del(None, name)
    _zero(0 if status == 2221 else status, 'the account could not be removed')
    status = _group_del(None, _group_of(name))
    _zero(0 if status in (2220, 1376) else status, 'its group could not be removed')
    return {}


def _admin_main(work, path):
    with open(path, encoding='utf-8') as f:
        request = json.load(f)
    try:
        if not _is_admin():
            raise SandboxError('this part needs an administrator')
        out = dict(work(request), done=True)
    except (SandboxError, OSError, KeyError) as e:
        out = {'error': str(e)}
    with open(path, 'w', encoding='utf-8') as f:    # and the password is gone from it
        json.dump(out, f)
    return 0 if out.get('done') else 1


# ── One command, the person's side ──────────────────────────────────────────
def _icacls(*args):
    exe = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'icacls.exe')
    r = subprocess.run([exe, *args], stdin=subprocess.DEVNULL, capture_output=True, text=True, errors='replace',
                       creationflags=subprocess.CREATE_NO_WINDOW)
    return r.returncode == 0


def _acl(handle):
    n = _D()
    _sec_get(handle, 4, None, 0, ctypes.byref(n))
    buf = ctypes.create_string_buffer(n.value)
    text = _P()
    if not _sec_get(handle, 4, buf, n, ctypes.byref(n)) or not _sd_text(buf, 1, 4, ctypes.byref(text), None):
        return ''
    try:
        return ctypes.wstring_at(text.value)
    finally:
        _free(text)


def _handle(path, access):
    h = _open_file(path, access, 7, None, 3, 0x02000000, None)
    return None if h in (None, ctypes.c_void_p(-1).value) else h


def _named(acl, *entries):
    """The permissions `acl` with these entries added, in the order Windows
    keeps: what is refused here, what is allowed here, what comes from above."""
    m = re.fullmatch(r'D:([A-Z]*)((?:\([^()]*\))*)', acl)
    if not m:
        return ''
    flags = m.group(1)
    if 'AI' in flags and 'AR' not in flags:
        flags += 'AR'                       # or Windows forgets which ones came from above
    rules = re.findall(r'\([^()]*\)', m.group(2))
    at = next((i for i, r in enumerate(rules) if r.startswith('(A;') or 'ID' in r.split(';')[1]), len(rules))
    return 'D:%s%s' % (flags, ''.join(rules[:at] + list(entries) + rules[at:]))


def _allow(path, rights, *sids):
    """Name these ids in the permissions of path and all in it. Skipped when
    the folder itself already has them: a big folder takes a while."""
    h = _handle(path, 0x20000)
    if not h:
        return False
    held = _acl(h)
    _close(h)
    want = [s for s in sids if not re.search(r'\(A;[^;]*;[^;]*;;;%s\)' % s, held)]
    if not want:
        return True
    new = _named(held, *['(A;%s;0x%x;;;%s)' % ('OICI' if os.path.isdir(path) else '', rights, s) for s in want])
    if not new:
        return False
    has, dacl, usual = _B(), _P(), _B()
    sd = _descriptor(new)
    return bool(_sd_dacl(sd, ctypes.byref(has), ctypes.byref(dacl), ctypes.byref(usual))
                and not _set_named(path, 1, 4, None, None, dacl, None))


def _allow_glance(path, sid):
    """Let `sid` see that this one folder is there, and nothing in it: programs
    such as node look at each folder on the way to their own. Written straight
    to the folder, because Windows' usual way goes on to visit everything below."""
    h = _handle(path, 0x60000)
    if not h:
        return
    try:
        held = _acl(h)
        new = '' if sid in held else _named(held, '(A;;0x100080;;;%s)' % sid)
        if new:
            _sec_set(h, 4, _descriptor(new))
    finally:
        _close(h)


_READ, _CHANGE = 0x1200A9, 0x1301BF         # what Windows calls Read & execute, and Modify


def _keeps_permissions(path):
    root, flags = ctypes.create_unicode_buffer(1024), _D()
    return bool(_volume(path, root, 1024)
                and _volume_info(root.value, None, 0, None, None, ctypes.byref(flags), None, 0) and flags.value & 8)


def _open_folders(sid, group, cwd, home, reads):
    for p in (cwd, home):
        if not _keeps_permissions(p):
            raise SandboxError('the drive this folder is on, %s, cannot keep anybody out of anything'
                               % os.path.splitdrive(p)[0])
    if not _allow(cwd, _CHANGE, group, _mark(os.path.normcase(cwd))) \
            or not _allow(home, _CHANGE, group, _mark('home')):
        raise SandboxError('Windows would not open the job folder to it')
    person = os.path.realpath(os.path.expanduser('~'))
    ours = [cwd, home]
    inside = os.path.normcase(person) + os.sep
    for p in reads:             # what is outside the person's home, any account may read already
        p = os.path.realpath(p)
        if os.path.exists(p) and os.path.normcase(p).startswith(inside):
            _allow(p, _READ, sid)
            ours.append(p)
    for p in ours:
        up = os.path.dirname(p)
        while up != os.path.dirname(up) and (os.path.normcase(up) + os.sep).startswith(inside):
            _allow_glance(up, sid)
            up = os.path.dirname(up)


def _give_back(cwd, person):
    """A .git made in there belongs to the account, and then the person's own
    git refuses to work with it."""
    try:
        for d in [cwd] + [e.path for e in os.scandir(cwd) if e.is_dir(follow_symlinks=False) and not e.is_junction()]:
            git = os.path.join(d, '.git')
            if os.path.isdir(git) and not os.path.islink(git) and not os.path.isjunction(git):
                for p in (git, d) if d != cwd else (git,):     # git looks at the folder around it too
                    _icacls(p, '/setowner', '*' + person, '/Q')
    except (OSError, AttributeError):
        pass


def _hidden_desktop():
    """A window station of our own: no screen to look at, no keyboard to press."""
    sa = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), _descriptor('D:(A;;GA;;;WD)(A;;GA;;;RC)'), False)
    station = _station_new(None, 0, 0x37F, ctypes.byref(sa))
    _need(station, 'a desktop could not be made for it')
    old = _station_now()
    _need(_station_use(station), 'a desktop could not be made for it')
    desktop = _desktop_new('work', None, None, 0, 0x1FF, ctypes.byref(sa))
    problem = ctypes.get_last_error()
    _station_use(old)
    ctypes.set_last_error(problem)
    _need(desktop, 'a desktop could not be made for it')
    name = ctypes.create_unicode_buffer(256)
    _object_info(station, 2, name, 512, None)
    return name.value + '\\work', (station, desktop)


def _startup(desktop, stdin, out):
    for h in (stdin, out):
        os.set_handle_inheritable(h, True)
    return _StartupInfo(cb=ctypes.sizeof(_StartupInfo), desktop=desktop, flags=0x100, stdin=stdin, stdout=out, stderr=out)


def _environment(env):
    return ctypes.create_unicode_buffer(
        ''.join('%s=%s\0' % kv for kv in sorted(env.items(), key=lambda kv: kv[0].upper())) + '\0')


def _finish(process):
    _wait(process, 0xFFFFFFFF)
    code = _D()
    _code(process, ctypes.byref(code))
    return code.value


def _run(path):
    with open(path, encoding='utf-8') as f:
        spec = json.load(f)
    c = _config()
    if not c or _sid_of_account(c['account']) != c['sid']:
        raise SandboxError('the sandbox account is not there; turn the sandbox on again')
    cwd, home = os.path.realpath(spec['cwd']), os.path.realpath(spec['home'])
    me = os.path.abspath(__file__)
    _open_folders(c['sid'], c['group'], cwd, home, [*spec['reads'], sys.base_prefix, me])
    job = _job_new(None, None)
    _need(job, 'its limits could not be set')
    # All of it ends when this process does; 512 programs at most; no clipboard,
    # no other program's windows, no signing the person out.
    limits = struct.pack('@qqIxxxxPPIxxxxPII', 0, 0, 0x2008, 0, 0, 512, 0, 0, 0) + b'\0' * 80
    ui = struct.pack('@I', 0xFF)
    _need(_job_set(job, 9, limits, len(limits)) and _job_set(job, 4, ui, len(ui)), 'its limits could not be set')
    desktop, _hold = _hidden_desktop()
    inside = json.dumps({'line': spec['line'], 'cwd': cwd, 'env': spec['env'], 'desktop': desktop,
                         'marks': [_mark(os.path.normcase(cwd)), _mark('home')]}).encode()
    r, wr = os.pipe()
    # The hidden desktop is for the command. This first process, which runs only
    # this file, starts on the person's: on some Windows 11 PCs a sign-in that
    # names another desktop starts a process that cannot load user32.
    si = _startup(None, msvcrt.get_osfhandle(r), msvcrt.get_osfhandle(1))
    pi = _ProcessInfo()
    password = _dpapi(_unprotect, base64.b64decode(c['password'])).decode()
    line = ctypes.create_unicode_buffer(subprocess.list2cmdline([_python(), '-I', me, '--inside']))
    # Suspended until it is in the job. No profile is loaded: it has none.
    basic = {k: v for k, v in os.environ.items() if k.upper() in ('SYSTEMROOT', 'SYSTEMDRIVE', 'WINDIR', 'PATH')}
    _need(_start_logon(c['account'], '.', password, 0, None, line, 0x4 | 0x400 | 0x08000000, _environment(basic),
                       cwd, ctypes.byref(si), ctypes.byref(pi)), 'Windows would not sign the sandbox account in')
    if not _job_add(job, pi.process):
        _end(pi.process, 1)
        _need(False, 'its limits could not be set')
    _resume(pi.thread)
    os.close(r)
    with os.fdopen(wr, 'wb') as f:
        f.write(inside)
    code = _finish(pi.process)
    _close(job)
    _give_back(cwd, _my_sid())
    return code


# ── One command, the account's side ─────────────────────────────────────────
def _inside():
    spec = json.loads(sys.stdin.buffer.read())
    # The command is this same account, so shut this process to it first.
    _need(_sec_set(_me(), 4, _descriptor('D:P(A;;GA;;;SY)')), 'its rights could not be cut')
    token, me = _own_token(), _my_sid()
    # It may write only where one of these is named: this folder, the commands'
    # own home, what it makes itself (some programs name only the account), and
    # NUL and the like, which name everyone. Never the logon id or RESTRICTED
    # (S-1-5-12): the logon id in this token is the person's own, and their
    # screen and clipboard are open to both.
    marks = [*spec['marks'], me, 'S-1-1-0']
    only = (_SidAttr * len(marks))(*[_SidAttr(_sid(s), 0) for s in marks])
    small = _H()
    _need(_restrict(token, 0x1 | 0x8, 0, None, 0, None, len(marks), only, ctypes.byref(small)), 'its rights could not be cut')
    has, dacl, usual = _B(), _P(), _B()
    sd = _descriptor('D:(A;;GA;;;%s)(A;;GA;;;SY)' % me)
    _need(_sd_dacl(sd, ctypes.byref(has), ctypes.byref(dacl), ctypes.byref(usual))
          and _token_set(small, 6, ctypes.byref(dacl), ctypes.sizeof(dacl)), 'its rights could not be cut')
    with open(os.devnull, 'rb') as null:
        si = _startup(spec['desktop'], msvcrt.get_osfhandle(null.fileno()), msvcrt.get_osfhandle(1))
        pi = _ProcessInfo()
        _need(_start_as(small, None, ctypes.create_unicode_buffer(spec['line']), None, None, True, 0x400 | 0x08000000,
                        _environment(spec['env']), spec['cwd'], ctypes.byref(si), ctypes.byref(pi)),
              'Windows would not start it')
    return _finish(pi.process)


def _python():
    # Not a venv's python.exe: that one only starts the real one.
    return getattr(sys, '_base_executable', '') or sys.executable


def argv(spec_path):
    """What the office starts. Ending that process ends the command."""
    return [_python(), '-I', os.path.abspath(__file__), '--run', spec_path]


def main(args):
    work = {'--setup': _setup, '--remove': _remove}.get(args[0] if args else '')
    if work and len(args) == 2:
        return _admin_main(work, args[1])
    try:
        if args[:1] == ['--run'] and len(args) == 2:
            return _run(args[1])
        if args == ['--inside']:
            return _inside()
    except (SandboxError, OSError) as e:
        sys.stdout.buffer.write(str(e).encode('utf-8', 'replace'))
        sys.stdout.buffer.flush()
        return FAILED
    sys.stderr.write('usage: see the top of this file\n')
    return 2


if __name__ == '__main__':
    code = main(sys.argv[1:])
    sys.stdout.flush()
    if WIN:                     # whole exit codes, which sys.exit cuts short
        _f('kernel32', 'ExitProcess', None, w.UINT)(code & 0xFFFFFFFF)
    sys.exit(code)
