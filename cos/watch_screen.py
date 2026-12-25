"""Watch: carrying a room's screen to the person's page, and deciding what may go back.

A room's screen is either Obsidian Screen (the screen software on Cafreso
Linux) or a plain VNC server. The page never talks to either. It talks to the
office, over one WebSocket, in the words of the Obsidian Screen protocol:

    office -> page   binary  1 tile   u16 x, y, w, h, u8 format (1 JPEG, 2 PNG), image
                             2 cursor (passed on as it comes)
                             3 frame end, u32 seq
                     text    {"t":"hello","w","h"} {"t":"size","w","h"} {"t":"pong","n"}
                             {"t":"bye","reason"}
    page -> office   text    {"t":"ack","seq"} {"t":"refresh"} {"t":"ping","n"} {"t":"quality","q"}
                             and, from the one person who is driving:
                             {"t":"move","x","y"} {"t":"btn","b","down"} {"t":"wheel","dx","dy"}
                             {"t":"key","sym","down"} {"t":"type","text"} {"t":"clip","text"}

Every message from a page passes `may_send` here, in the office, before
anything is passed on. A watcher's keys and pointer stop at that line whatever
its page does. For a VNC room nothing a page sends is ever forwarded as bytes:
the office writes the VNC messages itself, and writes input only for the driver.

Standard library only.
"""
import base64
import hashlib
import json
import os
import socket
import struct
import threading
import time
import zlib

GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'

# What a page may send. Anything not named is dropped.
WATCHING = ('ack', 'refresh', 'ping', 'quality')
DRIVING = WATCHING + ('move', 'btn', 'wheel', 'key', 'type', 'clip')
INPUT = ('move', 'btn', 'wheel', 'key', 'type', 'clip')


def may_send(kind, driving):
    """The one rule: a watcher asks for pictures, a driver may also touch."""
    return kind in (DRIVING if driving else WATCHING)


class ScreenError(Exception):
    """The screen could not be reached or understood. The text is for a person."""


# ---- WebSocket, both ends -----------------------------------------------------

class WS(object):
    """One end of a WebSocket on a connected socket. recv() gives (opcode,
    bytes) for text (1) and binary (2) messages, and (None, None) once the
    other side has gone. Pings are answered here."""

    def __init__(self, sock, client=False, rest=b''):
        self.sock = sock
        self.client = client            # a client masks what it sends
        self.buf = rest
        self.lock = threading.Lock()
        self.open = True

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(max(65536, n - len(self.buf)))
            if not chunk:
                raise ConnectionError('closed')
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv(self):
        parts, kind = [], None
        try:
            while True:
                b0, b1 = struct.unpack('!BB', self._read(2))
                op, n = b0 & 0x0F, b1 & 0x7F
                if n == 126:
                    (n,) = struct.unpack('!H', self._read(2))
                elif n == 127:
                    (n,) = struct.unpack('!Q', self._read(8))
                if n > 64 * 1024 * 1024:
                    raise ConnectionError('too big')
                mask = self._read(4) if b1 & 0x80 else None
                data = self._read(n)
                if mask and n:
                    data = _xor(data, mask)
                if op == 0x8:
                    self.close()
                    return None, None
                if op == 0x9:
                    self._frame(0xA, data)
                    continue
                if op == 0xA:
                    continue
                if op in (0x1, 0x2):
                    kind = op
                parts.append(data)
                if b0 & 0x80 and kind:
                    return kind, b''.join(parts)
        except (OSError, ConnectionError, struct.error, ValueError):
            self.open = False
            return None, None

    def _frame(self, op, data):
        n = len(data)
        head = bytes([0x80 | op])
        m = 0x80 if self.client else 0
        if n < 126:
            head += bytes([m | n])
        elif n < 65536:
            head += bytes([m | 126]) + struct.pack('!H', n)
        else:
            head += bytes([m | 127]) + struct.pack('!Q', n)
        if self.client:
            mask = os.urandom(4)
            data = mask + _xor(data, mask)
        with self.lock:
            self.sock.sendall(head + data)

    def send(self, data):
        """A str goes as text, bytes as binary. False when the other side has gone."""
        if not self.open:
            return False
        try:
            if isinstance(data, str):
                self._frame(0x1, data.encode('utf-8'))
            else:
                self._frame(0x2, bytes(data))
            return True
        except (OSError, ValueError):
            self.open = False
            return False

    def say(self, **msg):
        return self.send(json.dumps(msg))

    def close(self):
        if self.open:
            self.open = False
            try:
                self._frame(0x8, b'')
            except (OSError, ValueError):
                pass
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


def _xor(data, mask):
    n = len(data)
    key = (mask * (n // 4 + 1))[:n]
    return (int.from_bytes(data, 'big') ^ int.from_bytes(key, 'big')).to_bytes(n, 'big')


def wants_websocket(handler):
    return 'websocket' in (handler.headers.get('Upgrade', '') or '').lower() and bool(handler.headers.get('Sec-WebSocket-Key'))


def same_site(handler):
    """A page from somewhere else must not open the screen. Browsers always
    say where a WebSocket comes from; a tool with no Origin is the person's own."""
    origin = (handler.headers.get('Origin', '') or '').strip()
    if not origin:
        return True
    allowed = getattr(handler, '_app_origins', None)
    try:
        if allowed and origin in allowed():
            return True
    except Exception:
        pass
    host = (handler.headers.get('Host', '') or '').strip().lower()
    return bool(host) and origin.lower().split('://', 1)[-1] == host


def accept(handler):
    """Answer the page's handshake on the office's own connection."""
    key = handler.headers.get('Sec-WebSocket-Key', '')
    token = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
    handler.wfile.write(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                         'Sec-WebSocket-Accept: %s\r\n\r\n' % token).encode('latin-1'))
    handler.wfile.flush()
    handler.close_connection = True
    sock = handler.connection
    sock.settimeout(None)
    return WS(sock)


def dial(host, port, path, headers=None, timeout=10):
    """Open a WebSocket to a screen as a client."""
    try:
        sock = socket.create_connection((host, int(port)), timeout=timeout)
    except OSError:
        raise ScreenError('The room\'s screen is not answering.')
    key = base64.b64encode(os.urandom(16)).decode()
    lines = ['GET %s HTTP/1.1' % path, 'Host: %s:%s' % (host, port), 'Upgrade: websocket', 'Connection: Upgrade',
             'Sec-WebSocket-Key: ' + key, 'Sec-WebSocket-Version: 13']
    lines += ['%s: %s' % kv for kv in (headers or {}).items()]
    try:
        sock.sendall(('\r\n'.join(lines) + '\r\n\r\n').encode('latin-1'))
        got = b''
        while b'\r\n\r\n' not in got:
            chunk = sock.recv(4096)
            if not chunk or len(got) > 65536:
                raise ScreenError('The room\'s screen is not answering.')
            got += chunk
    except OSError:
        sock.close()
        raise ScreenError('The room\'s screen is not answering.')
    head, rest = got.split(b'\r\n\r\n', 1)
    if b' 101 ' not in head.split(b'\r\n', 1)[0] + b' ':
        sock.close()
        raise ScreenError('The room\'s screen did not let the office in.')
    sock.settimeout(None)
    return WS(sock, client=True, rest=rest)


# ---- pictures -------------------------------------------------------------------

def _chunk(kind, data):
    return struct.pack('!I', len(data)) + kind + data + struct.pack('!I', zlib.crc32(kind + data) & 0xffffffff)


def png(w, h, rgbx):
    """A PNG from w*h pixels of 4 bytes each, red first. The fourth byte is ignored."""
    px = bytearray(rgbx)
    px[3::4] = b'\xff' * (w * h)
    stride = w * 4
    rows = b''.join(b'\x00' + px[i:i + stride] for i in range(0, len(px), stride))
    return (b'\x89PNG\r\n\x1a\n' + _chunk(b'IHDR', struct.pack('!IIBBBBB', w, h, 8, 6, 0, 0, 0))
            + _chunk(b'IDAT', zlib.compress(rows, 1)) + _chunk(b'IEND', b''))


def tile(x, y, w, h, fmt, image):
    return struct.pack('!BHHHHB', 1, x, y, w, h, fmt) + image


def frame_end(seq):
    return struct.pack('!BI', 3, seq & 0xffffffff)


# ---- a VNC client, just enough ----------------------------------------------------

class Rfb(object):
    """Speaks to a VNC server as a client: raw pixels in, keys and pointer out."""

    def __init__(self, host, port, timeout=10):
        self.host, self.port, self.timeout = host, int(port), timeout
        self.sock = None
        self.w = self.h = 0
        self.name = ''
        self.lock = threading.Lock()
        self.buttons = 0
        self.x = self.y = 0

    def _read(self, n):
        out = bytearray()
        while len(out) < n:
            chunk = self.sock.recv(min(1 << 20, n - len(out)))
            if not chunk:
                raise ConnectionError('closed')
            out += chunk
        return bytes(out)

    def _write(self, data):
        with self.lock:
            self.sock.sendall(data)

    def connect(self):
        try:
            self.sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
            hello = self._read(12)
            if not hello.startswith(b'RFB '):
                raise ScreenError('The room\'s screen speaks something the office does not know.')
            minor = int(hello[8:11])
            mine = 8 if minor >= 8 else 7 if minor == 7 else 3
            self.sock.sendall(b'RFB 003.%03d\n' % mine)
            if mine == 3:
                (kind,) = struct.unpack('!I', self._read(4))
                if kind != 1:
                    raise ScreenError('The room\'s screen asks for a password the office was not given.')
            else:
                n = self._read(1)[0]
                if n == 0:
                    raise ScreenError('The room\'s screen turned the office away.')
                if 1 not in self._read(n):
                    raise ScreenError('The room\'s screen asks for a password the office was not given.')
                self.sock.sendall(b'\x01')
                if mine == 8 and struct.unpack('!I', self._read(4))[0] != 0:
                    raise ScreenError('The room\'s screen turned the office away.')
            self.sock.sendall(b'\x01')                                   # shared: never push another viewer out
            self.w, self.h = struct.unpack('!HH', self._read(4))
            self._read(16)
            (n,) = struct.unpack('!I', self._read(4))
            self.name = self._read(n).decode('utf-8', 'replace') if n < 4096 else ''
            # Pixels as red, green, blue, spare: four bytes, ready for a picture.
            self.sock.sendall(struct.pack('!BxxxBBBBHHHBBBxxx', 0, 32, 24, 0, 1, 255, 255, 255, 0, 8, 16))
            self.sock.sendall(struct.pack('!BxHii', 2, 2, 0, -223))        # raw, and tell us when the size changes
            self.sock.settimeout(None)
        except ScreenError:
            self.close()
            raise
        except (OSError, ConnectionError, ValueError, struct.error, IndexError):
            self.close()
            raise ScreenError('The room\'s screen is not answering.')
        return self

    def request(self, incremental=True):
        self._write(struct.pack('!BBHHHH', 3, 1 if incremental else 0, 0, 0, self.w, self.h))

    def read_update(self):
        """Wait for the next picture. Returns ([(x, y, w, h, pixels)], resized)."""
        while True:
            kind = self._read(1)[0]
            if kind == 0:
                (n,) = struct.unpack('!xH', self._read(3))
                rects, resized = [], False
                for _ in range(n):
                    x, y, w, h, enc = struct.unpack('!HHHHi', self._read(12))
                    if enc == 0:
                        rects.append((x, y, w, h, self._read(w * h * 4)))
                    elif enc == -223:
                        self.w, self.h, resized = w, h, True
                    else:
                        raise ConnectionError('an encoding nobody asked for')
                return rects, resized
            if kind == 1:
                (n,) = struct.unpack('!xHH', self._read(5))[1:]
                self._read(n * 6)
            elif kind == 2:
                pass
            elif kind == 3:
                (n,) = struct.unpack('!xxxI', self._read(7))
                self._read(n)
            else:
                raise ConnectionError('a message nobody knows')

    def key(self, sym, down):
        self._write(struct.pack('!BBxxI', 4, 1 if down else 0, int(sym) & 0xffffffff))

    def pointer(self, x=None, y=None):
        if x is not None:
            self.x, self.y = max(0, min(int(x), max(0, self.w - 1))), max(0, min(int(y), max(0, self.h - 1)))
        self._write(struct.pack('!BBHH', 5, self.buttons & 0xff, self.x, self.y))

    def button(self, b, down):
        bit = 1 << (int(b) - 1)
        self.buttons = (self.buttons | bit) if down else (self.buttons & ~bit)
        self.pointer()

    def close(self):
        s, self.sock = self.sock, None
        if s:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass


def keysym_of(ch):
    if ch in '\n\r':
        return 0xff0d
    if ch == '\t':
        return 0xff09
    if ch == '\b':
        return 0xff08
    return ord(ch) if ord(ch) < 0x100 else 0x1000000 + ord(ch)


def _int(v, lo, hi):
    try:
        return max(lo, min(int(v), hi))
    except (TypeError, ValueError):
        return lo


# ---- the two kinds of screen ----------------------------------------------------------

class VncSource(object):
    """A VNC room. The office is the VNC client; the page gets pictures."""

    kind = 'vnc'

    def __init__(self, screen, driving=False, name=''):
        self.rfb = Rfb(screen.get('host') or '127.0.0.1', screen.get('port') or 5900)
        self.acked = threading.Event()
        self.full = False
        self.closed = False

    def open(self):
        self.rfb.connect()
        return self

    def pump(self, page):
        rfb, seq = self.rfb, 0
        page.say(t='hello', w=rfb.w, h=rfb.h, version=1, name=rfb.name or 'Room')
        rfb.request(False)
        try:
            while page.open and not self.closed:
                rects, resized = rfb.read_update()
                if resized:
                    page.say(t='size', w=rfb.w, h=rfb.h)
                    rfb.request(False)
                    continue
                began = time.time()
                if rects:
                    self.acked.clear()
                    for x, y, w, h, px in rects:
                        if w and h and not page.send(tile(x, y, w, h, 2, png(w, h, px))):
                            return
                    seq += 1
                    if not page.send(frame_end(seq)):
                        return
                    # A page that falls behind gets fewer, fresher pictures, not a queue.
                    self.acked.wait(5)
                time.sleep(max(0.0, 0.06 - (time.time() - began)))
                full, self.full = self.full, False
                rfb.request(not full)
        except (OSError, ConnectionError, struct.error, AttributeError):
            pass

    def from_page(self, msg, driving):
        t = msg.get('t')
        if t == 'ack':
            self.acked.set()
            return
        if t == 'refresh':
            self.full = True
            self.acked.set()
            return
        if not driving or t not in INPUT:
            return                              # nothing else is ever written to the room
        rfb = self.rfb
        try:
            if t == 'move':
                rfb.pointer(_int(msg.get('x'), 0, 65535), _int(msg.get('y'), 0, 65535))
            elif t == 'btn' and msg.get('b') in (1, 2, 3):
                rfb.button(msg['b'], bool(msg.get('down')))
            elif t == 'wheel':
                for step, up, down in ((_int(msg.get('dy'), -20, 20), 4, 5), (_int(msg.get('dx'), -20, 20), 6, 7)):
                    for _ in range(abs(step)):
                        rfb.button(down if step > 0 else up, True)
                        rfb.button(down if step > 0 else up, False)
            elif t == 'key':
                rfb.key(_int(msg.get('sym'), 0, 0x1ffffff), bool(msg.get('down')))
            elif t == 'type':
                for ch in str(msg.get('text') or '')[:4096]:
                    rfb.key(keysym_of(ch), True)
                    rfb.key(keysym_of(ch), False)
        except (OSError, AttributeError):
            pass

    def close(self):
        self.closed = True
        self.acked.set()
        self.rfb.close()


class ObsidianSource(object):
    """A room whose screen is Obsidian Screen. A watcher's connection is
    opened as watch-only there too, so the room's own screen software also
    refuses its input; the driver's connection takes the wheel by name."""

    kind = 'obsidian'

    def __init__(self, screen, driving=False, name=''):
        self.screen, self.driving, self.name = screen, driving, name
        self.up = None

    @staticmethod
    def auth(screen, driving=True):
        watch = screen.get('watch_password') or ''
        user, pw = ('watcher', watch) if (watch and not driving) else ('browser', screen.get('password') or '')
        return {'Authorization': 'Basic ' + base64.b64encode(('%s:%s' % (user, pw)).encode()).decode()}

    def open(self):
        s = self.screen
        self.up = dial(s.get('host') or '127.0.0.1', s.get('port') or 5900,
                       '/websockify' + ('' if self.driving else '?watch=1'), self.auth(s, self.driving))
        if self.driving:
            self.up.say(t='take', name=self.name or 'The person')
        return self

    def pump(self, page):
        while page.open:
            op, data = self.up.recv()
            if op is None:
                return
            if op == 1:
                try:
                    kind = json.loads(data.decode('utf-8')).get('t')
                except (ValueError, AttributeError):
                    continue
                if kind in ('video', 'driver') or (kind == 'clip' and not self.driving):
                    continue                    # the office speaks for who is driving; pictures come as tiles
                if not page.send(data.decode('utf-8')):
                    return
            elif data[:1] in (b'\x01', b'\x02', b'\x03'):
                if not page.send(data):
                    return

    def from_page(self, msg, driving):
        if may_send(msg.get('t'), driving and self.driving):
            self.up.send(json.dumps(msg))

    def close(self):
        if self.up:
            self.up.close()

    @classmethod
    def hand_back(cls, screen, note=''):
        """Tell the room's screen the wheel is free again."""
        try:
            up = dial(screen.get('host') or '127.0.0.1', screen.get('port') or 5900, '/websockify', cls.auth(screen), timeout=3)
        except ScreenError:
            return False
        up.say(t='give', note=str(note or '')[:500])
        time.sleep(0.05)
        up.close()
        return True


def source_for(screen, driving=False, name=''):
    kind = (screen or {}).get('kind')
    if kind == 'vnc':
        return VncSource(screen, driving, name)
    if kind in ('obsidian', 'obsidian-screen'):
        return ObsidianSource(screen, driving, name)
    return None


class Relay(object):
    """One page watching one room. `driving()` is asked again for every
    message, so the moment the person hands back their keys stop counting."""

    def __init__(self, page, source, driving, dropped=None):
        self.page, self.source, self.driving, self.dropped = page, source, driving, dropped
        self.passed = 0

    def run(self):
        page, source = self.page, self.source
        t = threading.Thread(target=self._pump, name='watch-screen', daemon=True)
        t.start()
        try:
            while True:
                op, data = page.recv()
                if op is None:
                    break
                if op != 1:
                    continue
                try:
                    msg = json.loads(data.decode('utf-8'))
                    kind = msg.get('t')
                except (ValueError, AttributeError):
                    continue
                if kind == 'ping':
                    page.say(t='pong', n=msg.get('n'))
                    continue
                driving = bool(self.driving())
                if not may_send(kind, driving):
                    if self.dropped:
                        self.dropped(kind)
                    continue
                if kind in INPUT:
                    self.passed += 1
                source.from_page(msg, driving)
        finally:
            source.close()
            page.close()

    def _pump(self):
        try:
            self.source.pump(self.page)
        finally:
            self.page.close()
            self.source.close()

    def end(self, reason):
        """Close this page's picture on purpose (the mode changed, the room went)."""
        self.page.say(t='bye', reason=reason)
        self.page.close()
        self.source.close()
