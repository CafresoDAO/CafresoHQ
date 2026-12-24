"""Limits and the ledger: what coworkers may cost, and what they did cost.

Limits are in dollars: one for the whole office per day, one per job, and
either can be set tighter for one coworker. A charge in another currency
counts only when the caller says what one unit is worth in dollars; without a
rate it is refused, never guessed.

The day is the person's day, not the computer's. A hosted office runs on UTC,
and "today's limit" that resets at seven in the evening is a limit nobody
understands, so the day is cut at midnight in the time zone the person chose.

Every charge, passed or refused, is one line in <state>/cos/trust/ledger/
<day>.jsonl. The check and the write happen under one lock (and a lock on the
file for a second office on the same folder), so two charges at the same
instant cannot both squeeze under a limit.
"""
import datetime
import json
import math
import os
import re
import threading
import time

try:
    import zoneinfo
except ImportError:                         # Python 3.8
    zoneinfo = None

MICRO = 1000000
DEFAULTS = {'day': 25.0, 'job': 5.0}        # dollars; None is "no limit"
LIMIT_MAX = 1000000.0
KEEP_DAYS_IN_MEMORY = 8


# ── The person's day ────────────────────────────────────────────────────────
def zone_of(name):
    """A tzinfo for a zone the person named, or None for the computer's own.
    Accepts "Europe/Rome" and "UTC+05:30". Raises ValueError for anything else."""
    name = str(name or '').strip()
    if not name:
        return None
    m = re.match(r'^(?:UTC|GMT)\s*([+-])(\d{1,2})(?::?(\d{2}))?$', name, re.I)
    if m:
        mins = int(m.group(2)) * 60 + int(m.group(3) or 0)
        if mins > 14 * 60:
            raise ValueError(name)
        return datetime.timezone(datetime.timedelta(minutes=mins if m.group(1) == '+' else -mins), name)
    if name.upper() in ('UTC', 'GMT', 'Z'):
        return datetime.timezone.utc
    if zoneinfo is None or not re.match(r'^[A-Za-z0-9_+\-]+(/[A-Za-z0-9_+\-]+){0,2}$', name):
        raise ValueError(name)
    try:
        return zoneinfo.ZoneInfo(name)
    except Exception:
        raise ValueError(name)


def local(ts, zone=''):
    """The moment `ts` (seconds) on the person's clock."""
    try:
        tz = zone_of(zone)
    except ValueError:
        tz = None
    if tz is None:
        return datetime.datetime.fromtimestamp(ts).astimezone()
    return datetime.datetime.fromtimestamp(ts, tz)


def day_of(ts, zone=''):
    return local(ts, zone).strftime('%Y-%m-%d')


def day_ends(ts, zone=''):
    """Seconds since 1970 of the next midnight on the person's clock."""
    now = local(ts, zone)
    nxt = (now + datetime.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    # Across a clock change the wall-clock sum above is still the right midnight.
    return nxt.timestamp()


def zone_label(zone=''):
    """How to say which clock the day follows."""
    if zone:
        return zone.replace('_', ' ')
    name = time.tzname[0] if time.tzname else ''
    return 'this computer\'s clock' + (' (%s)' % name if name else '')


def computer_is_utc():
    return time.timezone == 0 and not time.daylight


def money(amount, currency='USD'):
    return {'amount': amount, 'currency': currency}


def _micro(usd):
    return int(round(float(usd) * MICRO))


def _limit(value):
    """A limit as the settings keep it: dollars, or None for no limit."""
    if value is None or value == '' or value is False:
        return None
    v = float(value)
    if not math.isfinite(v) or v < 0 or v > LIMIT_MAX:
        raise ValueError('limit')
    return round(v, 2)


class _FileLock(object):
    """One office at a time in the ledger, across processes, where the system can."""

    def __init__(self, path):
        self.path, self.f = path, None

    def __enter__(self):
        try:
            self.f = open(self.path, 'a+')
            try:
                import fcntl
                fcntl.flock(self.f.fileno(), fcntl.LOCK_EX)
            except ImportError:
                import msvcrt
                self.f.seek(0)
                for _ in range(200):
                    try:
                        msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        time.sleep(0.01)
        except OSError:
            pass
        return self

    def __exit__(self, *_):
        if self.f is None:
            return
        try:
            try:
                import fcntl
                fcntl.flock(self.f.fileno(), fcntl.LOCK_UN)
            except ImportError:
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        finally:
            self.f.close()


class Ledger(object):
    def __init__(self, folder, settings):
        """`settings()` -> the trust settings dict (zone, day, job, coworkers)."""
        self.dir = os.path.join(str(folder), 'ledger')
        os.makedirs(self.dir, exist_ok=True)
        self.settings = settings
        self.lock = threading.Lock()
        self._days = {}         # day -> {'size', 'rows', 'total', 'by': {coworker: micro}}
        self._jobs = None       # job -> micro, over the days kept in memory

    # -- reading ---------------------------------------------------------------
    def _path(self, day):
        return os.path.join(self.dir, os.path.basename(day) + '.jsonl')

    def _load(self, day):
        """Call with the lock held. The day as it is on disk now."""
        path = self._path(day)
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        have = self._days.get(day)
        if have and have['size'] == size:
            return have
        rows, total, by = [], 0, {}
        try:
            with open(path, encoding='utf-8') as f:
                for line in f:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    rows.append(r)
                    if r.get('ok'):
                        m = int(r.get('micro') or 0)
                        total += m
                        who = str(r.get('coworker') or '').casefold()
                        by[who] = by.get(who, 0) + m
        except OSError:
            pass
        have = {'size': size, 'rows': rows, 'total': total, 'by': by}
        self._days[day] = have
        self._jobs = None
        for old in sorted(self._days)[:-KEEP_DAYS_IN_MEMORY]:
            del self._days[old]
        return have

    def _job_spent(self, job, today):
        """Call with the lock held. What a job has cost, over the last week."""
        if self._jobs is None:
            jobs = {}
            names = sorted(n[:-6] for n in os.listdir(self.dir) if n.endswith('.jsonl'))[-KEEP_DAYS_IN_MEMORY:]
            for day in set(names) | {today}:
                for r in self._load(day)['rows']:
                    if r.get('ok') and r.get('job'):
                        jobs[r['job']] = jobs.get(r['job'], 0) + int(r.get('micro') or 0)
            self._jobs = jobs
        return self._jobs.get(job, 0)

    def _limits_for(self, coworker):
        s = self.settings()
        own = (s.get('coworkers') or {}).get(str(coworker or '').casefold()) or {}
        return {'day': s.get('day'), 'job': own['job'] if own.get('job') is not None else s.get('job'),
                'own_day': own.get('day')}

    # -- the contract ------------------------------------------------------------
    def limits(self, coworker=''):
        s = self.settings()
        zone, now = s.get('zone') or '', time.time()
        today = day_of(now, zone)
        lim = self._limits_for(coworker)
        with self.lock:
            d = self._load(today)
            spent_all = d['total']
            spent_own = d['by'].get(str(coworker or '').casefold(), 0)
        day = lim['own_day'] if coworker and lim['own_day'] is not None else lim['day']
        spent = spent_own if coworker else spent_all
        out = {'day': money(day or 0), 'job': money(lim['job'] or 0), 'spent_today': money(spent / MICRO),
               'day_unlimited': day is None, 'job_unlimited': lim['job'] is None,
               'office_day': money(lim['day'] or 0), 'office_day_unlimited': lim['day'] is None,
               'office_spent_today': money(spent_all / MICRO),
               'zone': zone, 'zone_label': zone_label(zone), 'today': today, 'day_ends': day_ends(now, zone)}
        left = [(v * MICRO - spent_all) for v in [lim['day']] if v is not None]
        if coworker and lim['own_day'] is not None:
            left.append(lim['own_day'] * MICRO - spent_own)
        out['left_today'] = money(max(0, min(left)) / MICRO) if left else None
        return out

    def _room_for(self, coworker, job, micro, today):
        """Call with the lock held. → (scope, limit in dollars) of the limit this
        charge would pass, or ('', 0)."""
        lim = self._limits_for(coworker)
        d = self._load(today)
        if lim['day'] is not None and d['total'] + micro > _micro(lim['day']):
            return 'day', lim['day']
        if coworker and lim['own_day'] is not None \
                and d['by'].get(str(coworker).casefold(), 0) + micro > _micro(lim['own_day']):
            return 'coworker', lim['own_day']
        if job and lim['job'] is not None and self._job_spent(job, today) + micro > _micro(lim['job']):
            return 'job', lim['job']
        return '', 0

    def dollars(self, amount, currency, rate=None):
        """→ (dollars, '') or (None, why it cannot be counted)."""
        if isinstance(amount, bool):
            return None, 'amount'
        try:
            a = float(amount)
        except (TypeError, ValueError):
            return None, 'amount'
        if not math.isfinite(a) or a < 0:
            return None, 'amount'
        cur = str(currency or '').strip().upper()
        if cur in ('USD', '$', 'US$'):
            return a, ''
        if isinstance(rate, bool) or rate is None:
            return None, 'rate'
        try:
            r = float(rate)
        except (TypeError, ValueError):
            return None, 'rate'
        if not math.isfinite(r) or r <= 0:
            return None, 'rate'
        return a * r, ''

    def would_pass(self, coworker, job, amount, currency, rate=None):
        """→ (True, '', 0) or (False, scope, limit). Scope is 'day', 'coworker',
        'job', 'rate' or 'amount'. Nothing is written."""
        usd, why = self.dollars(amount, currency, rate)
        if usd is None:
            return False, why, 0
        s = self.settings()
        today = day_of(time.time(), s.get('zone') or '')
        with self.lock:
            scope, limit = self._room_for(coworker, job, _micro(usd), today)
        return (not scope), scope, limit

    def charge(self, coworker, job, amount, currency, what, rate=None, frozen=False):
        """Count a cost. → (passed, row). The row says why when it did not."""
        usd, why = self.dollars(amount, currency, rate)
        s = self.settings()
        zone, now = s.get('zone') or '', time.time()
        today = day_of(now, zone)
        row = {'at': int(now * 1000), 'day': today, 'coworker': str(coworker or '')[:60], 'job': str(job or '')[:80],
               'amount': amount if isinstance(amount, (int, float)) and not isinstance(amount, bool) else None,
               'currency': str(currency or '')[:12], 'what': str(what or '')[:200], 'ok': False}
        with self.lock, _FileLock(os.path.join(self.dir, '.lock')):
            d = self._load(today)                   # as it is on disk now, whoever wrote it
            if usd is None:
                row['why'] = why
            elif frozen:
                row.update(usd=round(usd, 6), micro=_micro(usd), why='stopped')
            else:
                micro = _micro(usd)
                scope, limit = self._room_for(coworker, job, micro, today)
                row.update(usd=round(usd, 6), micro=micro)
                if scope:
                    row.update(why=scope, limit=limit)
                else:
                    row['ok'] = True
            if usd == 0 and row['ok']:
                return True, row                    # nothing to count, nothing to write
            line = json.dumps(row) + '\n'
            try:
                with open(self._path(today), 'a', encoding='utf-8') as f:
                    f.write(line)
                    f.flush()
                    os.fsync(f.fileno())
            except OSError:
                # A cost that cannot be written down is a cost that cannot be allowed.
                row.update(ok=False, why='disk')
                return False, row
            d['size'] += len(line.encode('utf-8'))
            d['rows'].append(dict(row))
            if row['ok']:
                who = row['coworker'].casefold()
                d['total'] += row['micro']
                d['by'][who] = d['by'].get(who, 0) + row['micro']
                if row['job'] and self._jobs is not None:
                    self._jobs[row['job']] = self._jobs.get(row['job'], 0) + row['micro']
            row['spent_today'] = d['total'] / MICRO
            row['spent_own'] = d['by'].get(row['coworker'].casefold(), 0) / MICRO
        return row['ok'], row

    def spending(self, day=''):
        """A day's lines, newest first, and who spent what."""
        s = self.settings()
        day = day or day_of(time.time(), s.get('zone') or '')
        if not re.match(r'^\d{4}-\d{2}-\d{2}$', day):
            return {'day': '', 'rows': [], 'by': []}
        with self.lock:
            d = self._load(day)
            rows = [dict(r) for r in d['rows']][::-1][:500]
        names = {}
        for r in rows:
            if r.get('ok'):
                names.setdefault(r['coworker'].casefold(), r['coworker'])
        by = [{'coworker': names.get(k, k), 'spent': money(v / MICRO)} for k, v in sorted(d['by'].items(), key=lambda kv: -kv[1])]
        for r in rows:
            r.pop('micro', None)
        return {'day': day, 'rows': rows, 'by': by, 'total': money(d['total'] / MICRO)}

    def spent_by_job(self, job):
        s = self.settings()
        with self.lock:
            return self._job_spent(job, day_of(time.time(), s.get('zone') or '')) / MICRO
