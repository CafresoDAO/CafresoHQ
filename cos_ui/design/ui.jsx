/* The building blocks every app uses (docs/os/DESIGN.md). Names and props are
   a contract: change how they look freely, never what they are called.
   Every block is shown, in every state, in the hidden gallery app (#gallery). */
import { Children, cloneElement, createContext, isValidElement, useCallback, useContext, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Cross, More, Check, Copy as CopyIcon, Info, Warn, Good, Bad, Up, Down } from './icons.jsx';

const cx = (...a) => a.filter(Boolean).join(' ');
const NARROW = '(max-width: 720px)';
const isNarrow = () => typeof window !== 'undefined' && window.matchMedia(NARROW).matches;

/* ------------------------------------------------------------------ theme */

/* Light or dark for one part of the page, whatever the rest is doing:
   <Theme mode="dark">…</Theme>. Sheets and menus opened inside follow it. */
const ThemeContext = createContext('');
export const Theme = ({ mode, className, children, ...rest }) => (
  <ThemeContext.Provider value={mode || ''}>
    <div data-theme={mode || undefined} className={cx('c-theme', className)} {...rest}>{children}</div>
  </ThemeContext.Provider>
);
/* Draws its children at the top of the page, so nothing can clip them. */
const Portal = ({ children }) => {
  const mode = useContext(ThemeContext);
  return createPortal(<div className="c-portal" data-theme={mode || undefined}>{children}</div>, document.body);
};

/* Keeps the keyboard inside a sheet while it is open, closes it on Escape,
   and puts the keyboard back where it was afterwards. */
const CAN_FOCUS = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
function useDialog(onClose) {
  const box = useRef(null);
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const before = document.activeElement;
    const el = box.current;
    if (el && !el.contains(document.activeElement)) {
      const body = el.querySelector('.c-dialog-body');
      ((body && body.querySelector(CAN_FOCUS)) || el).focus({ preventScroll: true });
    }
    const fn = (e) => {
      if (!box.current) return;
      if (e.key === 'Escape' && !e.defaultPrevented) { e.preventDefault(); e.stopPropagation(); close.current && close.current(); return; }
      if (e.key !== 'Tab') return;
      const all = [...box.current.querySelectorAll(CAN_FOCUS)].filter(n => n.offsetParent !== null);
      if (!all.length) { e.preventDefault(); return; }
      const first = all[0], last = all[all.length - 1];
      if (e.shiftKey && (document.activeElement === first || !box.current.contains(document.activeElement))) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    };
    document.addEventListener('keydown', fn, true);
    return () => {
      document.removeEventListener('keydown', fn, true);
      if (before && before.focus && document.contains(before)) before.focus({ preventScroll: true });
    };
  }, []);
  return box;
}

/* Where to put a floating thing next to what opened it, kept on screen. */
function placeBeside(anchor, pop, side = 'bottom', align = 'start', gap = 6) {
  const a = anchor.getBoundingClientRect();
  const w = pop.offsetWidth, h = pop.offsetHeight, vw = window.innerWidth, vh = window.innerHeight;
  let top = side === 'top' ? a.top - h - gap : a.bottom + gap;
  let flipped = false;
  if (side !== 'top' && top + h > vh - 8 && a.top - h - gap >= 8) { top = a.top - h - gap; flipped = true; }
  if (side === 'top' && top < 8) { top = a.bottom + gap; flipped = true; }
  let left = align === 'end' ? a.right - w : align === 'center' ? a.left + a.width / 2 - w / 2 : a.left;
  left = Math.max(8, Math.min(left, vw - w - 8));
  top = Math.max(8, Math.min(top, vh - h - 8));
  return { top: Math.round(top), left: Math.round(left), up: (side === 'top') !== flipped };
}

/* ---------------------------------------------------------------- buttons */

/* kind: '' | primary | danger | ghost.  busy shows it is working and stops a second press. */
export const Button = ({ kind = '', small, icon, busy, block, children, className, disabled, ...rest }) => (
  <button type="button" className={cx('c-btn', kind, small && 'small', block && 'block', busy && 'busy', !children && 'only-icon', className)}
          disabled={disabled || busy} aria-busy={busy || undefined} {...rest}>
    {busy ? <span className="c-spin" aria-hidden="true" /> : icon}{children}
  </button>
);
/* A button that is only an icon. `label` says what it does: read aloud, and shown when pointed at. */
export const IconButton = ({ label, icon, kind = 'ghost', small, tip = true, className, ...rest }) => {
  const b = <Button kind={kind} small={small} icon={icon} aria-label={label} className={cx('c-iconbtn', className)} {...rest} />;
  return tip ? <Tooltip text={label}>{b}</Tooltip> : b;
};
/* For something that cannot be undone. Two ways, one block:
     <ConfirmButton onConfirm={throwAway}>Throw this room away</ConfirmButton>         press, then press again
     <ConfirmButton hold onConfirm={stopAll}>Stop everything</ConfirmButton>           press and hold
   With hold, a keyboard or a screen reader gets the two-step way, so nobody is locked out. */
export const ConfirmButton = ({ onConfirm, children, confirm, hold, holdMs = 900, kind = 'danger', small, icon, disabled, busy, className, ...rest }) => {
  const [armed, setArmed] = useState(false);
  const [holding, setHolding] = useState(false);
  const timer = useRef(0);
  const held = useRef(false);
  useEffect(() => () => clearTimeout(timer.current), []);
  const reset = () => { clearTimeout(timer.current); setArmed(false); setHolding(false); };
  const fire = () => { reset(); if (onConfirm) onConfirm(); };
  const click = (e) => {
    if (hold && e.detail !== 0) { held.current = false; return; }     /* a pointer press is handled by holding */
    if (armed) { fire(); return; }
    setArmed(true);
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setArmed(false), 4000);
  };
  const down = (e) => {
    if (!hold || e.button || disabled || busy) return;
    setHolding(true);
    clearTimeout(timer.current);
    timer.current = setTimeout(() => { held.current = true; fire(); }, holdMs);
  };
  const up = () => { if (holding) { clearTimeout(timer.current); setHolding(false); } };
  const words = holding ? (confirm || 'Keep holding') : armed ? (confirm || 'Press again to confirm') : children;
  return (
    <button type="button" className={cx('c-btn c-confirm', kind, small && 'small', (armed || holding) && 'armed', holding && 'holding', busy && 'busy', className)}
            disabled={disabled || busy} aria-busy={busy || undefined}
            style={hold ? { '--hold': holdMs + 'ms' } : undefined} title={hold ? 'Press and hold' : undefined}
            onClick={click} onPointerDown={down} onPointerUp={up} onPointerLeave={up} onPointerCancel={up}
            onBlur={reset} onContextMenu={hold ? (e => e.preventDefault()) : undefined} {...rest}>
      {hold ? <i className="c-confirm-fill" aria-hidden="true" /> : null}
      {busy ? <span className="c-spin" aria-hidden="true" /> : icon}
      <span aria-live="polite">{words}</span>
    </button>
  );
};

/* ---------------------------------------------------------- cards, state */

export const Card = ({ flat, onPress, className, children, ...rest }) => (
  onPress
    ? <div role="button" tabIndex={0} className={cx('c-card press', flat && 'flat', className)} onClick={onPress}
           onKeyDown={e => { if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); onPress(e); } }} {...rest}>{children}</div>
    : <div className={cx('c-card', flat && 'flat', className)} {...rest}>{children}</div>
);
/* tone: working | asks | stopped | chain | accent | ''.  live makes the dot breathe: only for something alive. */
export const Pill = ({ tone = '', live, dot, icon, children }) => (
  <span className={cx('c-pill', tone)}>{live || dot ? <i className={cx('c-dot', live && 'live')} /> : icon}{children}</span>
);
/* The words for a job's or a room's state, the same everywhere. */
export const STATE_WORDS = {
  working: ['working', 'Working'], waiting: ['', 'Waiting its turn'], asks: ['asks', 'Needs your yes'],
  done: ['', 'Done'], failed: ['stopped', 'Did not work'], stopped: ['stopped', 'Stopped'],
  interrupted: ['stopped', 'Interrupted'], paused: ['', 'Paused'], asleep: ['', 'Asleep'], ready: ['working', 'Ready'], kept: ['', 'Kept'], thrown_away: ['', 'Thrown away'],
};
export const StatePill = ({ state }) => {
  const [tone, word] = STATE_WORDS[state] || ['', state];
  return <Pill tone={tone} live={state === 'working'} dot={!!tone}>{word}</Pill>;
};
/* A small label for a kind of thing (a project, a skill, a file type). Not a state: use Pill for that. */
export const Tag = ({ tone = '', icon, onRemove, children }) => (
  <span className={cx('c-tag', tone)}>
    {icon}{children}
    {onRemove ? <button type="button" className="c-tag-x" aria-label={'Remove ' + (typeof children === 'string' ? children : '')} onClick={onRemove}><Cross size={12} /></button> : null}
  </span>
);

/* ---------------------------------------------------------------- avatars */

const HUES = [24, 50, 84, 128, 172, 192, 212, 232, 262, 288, 318, 342];
const seedOf = (name) => {
  let h = 2166136261;
  for (const c of String(name || '?').trim().toLowerCase()) { h ^= c.codePointAt(0); h = Math.imul(h, 16777619); }
  h ^= h >>> 15; h = Math.imul(h, 2246822519); h ^= h >>> 13; h = Math.imul(h, 3266489917); h ^= h >>> 16;
  return h >>> 0;
};
/* The colour that belongs to a name: the same on every machine, and the same wherever the name appears. */
export const hueOf = (name) => HUES[(seedOf(name) >>> 13) % HUES.length];
/* A coworker's face: a small pixel character grown from the name, a nod to
   the pixel office. Same name, same face, everywhere. Six squares wide and
   mirrored, on a grid of eight, so it is pixel-sharp at 24, 32, 40, 48 and 64. */
export function faceOf(name) {
  const s = seedOf(name);
  const bit = (i) => (s >>> i) & 1;
  const high = bit(0);                                   /* eyes high in the head, or lower */
  const half = [
    bit(1) ? [bit(2), 0, bit(3) ^ 1] : [0, bit(2), bit(3)],     /* ears, horns or an antenna */
    [bit(4), 1, 1],
    [1, 1, 1],                                           /* the eyes sit in this row or the next */
    [1, 1, 1],
    [bit(6) | bit(5), 1, 1],
    bit(7) ? [bit(8), bit(8) ^ 1, bit(9)] : [bit(8) ^ 1, bit(9), bit(9) ^ 1],   /* feet */
  ];
  const cells = [];
  half.forEach((row, y) => [0, 1, 2, 3, 4, 5].forEach(x => { if (row[x < 3 ? x : 5 - x]) cells.push([x, y]); }));
  return { cells, eyeY: high ? 3 : 4, mouth: high && bit(10), deep: bit(11) };
}
/* state: working | asks | stopped (or any job state from STATE_WORDS) puts a ring round it. */
export const Avatar = ({ name, size = 32, state }) => {
  const face = useMemo(() => faceOf(name), [name]);
  const hue = hueOf(name);
  const tone = state ? ((STATE_WORDS[state] || [state])[0] || '') : '';
  return (
    <span className={cx('c-avatar', tone && 'ring ' + tone, state === 'working' && 'live')} aria-hidden="true" style={{ width: size, height: size }}>
      <svg viewBox="0 0 8 8" width={size} height={size} shapeRendering="crispEdges">
        <rect width="8" height="8" fill={`hsl(${hue} ${face.deep ? 46 : 52}% ${face.deep ? 38 : 45}%)`} />
        <g fill={`hsl(${hue} 90% 95%)`}>
          {face.cells.map(([x, y]) => <rect key={x + '.' + y} x={1 + x} y={1 + y} width="1" height="1" />)}
        </g>
        <g fill={`hsl(${hue} 55% 20%)`}>
          <rect x="2" y={face.eyeY} width="1" height="1" />
          <rect x="5" y={face.eyeY} width="1" height="1" />
          {face.mouth ? <rect x="3" y="5" width="2" height=".5" /> : null}
        </g>
      </svg>
      {tone === 'asks' ? <i className="c-avatar-flag" /> : null}
    </span>
  );
};

/* ----------------------------------------------------------------- layout */

export const Stack = ({ gap = 3, className, style, children, ...rest }) => (
  <div className={cx('c-stack', className)} style={{ gap: `var(--s-${gap})`, ...style }} {...rest}>{children}</div>
);
export const Row = ({ gap = 3, wrap, className, style, children, ...rest }) => (
  <div className={cx('c-row', className)} style={{ gap: `var(--s-${gap})`, flexWrap: wrap ? 'wrap' : undefined, ...style }} {...rest}>{children}</div>
);
export const Grow = ({ children, ...rest }) => <div className="c-grow" {...rest}>{children}</div>;
/* Cards side by side that fold to one column when there is no room. min is the narrowest a card may be. */
export const Grid = ({ min = 260, gap = 3, className, style, children, ...rest }) => (
  <div className={cx('c-grid', className)} style={{ gap: `var(--s-${gap})`, gridTemplateColumns: `repeat(auto-fill, minmax(min(${min}px, 100%), 1fr))`, ...style }} {...rest}>{children}</div>
);
export const Divider = () => <hr className="c-divider" />;
export const Title = ({ children }) => <h2 className="c-title">{children}</h2>;
export const Sub = ({ children }) => <p className="c-sub">{children}</p>;
export const Hint = ({ children }) => <p className="c-hint">{children}</p>;
export const Label = ({ children }) => <div className="c-label">{children}</div>;
/* A whole app screen: title, one line of what it is for, buttons on the right. */
export const Page = ({ title, sub, actions, children }) => (
  <div className="c-page">
    <div className="c-page-head">
      <Grow><Title>{title}</Title>{sub ? <Sub>{sub}</Sub> : null}</Grow>
      {actions ? <Row gap={2} wrap>{actions}</Row> : null}
    </div>
    {children}
  </div>
);

/* ------------------------------------------------------------------ forms */

/* error is a sentence shown under the control, in place of the hint. */
export const Field = ({ label, hint, error, children }) => (
  <label className={cx('c-field', error && 'bad')}>
    <span className="c-label">{label}</span>{children}
    {error ? <span className="c-field-error" role="alert">{error}</span> : hint ? <span className="c-hint">{hint}</span> : null}
  </label>
);
export const Input = ({ className, ...rest }) => <input className={cx('c-input', className)} {...rest} />;
export const TextArea = ({ className, ...rest }) => <textarea className={cx('c-input', className)} {...rest} />;
export const Select = ({ className, children, ...rest }) => <select className={cx('c-input c-select', className)} {...rest}>{children}</select>;
export const Toggle = ({ label, ...rest }) => <input type="checkbox" role="switch" aria-label={label} className="c-toggle" {...rest} />;
/* Pick one of a few: options are [id, label] or [id, label, icon]. Use Tabs to change what is shown, this to choose a setting. */
export const Segmented = ({ options, value, onChange, label, small }) => {
  const key = (e) => {
    const i = options.findIndex(o => o[0] === value);
    const to = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? i + 1 : e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? i - 1 : e.key === 'Home' ? 0 : e.key === 'End' ? options.length - 1 : -2;
    if (to === -2) return;
    e.preventDefault();
    const next = options[(to + options.length) % options.length];
    onChange(next[0]);
    const btn = e.currentTarget.querySelectorAll('button')[(to + options.length) % options.length];
    if (btn) btn.focus();
  };
  return (
    <div className={cx('c-seg', small && 'small')} role="radiogroup" aria-label={label} onKeyDown={key}>
      {options.map(([id, text, icon]) => (
        <button key={id} type="button" role="radio" aria-checked={value === id} tabIndex={value === id || (value == null && id === options[0][0]) ? 0 : -1}
                onClick={() => onChange(id)}>{icon}{text}</button>
      ))}
    </div>
  );
};

/* ---------------------------------------------------- numbers and progress */

/* value and max are numbers; turns amber at 80% and red when over. */
export const Meter = ({ value = 0, max = 1, label }) => {
  const part = max > 0 ? value / max : 0;
  return (
    <div className={cx('c-meter', part >= 1 ? 'over' : part >= .8 ? 'warn' : '')} role="meter" aria-label={label}
         aria-valuenow={value} aria-valuemin={0} aria-valuemax={max}>
      <i style={{ width: Math.min(100, Math.round(part * 100)) + '%' }} />
    </div>
  );
};
/* A ring that fills. Leave value out and it turns, for when nobody knows how long.
   tone: working (default) | asks | stopped | chain | accent | quiet. Children sit in the middle. */
export const ProgressRing = ({ value, max = 1, size = 44, thick, tone = 'working', label, children }) => {
  const t = thick || Math.max(3, Math.round(size / 11));
  const r = (size - t) / 2, round = 2 * Math.PI * r;
  const unknown = value == null;
  const part = unknown ? .28 : Math.max(0, Math.min(1, max > 0 ? value / max : 0));
  return (
    <span className={cx('c-ring', tone, unknown && 'turning')} style={{ width: size, height: size }} role="progressbar" aria-label={label}
          aria-valuenow={unknown ? undefined : value} aria-valuemin={0} aria-valuemax={max}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`}>
        <circle className="track" cx={size / 2} cy={size / 2} r={r} strokeWidth={t} fill="none" />
        <circle className="fill" cx={size / 2} cy={size / 2} r={r} strokeWidth={t} fill="none" strokeLinecap="round"
                strokeDasharray={round} strokeDashoffset={round * (1 - part)} transform={`rotate(-90 ${size / 2} ${size / 2})`} />
      </svg>
      {children != null ? <span className="c-ring-in" style={{ fontSize: Math.max(10, size * .26) }}>{children}</span> : null}
    </span>
  );
};
/* One big number with its name. trend is a number (a change in percent) or words;
   good says which way is good news: 'up' (default), 'down' (costs), or 'none'. spark is a short run of numbers. */
export const Stat = ({ label, value, unit, trend, trendLabel, good = 'up', spark, tone = '' }) => {
  const way = typeof trend === 'number' ? Math.sign(trend) : typeof trend === 'string' ? (/^[-−]/.test(trend) ? -1 : /^\+/.test(trend) ? 1 : 0) : 0;
  const mood = good === 'none' || way === 0 ? 'flat' : (way > 0) === (good === 'up') ? 'good' : 'bad';
  const words = typeof trend === 'number' ? (trend > 0 ? '+' : trend < 0 ? '−' : '') + Math.abs(trend).toLocaleString(undefined, { maximumFractionDigits: 1 }) + '%' : trend;
  return (
    <div className={cx('c-stat', tone)}>
      <div className="c-label">{label}</div>
      <div className="c-stat-line">
        <span className="c-stat-value">{value}{unit ? <small>{unit}</small> : null}</span>
        {spark && spark.length > 1 ? <Spark values={spark} /> : null}
      </div>
      {trend != null && trend !== '' ? (
        <div className={cx('c-stat-trend', mood)}>
          {way > 0 ? <Up size={14} /> : way < 0 ? <Down size={14} /> : null}
          <b>{words}</b>{trendLabel ? <span>{trendLabel}</span> : null}
        </div>
      ) : trendLabel ? <div className="c-stat-trend flat"><span>{trendLabel}</span></div> : null}
    </div>
  );
};
const Spark = ({ values, w = 72, h = 24 }) => {
  const lo = Math.min(...values), hi = Math.max(...values), span = hi - lo || 1;
  const pts = values.map((v, i) => [2 + i * (w - 4) / (values.length - 1), h - 3 - (v - lo) / span * (h - 6)]);
  const last = pts[pts.length - 1];
  return (
    <svg className="c-spark" width={w} height={h} viewBox={`0 0 ${w} ${h}`} aria-hidden="true">
      <polyline points={pts.map(q => q.map(n => n.toFixed(1)).join(',')).join(' ')} fill="none" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
      <circle cx={last[0]} cy={last[1]} r="2.2" />
    </svg>
  );
};

/* ------------------------------------------------------- lists and tables */

export const Empty = ({ title, children, action, icon }) => (
  <div className="c-empty">{icon ? <span className="c-empty-icon">{icon}</span> : null}<h3>{title}</h3>{children ? <p>{children}</p> : null}{action}</div>
);
/* Changes what is shown below. tabs are [id, label] or [id, label, count]. */
export const Tabs = ({ tabs, value, onChange }) => {
  const key = (e) => {
    const i = tabs.findIndex(t => t[0] === value);
    const to = e.key === 'ArrowRight' ? i + 1 : e.key === 'ArrowLeft' ? i - 1 : e.key === 'Home' ? 0 : e.key === 'End' ? tabs.length - 1 : -2;
    if (to === -2) return;
    e.preventDefault();
    const n = (to + tabs.length) % tabs.length;
    onChange(tabs[n][0]);
    const btn = e.currentTarget.querySelectorAll('[role=tab]')[n];
    if (btn) btn.focus();
  };
  return (
    <div className="c-tabs" role="tablist" onKeyDown={key}>
      {tabs.map(([id, label, count]) => (
        <button key={id} type="button" role="tab" aria-selected={value === id} tabIndex={value === id ? 0 : -1} onClick={() => onChange(id)}>
          {label}{count != null && count !== '' ? <span className="c-tabs-n">{count}</span> : null}
        </button>
      ))}
    </div>
  );
};
export const List = ({ children }) => <div className="c-list">{children}</div>;
export const Item = ({ lead, title, sub, trail, onPress }) => (
  <div className={cx('c-item', onPress && 'press')} role={onPress ? 'button' : undefined} tabIndex={onPress ? 0 : undefined} onClick={onPress}
       onKeyDown={onPress ? (e => { if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); onPress(e); } }) : undefined}>
    {lead}
    <Grow><div className="c-item-title">{title}</div>{sub ? <div className="c-hint">{sub}</div> : null}</Grow>
    {trail}
  </div>
);
/* Rows and columns. On a phone each row folds into a small card, so nothing scrolls sideways.
     columns: [{ id, label, align: 'end', num: true, width, sort: true | (row) => value, render: (row) => … }]
     rows: [{…}]   rowKey: (row) => id   onRow: (row) => …   empty: words for no rows   caption: what the table is */
export const Table = ({ columns, rows, rowKey, onRow, empty = 'Nothing here yet.', caption, dense }) => {
  const [sort, setSort] = useState(null);                 /* [column id, 1 | -1] */
  const shown = useMemo(() => {
    if (!sort) return rows || [];
    const col = columns.find(c => c.id === sort[0]);
    if (!col) return rows || [];
    const get = typeof col.sort === 'function' ? col.sort : (r) => r[col.id];
    return [...(rows || [])].sort((a, b) => {
      const x = get(a), y = get(b);
      return (typeof x === 'number' && typeof y === 'number' ? x - y : String(x ?? '').localeCompare(String(y ?? ''), undefined, { numeric: true })) * sort[1];
    });
  }, [rows, columns, sort]);
  const keyOf = rowKey || ((r, i) => (r && r.id != null ? r.id : i));
  return (
    <div className={cx('c-table-wrap', dense && 'dense')}>
      <table className="c-table">
        {caption ? <caption>{caption}</caption> : null}
        <thead>
          <tr>
            {columns.map(c => {
              const on = sort && sort[0] === c.id;
              return (
                <th key={c.id} scope="col" className={cx((c.align === 'end' || c.num) && 'end')} style={c.width ? { width: c.width } : undefined}
                    aria-sort={c.sort ? (on ? (sort[1] > 0 ? 'ascending' : 'descending') : 'none') : undefined}>
                  {c.sort
                    ? <button type="button" className="c-th-sort" onClick={() => setSort(on ? (sort[1] > 0 ? [c.id, -1] : null) : [c.id, 1])}>
                        {c.label}{on ? (sort[1] > 0 ? <Up size={12} /> : <Down size={12} />) : <i className="c-th-gap" />}
                      </button>
                    : c.label}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {shown.map((row, i) => (
            <tr key={keyOf(row, i)} className={onRow ? 'press' : undefined} tabIndex={onRow ? 0 : undefined}
                onClick={onRow ? () => onRow(row) : undefined}
                onKeyDown={onRow ? (e => { if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); onRow(row); } }) : undefined}>
              {columns.map(c => (
                <td key={c.id} data-label={c.label} className={cx((c.align === 'end' || c.num) && 'end', c.num && 'num')}>
                  {c.render ? c.render(row) : row[c.id]}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {!shown.length ? <div className="c-table-empty">{empty}</div> : null}
    </div>
  );
};
/* What happened, newest wherever you put it. items: [{ id, at (ms), title, text, who, tone, icon, action }]
   tone: working | asks | stopped | chain | accent | ''. */
export const Timeline = ({ items, empty = 'Nothing has happened yet.' }) => (
  items && items.length ? (
    <ol className="c-timeline">
      {items.map((it, i) => (
        <li key={it.id != null ? it.id : i} className={it.tone || ''}>
          <span className="c-timeline-mark" aria-hidden="true">{it.icon || null}</span>
          <div className="c-timeline-body">
            <div className="c-timeline-head">
              <span className="c-timeline-title">{it.who ? <b>{it.who} </b> : null}{it.title}</span>
              {it.at ? <time className="c-hint" dateTime={new Date(it.at).toISOString()}>{clock(it.at)}</time> : null}
            </div>
            {it.text ? <div className="c-sub">{it.text}</div> : null}
            {it.action || null}
          </div>
        </li>
      ))}
    </ol>
  ) : <p className="c-hint">{empty}</p>
);

/* ---------------------------------------------------------- code and diffs */

/* A unified diff (what `git diff` prints) as files → parts → lines. Exported for tests and for counting. */
export function readDiff(text) {
  const files = [];
  let file = null, hunk = null, o = 0, n = 0, oLeft = 0, nLeft = 0;
  const clean = (s) => s.split('\t')[0].trim().replace(/^[ab]\//, '');
  const start = (name) => { file = { name: name || '', note: '', hunks: [], added: 0, removed: 0 }; files.push(file); hunk = null; oLeft = nLeft = 0; };
  for (const raw of String(text || '').replace(/\r\n/g, '\n').split('\n')) {
    /* a line of the text itself always starts with a space, + or −, so these two can only be headings */
    if (raw.startsWith('diff ')) { const m = / b\/(.+)$/.exec(raw); start(m ? m[1] : ''); continue; }
    if (raw.startsWith('@@')) {
      if (!file) start('');
      const m = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@ ?(.*)$/.exec(raw);
      o = m ? +m[1] : 1; n = m ? +m[3] : 1;
      oLeft = m ? (m[2] == null ? 1 : +m[2]) : Infinity; nLeft = m ? (m[4] == null ? 1 : +m[4]) : Infinity;
      hunk = { head: m ? m[5] : '', lines: [] }; file.hunks.push(hunk);
      continue;
    }
    const inside = hunk && (oLeft > 0 || nLeft > 0);
    if (!inside) {
      if (raw.startsWith('--- ')) { if (!file || file.hunks.length) start(''); const q = clean(raw.slice(4)); if (q === '/dev/null') file.note = 'new'; else if (!file.name) file.name = q; continue; }
      if (raw.startsWith('+++ ')) { if (!file) start(''); const q = clean(raw.slice(4)); if (q === '/dev/null') file.note = 'gone'; else file.name = q; continue; }
      if (/^(index |new file|deleted file|similarity |rename |old mode|new mode|Binary |GIT binary)/.test(raw)) {
        if (file) { if (raw.startsWith('new file')) file.note = 'new'; if (raw.startsWith('deleted file')) file.note = 'gone'; if (raw.startsWith('rename to ')) { file.name = raw.slice(10); file.note = 'moved'; } if (/^(Binary |GIT binary)/.test(raw)) file.note = 'picture'; }
        continue;
      }
      if (raw === '') continue;
      if (!/^[+\- ]/.test(raw) && !raw.startsWith('\\')) continue;         /* chatter between files */
      if (!file) start('');
      if (!hunk || !(oLeft === Infinity)) { hunk = { head: '', lines: [] }; file.hunks.push(hunk); o = n = 1; oLeft = nLeft = Infinity; }
    }
    if (raw.startsWith('\\')) continue;                                      /* "\ No newline at end of file" */
    const c = raw[0];
    if (c === '+') { hunk.lines.push({ k: 'add', n: n++, t: raw.slice(1) }); file.added++; nLeft--; }
    else if (c === '-') { hunk.lines.push({ k: 'del', o: o++, t: raw.slice(1) }); file.removed++; oLeft--; }
    else { hunk.lines.push({ k: '', o: o++, n: n++, t: raw.slice(1) }); oLeft--; nLeft--; }
  }
  return files;
}
const DIFF_NOTES = { new: 'New file', gone: 'Removed', moved: 'Moved', picture: 'Not text' };
/* Shows what changed in text: <Diff text={room.changes.diff} />. Added lines are green with a +, removed
   red with a −, so it reads without colour too. max is how many lines of a file show before "Show the rest". */
export const Diff = ({ text, max = 80, wrap, empty = 'Nothing changed.' }) => {
  const files = useMemo(() => readDiff(text), [text]);
  if (!files.length) return <p className="c-hint">{empty}</p>;
  return <div className="c-diff">{files.map((f, i) => <DiffFile key={i + f.name} file={f} max={max} wrap={wrap} />)}</div>;
};
function DiffFile({ file, max, wrap }) {
  const [all, setAll] = useState(false);
  const total = file.hunks.reduce((a, h) => a + h.lines.length, 0);
  let left = all ? Infinity : max;
  return (
    <section className="c-diff-file">
      <header>
        <span className="c-diff-name">{file.name || 'Changes'}</span>
        {file.note ? <Tag>{DIFF_NOTES[file.note]}</Tag> : null}
        <span className="c-grow" />
        <span className="c-diff-count"><b className="add" aria-label={file.added + ' lines added'}>+{file.added}</b> <b className="del" aria-label={file.removed + ' lines removed'}>−{file.removed}</b></span>
      </header>
      {total ? (
        <div className={cx('c-diff-body', wrap && 'wrap')} tabIndex={0} role="group" aria-label={'Changes in ' + (file.name || 'the text')}>
          <div className="c-diff-lines">
            {file.hunks.map((h, hi) => {
              if (left <= 0) return null;
              const lines = h.lines.slice(0, left);
              left -= lines.length;
              return (
                <div key={hi} className="c-diff-part">
                  {hi > 0 || h.head ? <div className="c-diff-skip">{h.head || '⋯'}</div> : null}
                  {lines.map((l, li) => (
                    <div key={li} className={cx('c-diff-line', l.k)}>
                      <span className="no old">{l.o || ''}</span><span className="no">{l.n || ''}</span>
                      <span className="sign">{l.k === 'add' ? '+' : l.k === 'del' ? '−' : ' '}</span>
                      <code>{l.t || ' '}</code>
                    </div>
                  ))}
                </div>
              );
            })}
          </div>
        </div>
      ) : null}
      {!all && total > max ? <button type="button" className="c-diff-more" onClick={() => setAll(true)}>{total - max === 1 ? 'Show the last line' : `Show the other ${total - max} lines`}</button> : null}
    </section>
  );
}
/* Text a computer wrote or will read: a command, a log, a file. copy adds a Copy button; lines numbers them. */
export const CodeBlock = ({ code, title, lines, wrap, copy = true, max }) => {
  const [copied, setCopied] = useState(false);
  const text = String(code == null ? '' : code).replace(/\n$/, '');
  const doCopy = async () => {
    try { await navigator.clipboard.writeText(text); }
    catch {
      const t = document.createElement('textarea');
      t.value = text; t.style.position = 'fixed'; t.style.opacity = '0';
      document.body.appendChild(t); t.select();
      try { document.execCommand('copy'); } catch { /* the person can still select it */ }
      t.remove();
    }
    setCopied(true);
    setTimeout(() => setCopied(false), 1600);
  };
  return (
    <div className={cx('c-code', wrap && 'wrap', title && 'titled')}>
      {title || copy ? (
        <div className="c-code-head">
          <span className="c-code-title">{title}</span>
          {copy ? <button type="button" className="c-code-copy" onClick={doCopy} aria-live="polite">{copied ? <Check size={14} /> : <CopyIcon size={14} />}{copied ? 'Copied' : 'Copy'}</button> : null}
        </div>
      ) : null}
      <pre tabIndex={0} style={max ? { maxHeight: max } : undefined}>
        {lines
          ? text.split('\n').map((l, i) => <span key={i} className="c-code-line"><i>{i + 1}</i>{l + '\n'}</span>)
          : text}
      </pre>
    </div>
  );
};
/* Keys to press: <KeyHint keys="Mod K" /> shows ⌘ K on a Mac and Ctrl K elsewhere. */
const MAC = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform || '');
const KEY_WORDS = { mod: MAC ? '⌘' : 'Ctrl', shift: MAC ? '⇧' : 'Shift', alt: MAC ? '⌥' : 'Alt', enter: '↵', esc: 'Esc', escape: 'Esc', up: '↑', down: '↓', left: '←', right: '→', space: 'Space', tab: 'Tab', del: 'Del' };
export const KeyHint = ({ keys }) => (
  <span className="c-keys">
    {(Array.isArray(keys) ? keys : String(keys || '').split(/[\s+]+/).filter(Boolean)).map((k, i) => <kbd key={i}>{KEY_WORDS[k.toLowerCase()] || (k.length === 1 ? k.toUpperCase() : k)}</kbd>)}
  </span>
);

/* ------------------------------------------------------------- overlays */

const SheetHead = ({ title, onClose }) => (
  <div className="c-dialog-head">
    <Title>{title}</Title>
    <button type="button" className="c-btn ghost c-iconbtn" aria-label="Close" onClick={onClose}><Cross size={18} /></button>
  </div>
);
/* Something to decide or fill in, in front of everything. Escape or a press outside closes it. */
export const Sheet = ({ title, onClose, children, actions }) => {
  const box = useDialog(onClose);
  return (
    <Portal>
      <div className="c-sheet-back" onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}>
        <div className="c-sheet" role="dialog" aria-modal="true" aria-label={title} ref={box} tabIndex={-1}>
          <SheetHead title={title} onClose={onClose} />
          <div className="c-dialog-body"><Stack gap={4}>{children}</Stack></div>
          {actions ? <div className="c-dialog-foot">{actions}</div> : null}
        </div>
      </div>
    </Portal>
  );
};
/* Detail beside the thing it belongs to. Slides in from the right (side="left" for the other edge);
   on a phone it comes up from the bottom. */
export const Drawer = ({ title, onClose, children, actions, side = 'right', width = 420 }) => {
  const box = useDialog(onClose);
  return (
    <Portal>
      <div className={cx('c-drawer-back', side)} onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}>
        <aside className="c-drawer" role="dialog" aria-modal="true" aria-label={title} ref={box} tabIndex={-1} style={{ '--drawer-w': width + 'px' }}>
          <i className="c-drawer-grip" aria-hidden="true" />
          <SheetHead title={title} onClose={onClose} />
          <div className="c-dialog-body"><Stack gap={4}>{children}</Stack></div>
          {actions ? <div className="c-dialog-foot">{actions}</div> : null}
        </aside>
      </div>
    </Portal>
  );
};
/* A short list of things to do, opened from a button.
     <Menu label="More for this room" items={[{ id, label, hint, icon, danger, disabled, onPress }, '-', …]} />
     <Menu trigger={<Button>Hand over</Button>} items={…} align="end" />
   Arrow keys move, Enter picks, Escape closes. On a phone it comes up from the bottom. */
export const Menu = ({ items, trigger, label = 'More', align = 'start', small }) => {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState(null);
  const anchor = useRef(null), pop = useRef(null);
  const narrow = open && isNarrow();
  const close = useCallback((refocus) => {
    setOpen(false); setPos(null);
    if (refocus && anchor.current) { const b = anchor.current.querySelector('button, [tabindex]'); if (b) b.focus(); }
  }, []);
  useLayoutEffect(() => {
    if (!open || !pop.current || !anchor.current) return undefined;
    if (!narrow) setPos(placeBeside(anchor.current, pop.current, 'bottom', align));
    const first = pop.current.querySelector('[role=menuitem]:not([disabled])');
    if (first) first.focus({ preventScroll: true });
    const away = (e) => { if (pop.current && !pop.current.contains(e.target) && !anchor.current.contains(e.target)) close(false); };
    const gone = () => close(false);
    document.addEventListener('pointerdown', away, true);
    window.addEventListener('resize', gone);
    window.addEventListener('scroll', gone, true);
    return () => { document.removeEventListener('pointerdown', away, true); window.removeEventListener('resize', gone); window.removeEventListener('scroll', gone, true); };
  }, [open, narrow, align, close]);
  const key = (e) => {
    const all = [...pop.current.querySelectorAll('[role=menuitem]:not([disabled])')];
    const i = all.indexOf(document.activeElement);
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(true); }
    else if (e.key === 'ArrowDown') { e.preventDefault(); (all[i + 1] || all[0]).focus(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); (all[i - 1] || all[all.length - 1]).focus(); }
    else if (e.key === 'Home') { e.preventDefault(); all[0] && all[0].focus(); }
    else if (e.key === 'End') { e.preventDefault(); all.length && all[all.length - 1].focus(); }
    else if (e.key === 'Tab') close(false);
    else if (e.key.length === 1) { const hit = all.find(b => b.textContent.trim().toLowerCase().startsWith(e.key.toLowerCase())); if (hit) hit.focus(); }
  };
  const toggle = () => (open ? close(false) : setOpen(true));
  const button = trigger && isValidElement(trigger)
    ? cloneElement(trigger, { 'aria-haspopup': 'menu', 'aria-expanded': open, onClick: (e) => { if (trigger.props.onClick) trigger.props.onClick(e); toggle(); } })
    : <Button kind="ghost" small={small} className="c-iconbtn" icon={<More size={small ? 18 : 20} />} aria-label={label} aria-haspopup="menu" aria-expanded={open} onClick={toggle} />;
  return (
    <span className="c-menu-anchor" ref={anchor} onKeyDown={e => { if (!open && e.key === 'ArrowDown') { e.preventDefault(); setOpen(true); } }}>
      {button}
      {open ? (
        <Portal>
          {narrow ? <div className="c-menu-back" onClick={() => close(false)} /> : null}
          <div className={cx('c-menu', narrow && 'bottom', pos && pos.up && 'up')} role="menu" aria-label={label} ref={pop} onKeyDown={key}
               style={narrow ? undefined : pos ? { top: pos.top, left: pos.left } : { top: 0, left: 0, opacity: 0 }}>
            {items.filter(Boolean).map((it, i) => (
              it === '-' || it.divider ? <hr key={'d' + i} />
                : <button key={it.id || i} type="button" role="menuitem" className={cx(it.danger && 'danger')} disabled={it.disabled}
                          onClick={() => { close(true); if (it.onPress) it.onPress(); }}>
                    {it.icon ? <span className="c-menu-icon">{it.icon}</span> : null}
                    <span className="c-grow">{it.label}{it.sub ? <small>{it.sub}</small> : null}</span>
                    {it.hint ? <em>{it.hint}</em> : null}
                  </button>
            ))}
          </div>
        </Portal>
      ) : null}
    </span>
  );
};
/* A few words about the thing under the pointer or the keyboard. Never the only place something is said. */
export const Tooltip = ({ text, side = 'top', children }) => {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState(null);
  const anchor = useRef(null), pop = useRef(null), timer = useRef(0);
  const id = useId();
  const show = (wait) => { clearTimeout(timer.current); timer.current = setTimeout(() => setOpen(true), wait); };
  const hide = () => { clearTimeout(timer.current); setOpen(false); setPos(null); };
  useEffect(() => () => clearTimeout(timer.current), []);
  useLayoutEffect(() => {
    if (open && pop.current && anchor.current) setPos(placeBeside(anchor.current, pop.current, side, 'center', 8));
  }, [open, side, text]);
  useEffect(() => {
    if (!open) return undefined;
    const fn = (e) => { if (e.key === 'Escape') hide(); };
    window.addEventListener('keydown', fn);
    window.addEventListener('scroll', hide, true);
    return () => { window.removeEventListener('keydown', fn); window.removeEventListener('scroll', hide, true); };
  }, [open]);
  if (!text) return children;
  const only = Children.count(children) === 1 && isValidElement(children) ? children : null;
  return (
    <span className="c-tip-anchor" ref={anchor} onPointerEnter={e => { if (e.pointerType !== 'touch') show(350); }} onPointerLeave={hide}
          onFocus={e => { try { if (e.target.matches(':focus-visible')) show(0); } catch { show(0); } }} onBlur={hide} onPointerDown={hide}>
      {only ? cloneElement(only, { 'aria-describedby': open ? id : only.props['aria-describedby'] }) : children}
      {open ? <Portal><span className={cx('c-tip', pos && (pos.up ? 'up' : 'down'))} role="tooltip" id={id} ref={pop} style={pos ? { top: pos.top, left: pos.left } : { top: 0, left: 0, visibility: 'hidden' }}>{text}</span></Portal> : null}
    </span>
  );
};

/* ---------------------------------------------------- waiting and telling */

export const Spinner = () => <span className="c-spin" role="status" aria-label="Working" />;
/* The shape of what is coming, while it loads: <Skeleton lines={3} />, or one piece: <Skeleton w={120} h={32} />, <Skeleton round w={32} />. */
export const Skeleton = ({ lines, w, h, round }) => (
  lines
    ? <span className="c-skel-lines" aria-hidden="true">{Array.from({ length: lines }, (_, i) => <i key={i} className="c-skel" style={{ width: i === lines - 1 && lines > 1 ? '62%' : '100%' }} />)}</span>
    : <i className={cx('c-skel', round && 'round')} aria-hidden="true" style={{ width: w, height: round ? (h || w) : h }} />
);
/* tone: '' (needs attention) | bad | good | info */
const BANNER_ICONS = { '': Warn, bad: Bad, good: Good, info: Info };
export const Banner = ({ tone = '', children, action, icon }) => {
  const I = BANNER_ICONS[tone] || Warn;
  return (
    <div className={cx('c-banner', tone)} role={tone === 'bad' ? 'alert' : 'status'}>
      <span className="c-banner-icon">{icon || <I size={18} />}</span><Grow>{children}</Grow>{action}
    </div>
  );
};
/* Show while loading, or what went wrong, else the children. */
export const Loaded = ({ load, children }) => (
  load.error && !load.data ? <Banner tone="bad" action={<Button small onClick={load.reload}>Try again</Button>}>{load.error}</Banner>
    : load.loading && !load.data ? <div className="c-loading" role="status" aria-label="Opening"><Skeleton lines={3} /></div>
      : children
);

/* ------------------------------------------------------------------ words */

export const money = (n, currency = 'USD') => currency === 'USD'
  ? new Intl.NumberFormat(undefined, { style: 'currency', currency: 'USD', maximumFractionDigits: n < 1 ? 4 : 2 }).format(n || 0)
  : `${new Intl.NumberFormat(undefined, { maximumFractionDigits: 4 }).format(n || 0)} ${currency}`;
export const ago = (ms) => {
  const s = Math.max(0, (Date.now() - ms) / 1000);
  if (s < 45) return 'just now';
  if (s < 3600) return Math.round(s / 60) + ' min ago';
  if (s < 86400) return Math.round(s / 3600) + ' h ago';
  return new Date(ms).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
};
export const clock = (ms) => new Date(ms).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
