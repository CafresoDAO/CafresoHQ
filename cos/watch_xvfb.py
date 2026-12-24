"""A small VNC server for a room whose desktop is Xvfb and nothing else.

Cafreso Linux has Obsidian Screen. A plain Linux machine often has Xvfb and
no screen software at all, and then a room would have a desktop nobody can
see. This gives that desktop a VNC door with the standard library alone:

    Xvfb :77 -screen 0 1280x800x24 -fbdir /some/folder &
    python3 -m cos.watch_xvfb --display :77 --fbdir /some/folder --port 5977

Pictures come straight from the file Xvfb keeps its screen in (-fbdir). Keys
and the pointer go in through XTEST, spoken to the X server directly. It
listens on this computer only, asks for no password, and so must only ever
be reached through the office, which decides who may type (cos/watch.py).

Linux and Mac only (X over a local socket); nothing here runs on import.
"""
import argparse
import mmap
import os
import select
import socket
import struct
import sys
import threading
import time

BAND = 32           # rows compared and sent together


class X(object):
    """The little of X11 that pressing keys needs."""

    def __init__(self, display):
        num = str(display).split(':')[-1].split('.')[0]
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect('/tmp/.X11-unix/X' + num)
        self.lock = threading.Lock()
        self.sock.sendall(struct.pack('<BxHHHHxx', 0x6c, 11, 0, 0, 0))
        head = self._read(8)
        ok, extra = head[0], struct.unpack('<H', head[6:8])[0]
        body = self._read(extra * 4)
        if ok != 1:
            raise OSError('the X server said no')
        vendor_len = struct.unpack('<H', body[16:18])[0]
        formats = body[21]
        self.min_key, self.max_key = body[26], body[27]
        at = 32 + ((vendor_len + 3) & ~3) + 8 * formats
        self.root = struct.unpack('<I', body[at:at + 4])[0]
        self.w, self.h = struct.unpack('<HH', body[at + 20:at + 24])
        name = b'XTEST'
        reply = self._ask(struct.pack('<BxHHxx', 98, 2 + (len(name) + 3) // 4, len(name)) + name + b'\0' * (-len(name) % 4))
        if not reply[8]:
            raise OSError('this X server cannot be given keys (no XTEST)')
        self.xtest = reply[9]
        n = self.max_key - self.min_key + 1
        reply = self._ask(struct.pack('<BxHBBxx', 101, 2, self.min_key, n))
        per = reply[1]
        syms = struct.unpack('<%dI' % (n * per), reply[32:32 + n * per * 4])
        self.keys = {}
        for i in range(n):
            for level in range(min(per, 2)):
                sym = syms[i * per + level]
                if sym and sym not in self.keys:
                    self.keys[sym] = (self.min_key + i, level == 1)
        self.shift_key = self.keys.get(0xffe1, (0, False))[0]
        self.shift_held = False

    def _read(self, n):
        out = b''
        while len(out) < n:
            chunk = self.sock.recv(n - len(out))
            if not chunk:
                raise OSError('the X server went away')
            out += chunk
        return out

    def _ask(self, request):
        with self.lock:
            self.sock.sendall(request)
            while True:
                head = self._read(32)
                if head[0] == 1:
                    return head + self._read(struct.unpack('<I', head[4:8])[0] * 4)
                if head[0] == 0:
                    raise OSError('the X server refused a request')

    def _fake(self, kind, detail, x=0, y=0):
        with self.lock:
            self.sock.sendall(struct.pack('<BBHBBxxIIxxxxxxxxhhxxxxxxxB', self.xtest, 2, 9, kind, detail, 0,
                                          self.root if kind == 6 else 0, x, y, 0))

    def sync(self):
        self._ask(struct.pack('<BxH', 43, 1))           # GetInputFocus: the server has seen everything before it

    def move(self, x, y):
        self._fake(6, 0, max(0, min(int(x), self.w - 1)), max(0, min(int(y), self.h - 1)))

    def button(self, b, down):
        self._fake(4 if down else 5, int(b))

    def key(self, sym, down):
        if sym in (0xffe1, 0xffe2):
            self.shift_held = down
        hit = self.keys.get(sym)
        if not hit and 0x41 <= sym <= 0x5a:
            hit = (self.keys.get(sym + 32, (0, False))[0], True)
        if not hit or not hit[0]:
            return
        code, shifted = hit
        if down and shifted and not self.shift_held and self.shift_key:
            self._fake(2, self.shift_key)
            self._fake(2, code)
            self._fake(3, self.shift_key)
            return
        self._fake(2 if down else 3, code)

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


class Screen(object):
    """The picture, read from the file Xvfb was started with (-fbdir)."""

    def __init__(self, fbdir):
        path = os.path.join(fbdir, 'Xvfb_screen0')
        self.f = open(path, 'rb')
        self.map = mmap.mmap(self.f.fileno(), 0, access=mmap.ACCESS_READ)
        head = struct.unpack('>25I', self.map[:100])
        size, _, _, depth, self.w, self.h = head[:6]
        bpp, self.stride, colours = head[11], head[12], head[19]
        if bpp != 32 or depth < 24:
            raise OSError('start Xvfb with a 24-bit screen')
        self.at = size + colours * 12

    def grab(self):
        """The whole screen as blue, green, red, spare: w*h*4 bytes."""
        raw = self.map[self.at:self.at + self.stride * self.h]
        if self.stride == self.w * 4:
            return raw
        return b''.join(raw[y * self.stride:y * self.stride + self.w * 4] for y in range(self.h))


def _ordered(px, r, g, b):
    """Our blue-green-red bytes, in the order the viewer asked for."""
    if (r, g, b) == (2, 1, 0):
        return px
    out = bytearray(len(px))
    out[r::4], out[g::4], out[b::4] = px[2::4], px[1::4], px[0::4]
    return bytes(out)


def _serve_one(conn, screen, x, stop):
    def read(n):
        out = b''
        while len(out) < n:
            chunk = conn.recv(n - len(out))
            if not chunk:
                raise ConnectionError()
            out += chunk
        return out

    try:
        conn.sendall(b'RFB 003.008\n')
        read(12)
        conn.sendall(b'\x01\x01')                                       # one way in: no password
        read(1)
        conn.sendall(struct.pack('!I', 0))
        read(1)
        w, h = screen.w, screen.h
        name = b'Room'
        conn.sendall(struct.pack('!HHBBBBHHHBBBxxxI', w, h, 32, 24, 0, 1, 255, 255, 255, 16, 8, 0, len(name)) + name)
        order = (2, 1, 0)
        last, want, full, buttons = None, False, True, 0
        while not stop.is_set():
            ready, _, _ = select.select([conn], [], [], 0.04)
            if ready:
                kind = read(1)[0]
                if kind == 0:
                    pf = read(19)[3:]
                    if pf[0] != 32 or pf[2]:
                        raise ConnectionError('only 32-bit little-endian pixels')
                    order = (pf[10] // 8, pf[11] // 8, pf[12] // 8)
                    full = True
                elif kind == 2:
                    (n,) = struct.unpack('!xH', read(3))
                    read(4 * n)
                elif kind == 3:
                    inc = read(9)[0]
                    want, full = True, full or not inc
                elif kind == 4:
                    down, sym = struct.unpack('!BxxI', read(7))
                    x.key(sym, bool(down))
                elif kind == 5:
                    mask, px, py = struct.unpack('!BHH', read(5))
                    x.move(px, py)
                    for bit in range(8):
                        if (mask ^ buttons) & (1 << bit):
                            x.button(bit + 1, bool(mask & (1 << bit)))
                    buttons = mask
                elif kind == 6:
                    (n,) = struct.unpack('!xxxI', read(7))
                    read(n)
                else:
                    raise ConnectionError('unknown message')
                continue
            if not want:
                continue
            now = screen.grab()
            row = w * 4
            rects = []
            if full or last is None or len(last) != len(now):
                rects = [(0, h)]
            elif now != last:
                y = 0
                while y < h:
                    y2 = min(h, y + BAND)
                    if now[y * row:y2 * row] != last[y * row:y2 * row]:
                        if rects and rects[-1][0] + rects[-1][1] == y:
                            rects[-1] = (rects[-1][0], rects[-1][1] + y2 - y)
                        else:
                            rects.append((y, y2 - y))
                    y = y2
            if not rects:
                continue
            out = [struct.pack('!BxH', 0, len(rects))]
            for y, n in rects:
                out.append(struct.pack('!HHHHi', 0, y, w, n, 0))
                out.append(_ordered(now[y * row:(y + n) * row], *order))
            conn.sendall(b''.join(out))
            last, want, full = now, False, False
    except (OSError, ConnectionError, struct.error, IndexError):
        pass
    finally:
        try:
            conn.close()
        except OSError:
            pass


def serve(display, fbdir, port, bind='127.0.0.1', stop=None, ready=None):
    """Serve until `stop` is set. Every viewer shares the one desktop."""
    stop = stop or threading.Event()
    deadline = time.time() + 10
    while True:
        try:
            screen, x = Screen(fbdir), X(display)
            break
        except OSError:
            if time.time() > deadline:
                raise
            time.sleep(0.1)
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((bind, int(port)))
    srv.listen(8)
    srv.settimeout(0.3)
    if ready:
        ready.set()
    try:
        while not stop.is_set():
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            threading.Thread(target=_serve_one, args=(conn, screen, x, stop), name='watch-xvfb', daemon=True).start()
    finally:
        srv.close()
        x.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description='Serve an Xvfb desktop over VNC, for the office to watch.')
    ap.add_argument('--display', default=os.environ.get('DISPLAY', ':99'))
    ap.add_argument('--fbdir', required=True, help='the folder Xvfb was started with (-fbdir)')
    ap.add_argument('--port', type=int, default=5900)
    ap.add_argument('--bind', default='127.0.0.1')
    a = ap.parse_args(argv)
    try:
        serve(a.display, a.fbdir, a.port, a.bind)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == '__main__':
    sys.exit(main())
