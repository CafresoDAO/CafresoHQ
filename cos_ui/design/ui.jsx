/* The building blocks every app uses (docs/os/DESIGN.md). Names and props are
   a contract: change how they look freely, never what they are called. */
import { useEffect } from 'react';

const cx = (...a) => a.filter(Boolean).join(' ');

export const Button = ({ kind = '', small, icon, children, className, ...rest }) => (
  <button type="button" className={cx('c-btn', kind, small && 'small', className)} {...rest}>{icon}{children}</button>
);
export const Card = ({ flat, onPress, className, children, ...rest }) => (
  onPress
    ? <div role="button" tabIndex={0} className={cx('c-card press', flat && 'flat', className)} onClick={onPress}
           onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onPress(e); } }} {...rest}>{children}</div>
    : <div className={cx('c-card', flat && 'flat', className)} {...rest}>{children}</div>
);
/* tone: working | asks | stopped | chain | accent | '' */
export const Pill = ({ tone = '', live, children }) => (
  <span className={cx('c-pill', tone)}>{live ? <i className="c-dot live" /> : null}{children}</span>
);
/* The words for a job's or a room's state, the same everywhere. */
export const STATE_WORDS = {
  working: ['working', 'Working'], waiting: ['', 'Waiting its turn'], asks: ['asks', 'Needs your yes'],
  done: ['', 'Done'], failed: ['stopped', 'Did not work'], stopped: ['stopped', 'Stopped'],
  interrupted: ['stopped', 'Interrupted'], paused: ['', 'Paused'], asleep: ['', 'Asleep'], ready: ['working', 'Ready'],
};
export const StatePill = ({ state }) => {
  const [tone, word] = STATE_WORDS[state] || ['', state];
  return <Pill tone={tone} live={state === 'working'}>{word}</Pill>;
};
const HUES = [12, 38, 150, 172, 205, 262, 300, 335];
export const hueOf = (name) => HUES[[...String(name || '?')].reduce((a, c) => a + c.charCodeAt(0), 0) % HUES.length];
export const Avatar = ({ name, size = 32 }) => (
  <span className="c-avatar" aria-hidden="true"
        style={{ width: size, height: size, fontSize: size * .42, background: `hsl(${hueOf(name)} 55% 42%)` }}>
    {String(name || '?').trim().charAt(0).toUpperCase()}
  </span>
);
export const Stack = ({ gap = 3, className, style, children, ...rest }) => (
  <div className={cx('c-stack', className)} style={{ gap: `var(--s-${gap})`, ...style }} {...rest}>{children}</div>
);
export const Row = ({ gap = 3, wrap, className, style, children, ...rest }) => (
  <div className={cx('c-row', className)} style={{ gap: `var(--s-${gap})`, flexWrap: wrap ? 'wrap' : undefined, ...style }} {...rest}>{children}</div>
);
export const Grow = ({ children, ...rest }) => <div className="c-grow" {...rest}>{children}</div>;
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
export const Field = ({ label, hint, children }) => (
  <label className="c-field"><span className="c-label">{label}</span>{children}{hint ? <span className="c-hint">{hint}</span> : null}</label>
);
export const Input = ({ className, ...rest }) => <input className={cx('c-input', className)} {...rest} />;
export const TextArea = ({ className, ...rest }) => <textarea className={cx('c-input', className)} {...rest} />;
export const Select = ({ className, children, ...rest }) => <select className={cx('c-input', className)} {...rest}>{children}</select>;
export const Toggle = ({ label, ...rest }) => <input type="checkbox" role="switch" aria-label={label} className="c-toggle" {...rest} />;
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
export const Empty = ({ title, children, action }) => (
  <div className="c-empty"><h3>{title}</h3>{children ? <p>{children}</p> : null}{action}</div>
);
export const Tabs = ({ tabs, value, onChange }) => (
  <div className="c-tabs" role="tablist">
    {tabs.map(([id, label]) => (
      <button key={id} role="tab" aria-selected={value === id} onClick={() => onChange(id)}>{label}</button>
    ))}
  </div>
);
export const Sheet = ({ title, onClose, children, actions }) => {
  useEffect(() => {
    const fn = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', fn);
    return () => window.removeEventListener('keydown', fn);
  }, [onClose]);
  return (
    <div className="c-sheet-back" onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="c-sheet" role="dialog" aria-modal="true" aria-label={title}>
        <Stack gap={4}>
          <Title>{title}</Title>
          {children}
          {actions ? <Row gap={2} style={{ justifyContent: 'flex-end' }} wrap>{actions}</Row> : null}
        </Stack>
      </div>
    </div>
  );
};
export const List = ({ children }) => <div className="c-list">{children}</div>;
export const Item = ({ lead, title, sub, trail, onPress }) => (
  <div className="c-item" role={onPress ? 'button' : undefined} tabIndex={onPress ? 0 : undefined} onClick={onPress}
       onKeyDown={onPress ? (e => { if (e.key === 'Enter') onPress(e); }) : undefined} style={onPress ? { cursor: 'pointer' } : undefined}>
    {lead}
    <Grow><div style={{ fontWeight: 600 }}>{title}</div>{sub ? <div className="c-hint">{sub}</div> : null}</Grow>
    {trail}
  </div>
);
export const Spinner = () => <span className="c-spin" role="status" aria-label="Working" />;
/* tone: '' (needs attention) | bad | good | info */
export const Banner = ({ tone = '', children, action }) => (
  <div className={cx('c-banner', tone)} role={tone === 'bad' ? 'alert' : 'status'}><Grow>{children}</Grow>{action}</div>
);
/* Show while loading, or what went wrong, else the children. */
export const Loaded = ({ load, children }) => (
  load.error && !load.data ? <Banner tone="bad" action={<Button small onClick={load.reload}>Try again</Button>}>{load.error}</Banner>
    : load.loading && !load.data ? <Row gap={2}><Spinner /><Hint>Opening…</Hint></Row>
      : children
);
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
