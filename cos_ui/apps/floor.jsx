/* The floor: the pixel office, on Home. Every coworker sits in a small pixel
   room of their own, and one glance says who is working, who is waiting for
   your yes and who is free. It is drawn from the same facts as the lists
   below it, and each room opens that coworker's work.
   Drawn on a 40 by 30 grid and scaled up with hard edges, so it is pixel-sharp
   at any size. Colour still means state and nothing else: the screen glows
   green when working, a flag goes up in amber when a yes is needed. */
import { faceOf, hueOf } from '../design/ui.jsx';
import './floor.css';

const R = (p) => <rect {...p} />;

function Coworker({ name, x, y }) {
  const face = faceOf(name);
  const hue = hueOf(name);
  return (
    <g className="floor-who" transform={`translate(${x} ${y})`}>
      <rect width="8" height="8" fill={`hsl(${hue} ${face.deep ? 46 : 52}% ${face.deep ? 38 : 45}%)`} />
      <g fill={`hsl(${hue} 90% 95%)`}>{face.cells.map(([cx, cy]) => <rect key={cx + '.' + cy} x={1 + cx} y={1 + cy} width="1" height="1" />)}</g>
      <g fill={`hsl(${hue} 55% 20%)`}><rect x="2" y={face.eyeY} width="1" height="1" /><rect x="5" y={face.eyeY} width="1" height="1" /></g>
    </g>
  );
}

function RoomArt({ name, state }) {
  const hue = hueOf(name);
  const on = state === 'working' || state === 'asks';
  return (
    <svg className={'floor-art ' + (state || 'free')} viewBox="0 0 40 30" shapeRendering="crispEdges" aria-hidden="true">
      {/* wall, skirting, floor */}
      <rect width="40" height="21" fill={`hsl(${hue} 30% var(--floor-wall-l))`} />
      <rect y="20" width="40" height="1" fill="var(--floor-edge)" />
      <rect y="21" width="40" height="9" fill="var(--floor-ground)" />
      {[0, 8, 16, 24, 32].map(x => <rect key={x} x={x + 2} y="24" width="4" height="1" fill="var(--floor-ground-2)" />)}
      {[4, 12, 20, 28, 36].map(x => <rect key={x} x={x + 2} y="27" width="4" height="1" fill="var(--floor-ground-2)" />)}
      {/* a window, and a picture in the coworker's colour */}
      <rect x="3" y="4" width="9" height="8" fill="var(--floor-edge)" />
      <rect x="4" y="5" width="7" height="6" className="floor-sky" />
      <rect x="7" y="5" width="1" height="6" fill="var(--floor-edge)" />
      <rect x="31" y="5" width="6" height="5" fill="var(--floor-edge)" />
      <rect x="32" y="6" width="4" height="3" fill={`hsl(${hue} 60% 55%)`} />
      {/* the coworker, behind the desk */}
      <Coworker name={name} x={16} y={10} />
      {/* desk, screen, mug */}
      <rect x="9" y="18" width="22" height="2" fill="var(--floor-desk)" />
      <rect x="10" y="20" width="2" height="6" fill="var(--floor-desk-2)" />
      <rect x="28" y="20" width="2" height="6" fill="var(--floor-desk-2)" />
      <rect x="23" y="12" width="7" height="5" fill="var(--floor-edge)" />
      <rect x="24" y="13" width="5" height="3" className="floor-screen" />
      <rect x="26" y="17" width="1" height="1" fill="var(--floor-edge)" />
      <rect x="11" y="16" width="2" height="2" fill="var(--floor-mug)" />
      {on ? <g className="floor-steam"><rect x="11" y="14" width="1" height="1" /><rect x="12" y="13" width="1" height="1" /></g> : null}
      {/* what the room says */}
      {state === 'asks' ? (
        <g className="floor-flag"><rect x="14" y="1" width="7" height="7" /><rect x="16" y="8" width="2" height="1" />
          <rect x="17" y="2" width="1" height="3" className="floor-flag-ink" /><rect x="17" y="6" width="1" height="1" className="floor-flag-ink" /></g>
      ) : null}
      {state === 'working' ? <g className="floor-keys"><rect x="14" y="17" width="1" height="1" /><rect x="16" y="17" width="1" height="1" /><rect x="18" y="17" width="1" height="1" /></g> : null}
      {!on && state !== 'failed' && state !== 'stopped' ? <g className="floor-zz"><rect x="25" y="8" width="2" height="1" /><rect x="26" y="9" width="1" height="1" /><rect x="25" y="10" width="2" height="1" /></g> : null}
      {state === 'failed' || state === 'stopped' || state === 'interrupted' ? <rect x="24" y="13" width="5" height="3" className="floor-red" /> : null}
    </svg>
  );
}

function TableArt({ count }) {
  const sheets = Math.min(count, 4);
  return (
    <svg className="floor-art table" viewBox="0 0 40 30" shapeRendering="crispEdges" aria-hidden="true">
      <rect width="40" height="21" fill="var(--floor-hall)" />
      <rect y="20" width="40" height="1" fill="var(--floor-edge)" />
      <rect y="21" width="40" height="9" fill="var(--floor-ground)" />
      {[0, 8, 16, 24, 32].map(x => <rect key={x} x={x + 2} y="24" width="4" height="1" fill="var(--floor-ground-2)" />)}
      <rect x="12" y="4" width="16" height="9" fill="var(--floor-edge)" />
      <rect x="13" y="5" width="14" height="7" fill="var(--paper-3)" />
      {[6, 8, 10].map(y => <rect key={y} x="15" y={y} width={y === 8 ? 8 : 10} height="1" fill="var(--floor-ground-2)" />)}
      <rect x="6" y="17" width="28" height="3" fill="var(--floor-desk)" />
      <rect x="8" y="20" width="2" height="6" fill="var(--floor-desk-2)" />
      <rect x="30" y="20" width="2" height="6" fill="var(--floor-desk-2)" />
      {Array.from({ length: sheets }, (_, i) => (
        <g key={i}><rect x={9 + i * 6} y={15 - (i % 2)} width="5" height="2" fill="var(--paper-3)" /><rect x={9 + i * 6} y={16 - (i % 2)} width="5" height="1" fill="var(--floor-ground-2)" /></g>
      ))}
    </svg>
  );
}

const says = (p) => p.state === 'asks' ? 'needs your yes' : p.state === 'working' ? 'working'
  : p.state === 'failed' || p.state === 'stopped' || p.state === 'interrupted' ? 'stopped' : 'free';

export function Floor({ people, shared, os }) {
  if (!people.length) return null;
  const open = (p) => p.job ? os.open('work', p.job) : os.open('work');
  return (
    <section className="floor" aria-label="The office floor">
      <div className="floor-row">
        {people.map(p => (
          <button key={p.name} type="button" className={'floor-room ' + (p.state || 'free')} onClick={() => open(p)}
                  aria-label={`${p.name}, ${says(p)}${p.title ? ': ' + p.title : ''}`}>
            <RoomArt name={p.name} state={p.state} />
            <span className="floor-plate"><strong>{p.name}</strong><span>{says(p)}</span></span>
          </button>
        ))}
        {os.has('rooms') ? (
          <button type="button" className="floor-room table" onClick={() => os.open('rooms')}
                  aria-label={`Shared folder, ${shared ? shared.count : 0} files`}>
            <TableArt count={shared ? shared.count : 0} />
            <span className="floor-plate"><strong>Shared folder</strong><span>{shared && shared.count ? `${shared.count} ${shared.count === 1 ? 'file' : 'files'}` : 'empty'}</span></span>
          </button>
        ) : null}
      </div>
    </section>
  );
}
