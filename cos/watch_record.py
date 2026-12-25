"""Watch: short recordings of a room's screen, small enough to open on a phone.

The pictures come from the room's screen the same way the live view gets
them (cos/watch_screen.py); ffmpeg turns them into one file. Two uses:

    a clip      the next few seconds, as they happen
    a job film  one picture a second for as long as a job runs, played back
                fast and squeezed to half a minute, so a twenty minute job
                is something you can watch while the kettle boils

Nothing here types into a room: a recorder only ever asks for pictures.

Standard library only; ffmpeg is used when the computer has it.
"""
import http.client
import os
import shutil
import subprocess
import threading
import time

from . import watch_screen as _screen

WIDTH = 960                 # wide enough to read, small enough for a phone
_found = {}


def encoder():
    """('mp4' | 'webm', ffmpeg arguments) for this computer, or None."""
    if 'enc' in _found:
        return _found['enc']
    out, exe = None, shutil.which('ffmpeg')
    if exe:
        try:
            have = subprocess.run([exe, '-hide_banner', '-encoders'], capture_output=True, text=True, timeout=20).stdout
        except (OSError, subprocess.SubprocessError):
            have = ''
        want = os.environ.get('CAFRESOHQ_WATCH_FILM_FORMAT', '')      # 'webm' for browsers that cannot play mp4
        if 'libx264' in have and want != 'webm':
            out = ('mp4', ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '30', '-pix_fmt', 'yuv420p',
                           '-movflags', '+faststart'])
        elif 'libvpx' in have:
            out = ('webm', ['-c:v', 'libvpx', '-deadline', 'realtime', '-cpu-used', '8', '-crf', '32', '-b:v', '700k'])
    _found['enc'] = out
    return out


def mime(path):
    return 'video/webm' if str(path).endswith('.webm') else 'video/mp4'


_SCALE = "scale='trunc(min(%d,iw)/2)*2':-2" % WIDTH


class Film(object):
    """Pictures of one room's screen going into one file."""

    def __init__(self, screen, path_without_ending, every=0.2, fps=5):
        enc = encoder()
        if not enc:
            raise _screen.ScreenError('This computer has no ffmpeg, so it cannot record.')
        self.ending, self.args = enc
        self.screen = dict(screen)
        self.path = '%s.%s' % (path_without_ending, self.ending)
        self.every, self.fps = every, fps
        self.frames = 0
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.proc = self.thread = self.rfb = None
        self.fb = None

    # -- where pictures come from ---------------------------------------------
    def _open(self):
        exe = shutil.which('ffmpeg')
        if self.screen.get('kind') == 'vnc':
            self.rfb = _screen.Rfb(self.screen.get('host') or '127.0.0.1', self.screen.get('port') or 5900).connect()
            self.size = (self.rfb.w, self.rfb.h)
            self.fb = bytearray(self.rfb.w * self.rfb.h * 4)
            self.rfb.request(False)
            self._apply(*self.rfb.read_update())
            threading.Thread(target=self._follow, name='watch-film-read', daemon=True).start()
            src = ['-f', 'rawvideo', '-pix_fmt', 'rgb0', '-s', '%dx%d' % self.size, '-framerate', str(self.fps), '-i', '-']
        else:
            if not self._shot():
                raise _screen.ScreenError('The room\'s screen cannot give pictures for a recording.')
            src = ['-f', 'image2pipe', '-c:v', 'mjpeg', '-framerate', str(self.fps), '-i', '-']
        self.proc = subprocess.Popen([exe, '-hide_banner', '-loglevel', 'error', '-y'] + src + ['-an', '-vf', _SCALE]
                                     + self.args + [self.path], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)

    def _apply(self, rects, resized):
        if resized:
            self.stop.set()                     # a film has one size; end it here
            return
        w, h = self.size
        with self.lock:
            for x, y, rw, rh, px in rects:
                if x == 0 and rw == w:
                    self.fb[y * w * 4:(y + rh) * w * 4] = px
                else:
                    for r in range(rh):
                        at = ((y + r) * w + x) * 4
                        self.fb[at:at + rw * 4] = px[r * rw * 4:(r + 1) * rw * 4]

    def _follow(self):
        try:
            while not self.stop.is_set():
                self.rfb.request(True)
                self._apply(*self.rfb.read_update())
                time.sleep(min(self.every, 0.2))
        except (OSError, ConnectionError, AttributeError, ValueError):
            pass

    def _shot(self):
        s = self.screen
        try:
            c = http.client.HTTPConnection(s.get('host') or '127.0.0.1', int(s.get('port') or 5900), timeout=5)
            c.request('GET', '/shot.jpg', headers=_screen.ObsidianSource.auth(s, driving=False))
            r = c.getresponse()
            data = r.read()
            c.close()
            return data if r.status == 200 and data[:2] == b'\xff\xd8' else None
        except (OSError, http.client.HTTPException, ValueError):
            return None

    def _picture(self):
        if self.rfb:
            with self.lock:
                return bytes(self.fb)
        return self._shot()

    # -- running -------------------------------------------------------------------
    def start(self):
        self._open()
        self.thread = threading.Thread(target=self._run, name='watch-film', daemon=True)
        self.thread.start()
        return self

    def _run(self):
        nxt = time.time()
        try:
            while not self.stop.is_set():
                pic = self._picture()
                if pic:
                    self.proc.stdin.write(pic)
                    self.frames += 1
                nxt += self.every
                self.stop.wait(max(0.0, nxt - time.time()))
        except (OSError, ValueError):
            pass

    def finish(self, fit=0):
        """Stop and close the file. With `fit`, a longer film is sped up to
        that many seconds. Returns how long it plays, or 0 when nothing was kept."""
        self.stop.set()
        if self.thread:
            self.thread.join(10)
        if self.rfb:
            self.rfb.close()
        ok = False
        if self.proc:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            try:
                ok = self.proc.wait(120) == 0
            except subprocess.TimeoutExpired:
                self.proc.kill()
        seconds = self.frames / float(self.fps)
        if not ok or self.frames < 2 or not os.path.isfile(self.path) or os.path.getsize(self.path) < 200:
            self.discard()
            return 0
        if fit and seconds > fit:
            quick = self.path + '.fit.' + self.ending
            try:
                done = subprocess.run([shutil.which('ffmpeg'), '-hide_banner', '-loglevel', 'error', '-y', '-i', self.path,
                                       '-an', '-vf', 'setpts=%.6f*PTS' % (fit / seconds), '-r', '12'] + self.args + [quick],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300).returncode == 0
            except (OSError, subprocess.SubprocessError):
                done = False
            if done and os.path.getsize(quick) > 200:
                os.replace(quick, self.path)
                seconds = float(fit)
            else:
                try:
                    os.unlink(quick)
                except OSError:
                    pass
        return round(seconds, 1)

    def discard(self):
        self.stop.set()
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
        if self.rfb:
            self.rfb.close()
        try:
            os.unlink(self.path)
        except OSError:
            pass
