/* Wallets: a card for each coworker's wallet on the Internet Computer.

   The wallet is the member's own. This app shows what the office is allowed to
   see, lets a payment be asked for (it goes through the spend door first), and
   pulls the brake. Everything else, limits included, is the owner's: for those
   the app shows the exact step and never pretends to have done it. */
import { useEffect, useRef, useState } from 'react';
import { registerApp } from '../kernel/apps.js';
import { useLoad, useAction } from '../kernel/os.jsx';
import * as api from '../kernel/api.js';
import { Page, Card, Button, Pill, Avatar, Stack, Row, Grow, Hint, Label, Field, Input, Select, Meter, Empty, Sheet, Banner, Loaded, ago } from '../design/ui.jsx';
import './wallets.css';

const fmt = (n) => new Intl.NumberFormat(undefined, { maximumFractionDigits: 6 }).format(n || 0);
const enc = encodeURIComponent;

const STATES = {
  ready: ['working', 'Ready'], frozen: ['stopped', 'Frozen'], no_account: ['', 'No account yet'], waiting_for_you: ['asks', 'Waiting for you'],
  no_wallet: ['', 'No wallet yet'], unknown: ['', 'Cannot be seen just now'],
};
const PAY_STATES = {
  paid: ['working', 'Paid'], sent: ['chain', 'On its way'], sending: ['chain', 'Paying'], waiting: ['asks', 'Waits for you'], refused: ['stopped', 'Refused'],
  failed: ['stopped', 'Did not go'], said_no: ['stopped', 'You said no'], in_doubt: ['asks', 'In doubt'], asking: ['asks', 'Needs your yes'],
};

/* A line for the owner's own terminal, with a button that copies it. */
export function Command({ text, label = 'Copy' }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try { await navigator.clipboard.writeText(text); } catch {
      const t = document.createElement('textarea'); t.value = text; document.body.appendChild(t); t.select();
      try { document.execCommand('copy'); } catch { /* the text is on screen to select by hand */ }
      t.remove();
    }
    setCopied(true); setTimeout(() => setCopied(false), 1800);
  };
  return (
    <div className="wallets-cmd">
      <code tabIndex={0} aria-label="The line to run in your own terminal">{text}</code>
      <Button small onClick={copy} aria-live="polite">{copied ? 'Copied' : label}</Button>
    </div>
  );
}

/* A step only the owner can take: what it does, and the exact line. */
export function Step({ step }) {
  if (!step) return null;
  return (
    <Stack gap={2}>
      <div>{step.text}</div>
      {step.command ? <Command text={step.command} /> : null}
      {step.command_no ? <><Hint>To say no instead:</Hint><Command text={step.command_no} /></> : null}
      {step.after ? <Hint>{step.after}</Hint> : null}
    </Stack>
  );
}

function WhoHoldsWhat({ holds }) {
  return (
    <div className="wallets-holds">
      {(holds || []).map(h => (
        <div key={h.who} className="wallets-hold"><Label>{h.who}</Label><div>{h.what}</div></div>
      ))}
    </div>
  );
}

function SetUp({ data, reload }) {
  const [address, setAddress] = useState('');
  const [run, busy] = useAction();
  const connect = () => run(() => api.post('/cos/chain/wallets/connect', { address }).then(reload), 'Wallet connected');
  return (
    <Stack gap={4}>
      <Banner tone="info">{data.why}</Banner>
      <Card>
        <Stack gap={4}>
          <Label>How a wallet is set up, and who does what</Label>
          <ol className="wallets-steps">
            {data.steps.map((s, i) => (
              <li key={s.id} className={s.done ? 'done' : ''}>
                <span className="wallets-n" aria-hidden="true">{s.done ? '✓' : i + 1}</span>
                <Stack gap={2}>
                  <Row gap={2} wrap><b>{s.title}</b><Pill tone={s.who === 'you' ? 'accent' : 'chain'}>{s.who === 'you' ? 'You do this' : 'The office and you'}</Pill></Row>
                  <div className="wallets-soft">{s.text}</div>
                  {s.command && !s.done ? <Command text={s.command} /> : null}
                  {s.id === 'connect' && !s.done ? (
                    <Row gap={2} wrap className="wallets-connect">
                      <Grow><Field label="Your wallet's address"><Input value={address} onChange={e => setAddress(e.target.value)} placeholder="xxxxx-xxxxx-xxxxx-xxxxx-cai" spellCheck={false} autoCapitalize="none" /></Field></Grow>
                      <Button kind="primary" disabled={busy || !address.trim()} onClick={connect}>Connect this wallet</Button>
                    </Row>
                  ) : null}
                </Stack>
              </li>
            ))}
          </ol>
        </Stack>
      </Card>
      <Card><Stack gap={3}><Label>Who holds what</Label><WhoHoldsWhat holds={data.holds} /></Stack></Card>
    </Stack>
  );
}

function PaySheet({ c, onClose, reload }) {
  const [token, setToken] = useState(c.limits[0] ? c.limits[0].token : '');
  const [amount, setAmount] = useState('');
  const [to, setTo] = useState(c.destinations[0] ? c.destinations[0].label : '');
  const [note, setNote] = useState('');
  const [run, busy] = useAction();
  const lim = c.limits.find(l => l.token === token);
  const n = Number(amount);
  const over = lim && n > 0 && (n > lim.per_payment || lim.spent_today + n > lim.per_day);
  const go = () => run(() => api.post(`/cos/chain/wallets/${enc(c.name)}/pay`, { token, amount, to, note }).then(reload).then(() => true)).then(ok => { if (ok) onClose(); });
  if (!c.limits.length || !c.destinations.length) {
    return (
      <Sheet title={`Pay from ${c.name}'s wallet`} onClose={onClose} actions={<Button onClick={onClose}>Close</Button>}>
        <div>{c.name} cannot pay anything yet. {!c.limits.length ? 'It has no limit for any token, ' : 'It has no place it may pay, '}
          and only you can give it one, in your own wallet.</div>
      </Sheet>
    );
  }
  return (
    <Sheet title={`Pay from ${c.name}'s wallet`} onClose={onClose}
           actions={<><Button onClick={onClose}>Not now</Button><Button kind="primary" disabled={busy || !(n > 0)} onClick={go}>Ask to pay</Button></>}>
      <Row gap={3} wrap>
        <Grow><Field label="Amount"><Input inputMode="decimal" value={amount} onChange={e => setAmount(e.target.value)} placeholder="0" autoFocus /></Field></Grow>
        <Field label="Token"><Select value={token} onChange={e => setToken(e.target.value)}>{c.limits.map(l => <option key={l.token} value={l.token}>{l.symbol}</option>)}</Select></Field>
      </Row>
      <Field label="To" hint="Only places you put on this coworker's list in your wallet."><Select value={to} onChange={e => setTo(e.target.value)}>{c.destinations.map(d => <option key={d.label} value={d.label}>{d.label}</option>)}</Select></Field>
      <Field label="What it is for"><Input value={note} onChange={e => setNote(e.target.value)} placeholder="Cycles for ckBAT Pulse" /></Field>
      {lim ? <Hint>{over
        ? `This is over ${c.name}'s limit (${fmt(lim.per_payment)} a payment, ${fmt(lim.per_day)} a day). After your yes it will still wait in your wallet until you let it through there.`
        : `You are asked for your yes first. Then the wallet checks ${c.name}'s limit itself: ${fmt(lim.per_payment)} ${lim.symbol} a payment, ${fmt(lim.per_day)} a day.`}</Hint> : null}
    </Sheet>
  );
}

function LimitSheet({ c, onClose }) {
  const [token, setToken] = useState(c.limits[0] ? c.limits[0].token : (c.holds[0] || {}).token || '');
  const cur = c.limits.find(l => l.token === token);
  const [each, setEach] = useState(cur ? String(cur.per_payment) : '');
  const [day, setDay] = useState(cur ? String(cur.per_day) : '');
  const [step, setStep] = useState(null);
  const [run, busy] = useAction();
  const tokens = [...c.limits, ...c.holds.filter(h => !c.limits.some(l => l.token === h.token))];
  const pick = (t) => { setToken(t); const l = c.limits.find(x => x.token === t); setEach(l ? String(l.per_payment) : ''); setDay(l ? String(l.per_day) : ''); setStep(null); };
  const go = () => run(() => api.post(`/cos/chain/wallets/${enc(c.name)}/limits`, { token, per_payment: each, per_day: day })).then(out => { if (out) setStep(out.step); });
  return (
    <Sheet title={step ? step.title : `Change a limit for ${c.name}`} onClose={onClose}
           actions={step ? <Button kind="primary" onClick={onClose}>Done</Button>
             : <><Button onClick={onClose}>Not now</Button><Button kind="primary" disabled={busy || !(Number(each) > 0) || !(Number(day) > 0)} onClick={go}>Show me the step</Button></>}>
      {step ? <Step step={step} /> : (
        <>
          <div>Limits live in your wallet on the Internet Computer. Only you can change them, by signing in your own wallet or tool. Choose the new limit and the office writes out the exact step.</div>
          <Field label="Token"><Select value={token} onChange={e => pick(e.target.value)}>{tokens.map(t => <option key={t.token} value={t.token}>{t.symbol}</option>)}</Select></Field>
          <Row gap={3} wrap>
            <Grow><Field label="Most in one payment"><Input inputMode="decimal" value={each} onChange={e => setEach(e.target.value)} placeholder="0" /></Field></Grow>
            <Grow><Field label="Most in one day"><Input inputMode="decimal" value={day} onChange={e => setDay(e.target.value)} placeholder="0" /></Field></Grow>
          </Row>
        </>
      )}
    </Sheet>
  );
}

function FreezeSheet({ c, onClose, reload }) {
  const [run, busy] = useAction();
  const go = () => run(() => api.post(`/cos/chain/wallets/${enc(c.name)}/freeze`).then(reload), `${c.name}'s wallet is frozen`).then(onClose);
  return (
    <Sheet title={`Freeze ${c.name}'s wallet?`} onClose={onClose}
           actions={<><Button onClick={onClose}>Not now</Button><Button kind="danger" disabled={busy} onClick={go}>Freeze {c.name}'s wallet</Button></>}>
      <div>Nothing will leave {c.name}'s wallet from this moment. What it holds stays where it is, and you can still take it out yourself.</div>
      <div>The office can pull this brake, and only you can release it, in your own wallet.</div>
    </Sheet>
  );
}

function Ask({ ask, os, reload }) {
  const [run, busy] = useAction();
  const door = (os.doors || []).find(d => d.kind === 'spend' && d.title === ask.title);
  const answer = (allow) => run(() => (os.demo
    ? api.post(`/cos/chain/wallets/${enc(ask.coworker)}/answer`, { ask: ask.id, allow })
    : os.answer(door, allow)).then(reload));
  const [tone, word] = PAY_STATES[ask.state] || ['', ask.state];
  if (ask.state === 'asking') {
    return (
      <div className="wallets-ask">
        <Stack gap={2}>
          <Row gap={2} wrap><Pill tone="asks" live>Needs your yes</Pill><b>Pay {ask.amount_text} {ask.symbol} to {ask.to}</b></Row>
          {ask.note ? <Hint>{ask.note}</Hint> : null}
          {os.demo || door
            ? <Row gap={2} wrap><Button kind="primary" small disabled={busy} onClick={() => answer(true)}>Yes, pay</Button><Button small disabled={busy} onClick={() => answer(false)}>No</Button></Row>
            : <Hint>Answer it where the office asks for your yes.</Hint>}
        </Stack>
      </div>
    );
  }
  return (
    <div className="wallets-ask quiet">
      <Row gap={2} wrap><Pill tone={tone}>{word}</Pill><span>{ask.amount_text} {ask.symbol} to {ask.to}</span><Grow /><Hint>{ago(ask.at)}</Hint></Row>
      {ask.why && ask.state !== 'paid' ? <Hint>{ask.why}</Hint> : null}
    </div>
  );
}

function WalletCard({ c, asks, os, reload, lit }) {
  const [sheet, setSheet] = useState('');
  const [step, setStep] = useState(null);
  const [all, setAll] = useState(false);
  const [run, busy] = useAction();
  const ref = useRef(null);
  useEffect(() => { if (lit && ref.current) ref.current.scrollIntoView({ block: 'nearest' }); }, [lit]);
  const [tone, word] = STATES[c.state] || ['', c.state];
  const mine = asks.filter(a => a.coworker === c.name);
  const open = mine.filter(a => a.state === 'asking' || a.state === 'sending');
  const recent = mine.filter(a => ['refused', 'in_doubt'].includes(a.state) && Date.now() - a.at < 3600000).slice(0, 1);
  const head = (
    <Row gap={3}>
      <Avatar name={c.name} size={40} />
      <Grow><div className="wallets-name">{c.name}</div>{c.evm_address ? <Hint>Also has an address on other chains</Hint> : null}</Grow>
      <Pill tone={tone}>{word}</Pill>
    </Row>
  );
  if (c.state === 'no_account' || c.state === 'no_wallet' || c.state === 'unknown') {
    return (
      <Card className={lit ? 'wallets-card lit' : 'wallets-card'}><div ref={ref} /><Stack gap={3}>
        {head}
        <div className="wallets-soft">{c.why || (c.state === 'unknown' ? 'The wallet could not be reached, so this card is empty for now.' : `${c.name} can work without a wallet. It only needs one to pay for things.`)}</div>
        {c.state === 'no_account' ? <Row><Button disabled={busy} onClick={() => run(() => api.post(`/cos/chain/wallets/${enc(c.name)}/account`).then(reload))}>Make {c.name}'s account</Button></Row> : null}
      </Stack></Card>
    );
  }
  if (c.state === 'waiting_for_you') {
    return (
      <Card className={lit ? 'wallets-card lit' : 'wallets-card'}><div ref={ref} /><Stack gap={3}>
        {head}
        <div>{c.why}</div>
        <Step step={c.step} />
      </Stack></Card>
    );
  }
  const rows = all ? c.history : c.history.slice(0, 4);
  return (
    <Card className={lit ? 'wallets-card lit' : 'wallets-card'}><div ref={ref} /><Stack gap={4}>
      {head}
      {c.frozen ? <Banner tone="bad" action={c.step ? <Button small onClick={() => setStep(c.step)}>How to unfreeze</Button> : null}>Frozen. Nothing can leave this wallet until you unfreeze it.</Banner> : null}
      {open.map(a => <Ask key={a.id} ask={a} os={os} reload={reload} />)}
      {recent.map(a => <Ask key={a.id} ask={a} os={os} reload={reload} />)}

      <div>
        <Label>Holds</Label>
        <div className="wallets-held">
          {c.holds.length ? c.holds.map(h => (
            <div key={h.token} className="wallets-coin"><b>{h.amount === null ? '?' : fmt(h.amount)}</b><span>{h.symbol}</span>{h.stock ? <Pill>Stock token</Pill> : null}</div>
          )) : <Hint>Nothing yet. You send it what it should work with.</Hint>}
        </div>
      </div>

      <div>
        <Label>Limits today</Label>
        {c.limits.length ? <Stack gap={3}>{c.limits.map(l => (
          <div key={l.token}>
            <Row gap={2}><Grow><b>{fmt(l.spent_today)}</b> of {fmt(l.per_day)} {l.symbol} spent</Grow><Hint>up to {fmt(l.per_payment)} a payment</Hint></Row>
            <Meter value={l.spent_today} max={l.per_day || 1} label={`${l.symbol} spent today`} />
          </div>
        ))}</Stack> : <Hint>No limits yet, so {c.name} cannot pay anything. Only you can set one.</Hint>}
      </div>

      <div className="wallets-two">
        <div><Label>May hold</Label><Row gap={1} wrap>{c.may_hold.length ? c.may_hold.map(s => <Pill key={s} tone="chain">{s}</Pill>) : <Hint>Nothing yet</Hint>}</Row></div>
        <div><Label>May pay</Label><Row gap={1} wrap>{c.destinations.length ? c.destinations.map(d => <Pill key={d.label}>{d.label}</Pill>) : <Hint>Nowhere yet</Hint>}</Row></div>
      </div>

      <div>
        <Label>History</Label>
        {rows.length ? <div className="wallets-history">{rows.map(p => {
          const [pt, pw] = PAY_STATES[p.state] || ['', p.state];
          return (
            <div key={p.id} className="wallets-pay">
              <Row gap={2}>
                <Grow><b>{p.amount_text} {p.symbol}</b> to {p.to}{p.by_owner ? ' · you let it through' : ''}</Grow>
                <Pill tone={pt}>{pw}</Pill>
              </Row>
              <Row gap={2}><Grow><Hint>{p.note || p.why || (p.kind === 'approve' ? 'An allowance it may draw on for a day' : '')}</Hint></Grow><Hint>{ago(p.at)}</Hint></Row>
              {p.step ? <Row><Button small onClick={() => setStep(p.step)}>How to let it through</Button></Row> : null}
            </div>
          );
        })}</div> : <Hint>No payments yet.</Hint>}
        {c.history.length > 4 ? <Button small kind="ghost" onClick={() => setAll(a => !a)}>{all ? 'Show fewer' : `Show all ${c.history.length}`}</Button> : null}
      </div>

      <Row gap={2} wrap>
        <Button disabled={c.frozen} onClick={() => setSheet('pay')}>Pay…</Button>
        <Button onClick={() => setSheet('limit')}>Change a limit…</Button>
        <Grow />
        {!c.frozen ? <Button kind="danger" onClick={() => setSheet('freeze')}>Freeze</Button> : null}
      </Row>
      {sheet === 'pay' ? <PaySheet c={c} onClose={() => setSheet('')} reload={reload} /> : null}
      {sheet === 'limit' ? <LimitSheet c={c} onClose={() => setSheet('')} /> : null}
      {sheet === 'freeze' ? <FreezeSheet c={c} onClose={() => setSheet('')} reload={reload} /> : null}
      {step ? <Sheet title={step.title} onClose={() => setStep(null)} actions={<Button kind="primary" onClick={() => setStep(null)}>Done</Button>}><Step step={step} /></Sheet> : null}
    </Stack></Card>
  );
}

function WalletsApp({ params, os }) {
  const has = os.has('chain');
  const load = useLoad(has ? '/cos/chain/wallets' : '', { on: 'wallet.,door.', every: 20000 });
  const [sheet, setSheet] = useState('');
  const d = load.data;
  if (!has) return <Page title="Wallets"><Empty title="Wallets are not running in this office">The part of the office that talks to the Internet Computer did not start. Your coworkers can work without it; they just cannot pay for anything.</Empty></Page>;
  const bank = d && (d.links || []).find(l => l.id === 'bankingbrave');
  return (
    <Page title="Wallets" sub="A wallet for each coworker on the Internet Computer. You set the limits, and the wallet itself enforces them."
          actions={d ? <>
            <Button onClick={() => setSheet('holds')}>Who holds what</Button>
            {bank ? <a className="c-btn wallets-go" href={bank.url} target="_blank" rel="noreferrer">Open BankingBrave</a> : null}
          </> : null}>
      <Loaded load={load}>{d ? (
        d.state === 'not_set_up' ? <SetUp data={d} reload={load.reload} /> : (
          <Stack gap={4}>
            {d.state === 'unreachable' ? <Banner action={<Button small onClick={load.reload}>Look again</Button>}>{d.why}</Banner> : null}
            {d.state === 'ready' ? (
              <div className="wallets-strip">
                <div><Label>Your wallet</Label><Row gap={2}><Pill tone="chain">{d.network === 'test' ? 'On a test network' : 'On the Internet Computer'}</Pill></Row>
                  <code className="wallets-addr" title="Your wallet's address. It is public.">{d.address}</code></div>
                {d.cycles ? <div><Label>What keeps it running</Label><div className={d.cycles.low ? 'wallets-warn' : ''}>{d.cycles.text}</div><Hint>Cycles are what a program on the Internet Computer pays with to stay on.</Hint></div> : null}
                {d.stock && d.stock.listed.length ? <div><Label>Stock tokens</Label><Row gap={2} wrap><Pill tone={d.stock.on ? 'asks' : ''}>{d.stock.on ? 'Switched on' : 'Switched off'}</Pill>
                  {d.stock.step ? <Button small kind="ghost" onClick={() => setSheet('stock')}>How it works</Button> : null}</Row><Hint>{d.stock.on ? d.stock.text : 'No coworker can move one until you switch them on.'}</Hint></div> : null}
              </div>
            ) : null}
            {d.coworkers.length ? (
              <div className="wallets-grid">
                {d.coworkers.map(c => <WalletCard key={c.name} c={c} asks={d.asks || []} os={os} reload={load.reload} lit={!!params && String(params).toLowerCase() === c.name.toLowerCase()} />)}
              </div>
            ) : <Empty title="No coworker has an account yet">When you hire a coworker it shows up here, and you can give it an account in your wallet.</Empty>}
          </Stack>
        )
      ) : null}</Loaded>
      {sheet === 'holds' && d ? <Sheet title="Who holds what" onClose={() => setSheet('')} actions={<Button kind="primary" onClick={() => setSheet('')}>Done</Button>}><WhoHoldsWhat holds={d.holds} /></Sheet> : null}
      {sheet === 'stock' && d && d.stock ? <Sheet title="Stock tokens" onClose={() => setSheet('')} actions={<Button kind="primary" onClick={() => setSheet('')}>Done</Button>}>
        <div>{d.stock.text}</div><Step step={d.stock.step} /></Sheet> : null}
    </Page>
  );
}

function WalletsSummary({ os }) {
  const has = os.has('chain');
  const load = useLoad(has ? '/cos/chain/wallets' : '', { on: 'wallet.' });
  const d = load.data;
  if (!has) return <Hint>Wallets are not running in this office.</Hint>;
  if (!d) return <Hint>Looking…</Hint>;
  if (d.state === 'not_set_up') return <Hint>No wallet is connected yet.</Hint>;
  if (d.state === 'unreachable') return <Hint>The wallet cannot be seen just now.</Hint>;
  const live = d.coworkers.filter(c => c.limits);
  const waiting = live.reduce((n, c) => n + c.history.filter(p => p.state === 'waiting').length, 0) + (d.asks || []).filter(a => a.state === 'asking').length;
  const frozen = live.filter(c => c.frozen).length;
  return (
    <Stack gap={2}>
      <Row gap={2} wrap>
        <Pill tone={waiting ? 'asks' : 'chain'}>{waiting ? `${waiting} waiting for you` : `${live.length} ${live.length === 1 ? 'wallet' : 'wallets'}`}</Pill>
        {frozen ? <Pill tone="stopped">{frozen} frozen</Pill> : null}
      </Row>
      {live.slice(0, 3).map(c => {
        const l = c.limits[0];
        return <Row key={c.name} gap={2}><Avatar name={c.name} size={20} /><Grow>{c.name}</Grow><Hint>{l ? `${fmt(l.spent_today)} of ${fmt(l.per_day)} ${l.symbol} today` : 'no limit set'}</Hint></Row>;
      })}
    </Stack>
  );
}

const WalletsIcon = () => (
  <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
    <path d="M4 7.5A2.5 2.5 0 0 1 6.5 5H17a1 1 0 0 1 1 1v2" /><path d="M4 7.5V17a2.5 2.5 0 0 0 2.5 2.5H19a1 1 0 0 0 1-1V9a1 1 0 0 0-1-1H6.5A2.5 2.5 0 0 1 4 7.5Z" /><path d="M16 13.5h.5" />
  </svg>
);

registerApp({
  id: 'wallets', name: 'Wallets', icon: WalletsIcon, order: 70, component: WalletsApp, summary: WalletsSummary, size: { w: 1040, h: 720 },
  badge: (os) => (os.doors || []).filter(d => d.kind === 'spend').length,
  commands: (os) => [
    { id: 'wallets.open', title: 'Open Wallets', hint: 'What each coworker holds and may spend', run: () => os.open('wallets') },
    { id: 'wallets.bank', title: 'Open BankingBrave', hint: 'The exchange, in your own browser', run: () => window.open('https://obsidian.computer/?open=bankingbrave', '_blank', 'noreferrer') },
  ],
});
