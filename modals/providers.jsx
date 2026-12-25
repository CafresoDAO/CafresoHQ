import { HQ } from '../hq-runtime.jsx';
import { CafresoHQClient } from '../claude-client.jsx';
import { useSettingsStore } from './base.jsx';
const { useState: useStateM, useEffect: useEffectM } = React;

/* Mobile keyboards (iOS Safari especially) auto-capitalize the first character
   typed into a plain text field even with autocapitalize "off" honored
   inconsistently across versions — "https://" silently becomes "Https://", which
   fails to resolve with zero visible sign anything's wrong (the field looks
   identical). */
function normalizeUrlScheme(v) {
  return (v || '').replace(/^(https?):\/\//i, (_, s) => s.toLowerCase() + '://');
}
/* Every URL/token/path field below gets these four — belt for the scheme
   normalizer above, suspenders for the fields (folder paths, API keys)
   the normalizer can't safely touch at all: autocapitalize/autocorrect off
   so the mobile keyboard never mangles the first character in the first
   place, autocomplete off so a browser/password-manager suggestion can't
   silently overwrite a real key, spellcheck off so nothing gets a red
   squiggle (or a tap-to-replace) under a token. */
const NO_MANGLE_PROPS = { autoCapitalize: 'off', autoCorrect: 'off', autoComplete: 'off', spellCheck: false };

function CodexPanel({ s, update }) {
  const [status, setStatus] = useStateM({ configured: false, binary: '', override: '', allowedDirs: [], badDirs: [] });
  const [draft, setDraft] = useStateM('');
  const [busy, setBusy] = useStateM(false);
  const [msg, setMsg] = useStateM(null);

  const refresh = async () => {
    try {
      const st = await CafresoHQClient.codexStatus();
      setStatus(st);
      if (!draft) setDraft(st.override || '');
    } catch (_e) {}
  };
  const [models, setModels] = useStateM(CafresoHQClient.CODEX_MODELS);
  useEffectM(() => { refresh(); CafresoHQClient.codexModels().then(setModels); }, []);

  const save = async () => {
    setBusy(true); setMsg(null);
    try {
      await CafresoHQClient.codexConfigure(draft.trim());
      await refresh();
      setMsg({ ok: true, text: draft.trim() ? 'override saved' : 'cleared (using PATH)' });
    } catch (e) { setMsg({ ok: false, text: e.message }); }
    setBusy(false);
  };

  return (
    <div className="cb-panel">
      <h4>CODEX CLI</h4>
      <div className="hint" style={{marginBottom:10}}>
        Routes calls through your locally-installed <code>codex</code> CLI using the settings in
        <code> ~/.codex/config.toml</code>. Pick its model below. A coworker given
        a model of their own keeps it.
      </div>
      <div className="row-knob">
        <div>
          <div className="lbl">CLI status</div>
          <div className="sub">
            {status.configured
              ? <>found at <code>{status.binary}</code></>
              : 'codex binary not found on the proxy machine'}
            {msg && <span style={{marginLeft:8, color: msg.ok ? '#4a8c4a' : 'var(--error)'}}>{msg.text}</span>}
          </div>
          {!!status.badDirs?.length && (
            <div className="sub" style={{color:'var(--warning, #c97b2a)', marginTop:4}}>
              invalid CAFRESOHQ_ALLOWED_DIRS: {status.badDirs.join(', ')}
            </div>
          )}
        </div>
      </div>
      <div className="form-row" style={{marginBottom:8,marginTop:6}}>
        <label>OVERRIDE PATH</label>
        <input placeholder="(blank = look up `codex` on PATH)"
          value={draft} onChange={e=>setDraft(e.target.value)}/>
        <span className="hint">absolute path to a different codex binary; leave blank to auto-detect</span>
      </div>
      <div className="row-knob">
        <div>
          <div className="lbl">Default model</div>
          <div className="sub">left alone, Codex uses the one your plan gives it</div>
        </div>
        <select value={s.codexModel} onChange={e=>update({codexModel: e.target.value})}>
          {models.map(m => <option key={m} value={m}>{m === 'default' ? 'its own pick (recommended)' : m}</option>)}
        </select>
      </div>
      <div className="row-knob">
        <div><div className="lbl">Save override</div><div className="sub">stored in the proxy's memory; re-set on restart unless CAFRESOHQ_CODEX_BIN env var</div></div>
        <button className="px-btn secondary" onClick={save} disabled={busy}>{busy ? '...' : 'SAVE'}</button>
      </div>
    </div>
  );
}

export function VaultTab() {
  const [status, setStatus] = useStateM({
    configured: false, backend: 'fs', root: '', defaultRoot: '', restUrl: '', restKey: '',
    fsExists: false, restReachable: false, restDetail: '', unavailable: false, error: '',
  });
  const [draftRoot, setDraftRoot] = useStateM('');
  const [draftUrl, setDraftUrl] = useStateM('');
  const [draftKey, setDraftKey] = useStateM('');
  const [busy, setBusy] = useStateM(false);
  const [msg, setMsg] = useStateM(null);
  const [files, setFiles] = useStateM(null);

  const refresh = async () => {
    try {
      const s = await CafresoHQClient.vaultStatus();
      setStatus({ ...s, unavailable: false, error: '' });
      setDraftRoot(s.root || '');
      setDraftUrl(s.restUrl || '');
      // We never get the actual key back from the server; only the masked sentinel.
      if (!draftKey) setDraftKey('');
      if (s.configured) {
        try { setFiles(await CafresoHQClient.vaultList()); } catch (_e) { setFiles(null); }
      } else { setFiles(null); }
    } catch (e) {
      const message = e.message || 'CafresoHQ bridge is not reachable.';
      setStatus({
        configured: false, backend: 'fs', root: draftRoot || '', defaultRoot: '', restUrl: draftUrl || '', restKey: '',
        fsExists: false, restReachable: false, restDetail: '', unavailable: true, error: message,
      });
      setFiles(null);
      setMsg({ ok: false, text: message });
    }
  };
  useEffectM(() => { refresh(); }, []);

  const cleanLocalRoot = (value) => (value || '').trim().replace(/^["']+|["']+$/g, '');

  const setBackend = async (backend) => {
    setBusy(true); setMsg(null);
    try {
      await CafresoHQClient.vaultConfigure({ backend });
      HQ.clearVaultReadyCache();
      await refresh();
    } catch (e) { setMsg({ ok: false, text: e.message }); }
    setBusy(false);
  };

  const saveFs = async () => {
    const root = cleanLocalRoot(draftRoot);
    setBusy(true); setMsg(null);
    try {
      await CafresoHQClient.vaultConfigure({ backend: 'fs', root });
      HQ.clearVaultReadyCache();
      await refresh();
      setMsg({ ok: true, text: root ? 'configured' : 'cleared' });
    } catch (e) { setMsg({ ok: false, text: e.message }); }
    setBusy(false);
  };

  const useCafresoHQVault = async () => {
    const root = status.defaultRoot || draftRoot.trim();
    if (!root) return;
    setBusy(true); setMsg(null);
    try {
      setDraftRoot(root);
      await CafresoHQClient.vaultConfigure({ backend: 'fs', root });
      HQ.clearVaultReadyCache();
      await refresh();
      setMsg({ ok: true, text: 'using the CafresoHQ Library' });
    } catch (e) { setMsg({ ok: false, text: e.message }); }
    setBusy(false);
  };

  const detectObsidianVault = async () => {
    setBusy(true); setMsg(null);
    try {
      const found = await CafresoHQClient.vaultDiscover();
      const vaults = found.vaults || [];
      const pick = vaults.find(v => v.exists) || vaults[0];
      if (!pick) {
        setMsg({ ok: false, text: 'no Obsidian vaults found' });
      } else if (!pick.exists) {
        setMsg({ ok: false, text: `found ${pick.name}, but path is missing` });
      } else {
        setDraftRoot(pick.path);
        await CafresoHQClient.vaultConfigure({ backend: 'fs', root: pick.path });
        HQ.clearVaultReadyCache();
        await refresh();
        setMsg({ ok: true, text: `using ${pick.name}` });
      }
    } catch (e) { setMsg({ ok: false, text: e.message }); }
    setBusy(false);
  };

  const saveRest = async () => {
    setBusy(true); setMsg(null);
    try {
      const patch = { restUrl: normalizeUrlScheme(draftUrl.trim()) };
      if (draftKey.trim()) patch.restKey = draftKey.trim();
      await CafresoHQClient.vaultConfigure(patch);
      setDraftKey(''); // clear the in-memory draft so we don't redisplay
      HQ.clearVaultReadyCache();
      await refresh();
      setMsg({ ok: true, text: 'saved' });
    } catch (e) { setMsg({ ok: false, text: e.message }); }
    setBusy(false);
  };

  /* `isRest` was the whole model, so `!isRest` meant "local folder" — and on a
     fleet office running the oci backend that lit LOCAL DIRECTORY as the SELECTED
     storage, showed a local path with a green "✓ N notes indexed" tick beside it,
     and rendered USE APP VAULT / DETECT OBSIDIAN / SAVE. Each of those three posts
     {backend:'fs'}. */
  const isRest = status.backend === 'rest';
  const isOci = status.backend === 'oci';
  const isFs = !isRest && !isOci;
  /* Whether this office HAS fleet storage, which is not the same question as
     whether it is using it — `ociBucket` comes back from /vault/status
     whenever the container was provisioned with one, on any active backend.
     The chip has to key off this and not off isOci, or the way back closes
     behind the boss the moment they press LOCAL DIRECTORY: the control that
     returns them would be the one control the new state stops rendering. */
  const hasFleetStorage = isOci || !!status.ociBucket;

  return (
    <div className="cb-panel">
      <h4>LIBRARY</h4>
      <div className="row-knob">
        <div><div className="lbl">Storage</div><div className="sub">CafresoHQ works with a plain Markdown folder; Obsidian is optional</div></div>
        <div style={{display:'flex',gap:6,flexWrap:'wrap',justifyContent:'flex-end'}}>
          {/* Shown only on an office that HAS fleet storage: this is not a
              backend a boss can pick into existence, and a chip offering it
              on a laptop would be the same wrong door in the other
              direction. The server refuses it there too. */}
          {hasFleetStorage && (
            <button className={`px-btn ${isOci?'primary':'secondary'}`} style={{fontSize:9}}
              onClick={()=>setBackend('oci')} disabled={busy}>FLEET STORAGE</button>
          )}
          <button className={`px-btn ${isFs?'primary':'secondary'}`} style={{fontSize:9}} onClick={()=>setBackend('fs')} disabled={busy}>LOCAL DIRECTORY</button>
          <button className={`px-btn ${isRest?'primary':'secondary'}`} style={{fontSize:9}} onClick={()=>setBackend('rest')} disabled={busy}>OBSIDIAN REST</button>
        </div>
      </div>

      {isOci && (<>
        <div className="row-knob" style={{marginTop:6}}>
          <div>
            <div className="lbl">Status</div>
            <div className="sub">
              {status.ociBucket
                ? `✓ object storage · bucket ${status.ociBucket} · ${files?.length ?? '…'} file${files?.length === 1 ? '' : 's'} indexed`
                : '✕ no bucket named — this office was provisioned without one'}
              {msg && <span style={{marginLeft:8, color: msg.ok ? '#4a8c4a' : 'var(--error)'}}>{msg.text}</span>}
            </div>
          </div>
        </div>
        {/* §7: the honest sentence is "you cannot set this here", and it is
            only honest if it also says where it IS set. No field, because
            there is nothing on this screen that could supply credentials —
            the container authenticates as itself. The two buttons above
            still work: leaving fleet storage for a local folder is a real
            choice, it just has to be one the boss makes on purpose. */}
        <div className="hint" style={{marginTop:8}}>
          This office files its notes into its fleet's object storage, set when the
          office was set up (<code>OCI_VAULT_NAMESPACE</code>, <code>OCI_VAULT_BUCKET</code>,
          optional <code>OCI_VAULT_PREFIX</code>) — not from this screen, and not by
          pasting a key: this office signs its own requests.
          {/* Names the control, not a direction. The first draft said
              "switching to a local directory below" and the row of three
              buttons is above this paragraph — a sentence that sends the
              boss looking the wrong way is a small wrong door, and this
              panel exists because of a large one. */}
          {' '}{status.ociBucket
            ? 'Pressing LOCAL DIRECTORY above moves future notes off the bucket; the notes already in it stay where they are.'
            : 'Until a bucket is named, notes have nowhere to land — whoever sets this fleet up names it.'}
        </div>
      </>)}

      {isFs && (<>
        <div className="form-row" style={{marginBottom:8,marginTop:6}}>
          <label>LIBRARY FOLDER</label>
          <input placeholder={status.defaultRoot || 'C:/Users/you/Documents/cafresohq/hq-state/vault'}
            {...NO_MANGLE_PROPS}
            value={draftRoot} onChange={e=>setDraftRoot(e.target.value)}/>
          <span className="hint">absolute path to a Markdown folder; the default lives inside CafresoHQ under <code>hq-state/vault</code></span>
        </div>
        <div className="row-knob">
          <div>
            <div className="lbl">Status</div>
            <div className="sub">
              {status.fsExists
                ? `✓ ${files?.length ?? '…'} file${files?.length === 1 ? '' : 's'} indexed`
                : (draftRoot ? `path not yet saved` : 'not configured')}
              {msg && <span style={{marginLeft:8, color: msg.ok ? '#4a8c4a' : 'var(--error)'}}>{msg.text}</span>}
            </div>
          </div>
          <div style={{display:'flex',gap:6,flexWrap:'wrap',justifyContent:'flex-end'}}>
            <button className="px-btn secondary" style={{fontSize:9}} onClick={useCafresoHQVault} disabled={busy}>{busy ? '...' : 'USE APP LIBRARY'}</button>
            <button className="px-btn secondary" style={{fontSize:9}} onClick={detectObsidianVault} disabled={busy}>{busy ? '...' : 'DETECT OBSIDIAN'}</button>
            <button className="px-btn secondary" style={{fontSize:9}} onClick={saveFs} disabled={busy}>{busy ? '...' : 'SAVE'}</button>
          </div>
        </div>
      </>)}

      {isRest && (<>
        <div className="form-row" style={{marginBottom:8,marginTop:6}}>
          <label>REST URL</label>
          <input placeholder="https://127.0.0.1:27124"
            {...NO_MANGLE_PROPS}
            value={draftUrl} onChange={e=>setDraftUrl(e.target.value)}/>
          <span className="hint">optional Obsidian Local REST API endpoint (HTTPS, self-signed cert OK via proxy)</span>
        </div>
        <div className="form-row" style={{marginBottom:8}}>
          <label>API KEY</label>
          <input type="password" placeholder={status.restKey ? '•••• (saved — type to replace)' : 'paste from Obsidian → Local REST API settings'}
            {...NO_MANGLE_PROPS}
            value={draftKey} onChange={e=>setDraftKey(e.target.value)}/>
          <span className="hint">optional; stored only on this proxy server (in memory); never logged</span>
        </div>
        <div className="row-knob">
          <div>
            <div className="lbl">Status</div>
            <div className="sub">
              {status.restReachable
                ? `✓ plugin reachable · ${files?.length ?? '…'} file${files?.length === 1 ? '' : 's'} indexed`
                : (status.restDetail ? `✕ ${status.restDetail}` : 'not yet tested')}
              {msg && <span style={{marginLeft:8, color: msg.ok ? '#4a8c4a' : 'var(--error)'}}>{msg.text}</span>}
            </div>
          </div>
          <button className="px-btn secondary" onClick={saveRest} disabled={busy}>{busy ? '…' : 'SAVE'}</button>
        </div>
        <div className="hint" style={{marginTop:8}}>
          Obsidian REST is optional. It unlocks plugin-mediated file access and open-in-Obsidian.
          Install the <em>Local REST API</em> community plugin in Obsidian, copy its API key, and paste above.
        </div>
      </>)}

      <div className="hint" style={{marginTop:8,fontSize:11}}>
        Agents whose role includes the <strong>Library</strong> tool can search/read/append/create Markdown notes
        {isOci ? ' from this office’s fleet storage' : ' from the local directory'}.
        {/* The tip named two backends' env vars and the office runs on
            three; on a fleet container it was a list of settings that do
            nothing here. */}
        {isOci
          ? <> Tip: <code>CAFRESOHQ_VAULT_BACKEND=oci</code> with <code>OCI_VAULT_NAMESPACE</code> / <code>OCI_VAULT_BUCKET</code> selects fleet storage when the office starts.</>
          : <> Tip: pass <code>CAFRESOHQ_VAULT</code> to override the app Library, or <code>CAFRESOHQ_OBSIDIAN_URL</code> / <code>CAFRESOHQ_OBSIDIAN_KEY</code> for optional Obsidian REST.</>}
      </div>
    </div>
  );
}

/* ── Media generation (Settings -> Media) ────────────────────────────────
   GENERATE_IMAGE/GENERATE_VIDEO are real, tested tools (exporters.py
   _generate_image/_generate_video: 5 image providers, 4 video providers,
   clean structured errors on every branch) gated in hq-runtime.jsx's
   toolsForAgent purely on `s.imageProvider`/`s.videoProvider` being truthy
   — and until this tab, NOTHING anywhere ever wrote those two settings
   keys. See docs/OFFICE_AS_INTERFACE.md, "GENERATE_IMAGE/GENERATE_VIDEO
   are fully built and completely unreachable" (2026-08-12).

   Cloud keys reuse the SAME encrypted vault as terminal sessions
   (CafresoHQClient.setAgentKey/getAgentKey, claude-client.jsx) —
   generateImage/generateVideo already call getAgentKey('openai'|'google'
   |'fal'), so a shared provider (e.g. fal for both image and video) only
   asks for a key once. Local providers (a1111, comfyui) take a base URL
   instead, in plain settings — no secret involved, same shape as the
   LM Studio/Ollama URL fields above. */
const IMAGE_PROVIDERS = [
  { id: 'openai',  label: 'OpenAI (GPT Image)',        kind: 'key', keyId: 'openai',
    modelPh: 'gpt-image-2.6-flare' },
  { id: 'google',  label: 'Google (Gemini/Imagen)',  kind: 'key', keyId: 'google',
    modelPh: 'gemini-nano-banana-2.1' },
  { id: 'fal',     label: 'fal.ai',                  kind: 'key', keyId: 'fal',
    modelPh: 'fal-ai/flux/schnell' },
  { id: 'a1111',   label: 'Automatic1111 (local)',   kind: 'url', urlField: 'a1111Url',
    ph: 'http://127.0.0.1:7860', modelPh: '(server default)' },
  { id: 'comfyui', label: 'ComfyUI (local)',         kind: 'url', urlField: 'comfyUrl',
    ph: 'http://127.0.0.1:8188', modelPh: '(server default)' },
];
const VIDEO_PROVIDERS = [
  { id: 'fal',     label: 'fal.ai',                          kind: 'key', keyId: 'fal',
    modelPh: 'fal-ai/bytedance/seedance/v1/lite/text-to-video' },
  { id: 'openai',  label: 'OpenAI (Sora — gated, returns an error)', kind: 'key', keyId: 'openai',
    modelPh: '—' },
  { id: 'google',  label: 'Google (Veo — not wired, returns an error)', kind: 'key', keyId: 'google',
    modelPh: '—' },
  { id: 'comfyui', label: 'ComfyUI (local, needs a workflow)', kind: 'url', urlField: 'comfyUrl',
    ph: 'http://127.0.0.1:8188', modelPh: '(provider-specific — required)' },
];
const MEDIA_KEY_META = {
  openai: { label: 'OpenAI', ph: 'sk-…',
    link: 'https://platform.openai.com/api-keys', linkText: 'platform.openai.com/api-keys' },
  google: { label: 'Google', ph: 'AIza…',
    link: 'https://aistudio.google.com/apikey', linkText: 'aistudio.google.com/apikey' },
  fal:    { label: 'fal.ai', ph: 'key_id:key_secret',
    link: 'https://fal.ai/dashboard/keys', linkText: 'fal.ai/dashboard/keys' },
};

/* Write-only key field: the vault never hands the plaintext back to a
   caller that isn't about to use it immediately, so this row can only show
   "saved" / "not set", never the value itself. Mirrors VaultTab's REST API
   KEY field (same never-redisplay rule), but backed by setAgentKey/
   getAgentKey instead of vaultConfigure. */
function MediaKeyRow({ keyId }) {
  const meta = MEDIA_KEY_META[keyId];
  const [has, setHas] = useStateM(() => CafresoHQClient.hasAgentKey(keyId));
  const [busy, setBusy] = useStateM(false);
  const [msg, setMsg] = useStateM('');

  // hasAgentKey() is synchronous against local-device presence only; chain
  // keychain hydration finishes async shortly after module load, so confirm
  // with the real (awaited) getter once mounted rather than trusting the
  // synchronous snapshot forever.
  useEffectM(() => {
    let live = true;
    CafresoHQClient.getAgentKey(keyId).then(v => { if (live) setHas(!!v); }).catch(() => {});
    return () => { live = false; };
  }, [keyId]);

  const save = async (e) => {
    const val = e.target.value.trim();
    if (!val) return;
    e.target.value = '';
    setBusy(true); setMsg('');
    try {
      await CafresoHQClient.setAgentKey(keyId, val);
      setHas(true);
      setMsg('✓ saved');
    } catch (err) { setMsg(err.message || 'save failed'); }
    setBusy(false);
  };

  return (
    <div className="form-row" style={{ marginBottom: 8 }}>
      <label>{meta.label} KEY</label>
      <input type="password" placeholder={has ? '•••• (saved — type to replace)' : meta.ph}
        {...NO_MANGLE_PROPS} disabled={busy} onBlur={save} />
      <span className="hint">
        {msg || <>get one at{' '}
          <a href={meta.link} target="_blank" rel="noopener noreferrer"
             style={{ color: 'var(--accent-rose, #c45)', textDecoration: 'underline' }}>
            {meta.linkText}
          </a></>}
        {' '}· shared with any other media provider that uses the same key
      </span>
    </div>
  );
}

export function MediaTab() {
  const [s, update] = useSettingsStore();
  const imgMeta = IMAGE_PROVIDERS.find(p => p.id === s.imageProvider);
  const vidMeta = VIDEO_PROVIDERS.find(p => p.id === s.videoProvider);
  // One row per distinct key provider actually in play, so a shared
  // provider (e.g. fal for both image and video) asks for a key once.
  const keyIds = [...new Set([imgMeta, vidMeta].filter(p => p && p.kind === 'key').map(p => p.keyId))];

  return (
    <div className="control-board">
      <div className="cb-panel">
        <h4>IMAGE GENERATION</h4>
        {/* Was: "Coworkers get the GENERATE_IMAGE tool once a provider is set here". */}
        <div className="sub" style={{ lineHeight: 1.6, marginBottom: 8 }}>
          Two things have to be on before a coworker can make images: an image
          provider here, and their <strong>Image Gen</strong> box, on their own
          card in Settings → Agents. Leaving this off keeps image making out of
          the whole office's reach.
        </div>
        <div className="form-row" style={{ marginBottom: 8 }}>
          <label>IMAGE PROVIDER</label>
          <select value={s.imageProvider || ''} onChange={e => update({ imageProvider: e.target.value })}>
            <option value="">— off —</option>
            {IMAGE_PROVIDERS.map(p => <option key={p.id} value={p.id}>{p.label}</option>)}
          </select>
        </div>
        {imgMeta && (
          <div className="form-row" style={{ marginBottom: imgMeta.kind === 'url' ? 8 : 0 }}>
            <label>MODEL</label>
            <input placeholder={imgMeta.modelPh} value={s.imageModel || ''}
              onChange={e => update({ imageModel: e.target.value })} />
            <span className="hint">blank uses your office's default model for this provider</span>
          </div>
        )}
        {imgMeta && imgMeta.kind === 'url' && (
          <div className="form-row">
            <label>BASE URL</label>
            <input placeholder={imgMeta.ph} value={s[imgMeta.urlField] || ''}
              {...NO_MANGLE_PROPS}
              onChange={e => update({ [imgMeta.urlField]: normalizeUrlScheme(e.target.value) })} />
            <span className="hint">where your local {imgMeta.label.split(' ')[0]} server listens</span>
          </div>
        )}
      </div>

      <div className="cb-panel">
        <h4>VIDEO GENERATION</h4>
        <div className="sub" style={{ lineHeight: 1.6, marginBottom: 8 }}>
          fal.ai is the only provider that can succeed on just an API key today —
          OpenAI's Sora and Google's Veo APIs are still gated, so those branches
          return a clean error instead of a video.
        </div>
        <div className="form-row" style={{ marginBottom: 8 }}>
          {/* Same claim as image: the Image Gen box is the one door for both
              kinds of media, because there is no 'video' id in
              TOOLS_CATALOG to give video a box of its own. */}
          <label>VIDEO PROVIDER</label>
          <select value={s.videoProvider || ''} onChange={e => update({ videoProvider: e.target.value })}>
            <option value="">— off —</option>
            {VIDEO_PROVIDERS.map(p => <option key={p.id} value={p.id}>{p.label}</option>)}
          </select>
        </div>
        {vidMeta && (
          <div className="form-row" style={{ marginBottom: vidMeta.kind === 'url' ? 8 : 0 }}>
            <label>MODEL</label>
            <input placeholder={vidMeta.modelPh} value={s.videoModel || ''}
              onChange={e => update({ videoModel: e.target.value })} />
            <span className="hint">blank uses your office's default model for this provider</span>
          </div>
        )}
        {vidMeta && vidMeta.kind === 'url' && (
          <div className="form-row">
            <label>BASE URL</label>
            <input placeholder={vidMeta.ph} value={s[vidMeta.urlField] || ''}
              {...NO_MANGLE_PROPS}
              onChange={e => update({ [vidMeta.urlField]: normalizeUrlScheme(e.target.value) })} />
            <span className="hint">ComfyUI video needs a workflow JSON supplied per-call; this only sets where to reach it</span>
          </div>
        )}
      </div>

      {keyIds.length > 0 && (
        <div className="cb-panel">
          <h4>PROVIDER KEYS</h4>
          <div className="sub" style={{ lineHeight: 1.6, marginBottom: 8 }}>
            Stored in this browser's encrypted key vault — the same one used for
            terminal sessions. Never sent anywhere but the provider's own API.
          </div>
          {keyIds.map(id => <MediaKeyRow key={id} keyId={id} />)}
        </div>
      )}

      {!imgMeta && !vidMeta && (
        <div className="cb-panel">
          <div className="muted">Pick an image or video provider above to give coworkers the media-generation tool.</div>
        </div>
      )}
    </div>
  );
}

/* BROWSER-SIDE BRAINS */
export function BrowserKeysTab() {
  const [s, update] = useSettingsStore();
  const C = CafresoHQClient;
  /* These two keys live in the settings store because that is what the
     brains read (hasUsableKey, streamAnthropic, streamGemini). A key typed
     here was briefly routed to the agent keychain instead, which nothing on
     the chat path reads — so carry any key that landed there back over once. */
  useEffectM(() => {
    let live = true;
    ['anthropic', 'google'].forEach(async (id) => {
      const field = id + 'Key';
      if (C.getSettings()[field]) return;
      const v = await C.getAgentKey(id).catch(() => '');
      if (live && v) update({ [field]: v });
    });
    return () => { live = false; };
  }, []);

  const rows = [
    { id: 'anthropic', h: '🧠 ANTHROPIC (CLAUDE API)', ph: 'sk-ant-…',
      keyField: 'anthropicKey', modelField: 'anthropicModel',
      models: C.ANTHROPIC_MODELS,
      where: 'console.anthropic.com/settings/keys',
      link: 'https://console.anthropic.com/settings/keys' },
    { id: 'google', h: '🧠 GOOGLE (GEMINI API)', ph: 'AIza…',
      keyField: 'googleKey', modelField: 'googleModel',
      models: C.GEMINI_MODELS,
      where: 'aistudio.google.com/apikey',
      link: 'https://aistudio.google.com/apikey' },
  ];
  return (
    <>
      {rows.map(r => (
        <div className="cb-panel" key={r.id}>
          <h4>{r.h}</h4>
          <div className="form-row" style={{ marginBottom: 8 }}>
            <label>API KEY</label>
            <input type="password" placeholder={r.ph} value={s[r.keyField] || ''}
              {...NO_MANGLE_PROPS}
              onChange={e => update({ [r.keyField]: e.target.value })} />
            {/* Where to get one, the same way SELF_HOST_PROVIDERS does it in
                the CLOUD KEYS panel — a boss who has got this far because a
                hire warning sent them here does not necessarily have a key
                yet, and "add it in Settings" is only half an instruction. */}
            <span className="hint">
              stays in this browser · get one at{' '}
              <a href={r.link} target="_blank" rel="noreferrer">{r.where}</a>
            </span>
          </div>
          <div className="form-row">
            <label>DEFAULT MODEL</label>
            <select value={s[r.modelField] || ''}
                    onChange={e => update({ [r.modelField]: e.target.value })}>
              {r.models.map(m => <option key={m} value={m}>{m}</option>)}
            </select>
            {/* A coworker pinned to `anthropic:claude-opus-…` carries its model in the id and
               never consults this. */}
            <span className="hint">for coworkers pinned to this provider without a model in their brain id</span>
          </div>
        </div>
      ))}
    </>
  );
}

/* Self-sufficient, the same shape MediaTab and VaultTab already have: it
   reads the settings store itself instead of taking `s`/`update` from a
   parent. That prop pair was the reason this panel could only live inside
   the one component in this file that holds the store — the component
   nothing mounts. Settings → Connections has no such store to hand down,
   and a snapshot passed as a prop would toggle the switch without ever
   re-rendering it. */
export function BraveTab() {
  const [s, update] = useSettingsStore();
  const [probing, setProbing] = useStateM(false);
  const [result, setResult] = useStateM(null);
  const [keyHas, setKeyHas] = useStateM(() => CafresoHQClient.hasAgentKey('brave'));
  
  useEffectM(() => {
    let live = true;
    CafresoHQClient.getAgentKey('brave').then(v => { if (live) setKeyHas(!!v); }).catch(() => {});
    return () => { live = false; };
  }, []);

  const save = async (e) => {
    const val = e.target.value.trim();
    if (!val) return;
    e.target.value = '';
    await CafresoHQClient.setAgentKey('brave', val);
    await CafresoHQClient.officeSearchKey(val);
    setKeyHas(true);
  };
  
  const test = async () => {
    setProbing(true); setResult(null);
    try { setResult(await CafresoHQClient.braveProbe()); }
    catch (e) { setResult({ ok:false, detail: e.message }); }
    setProbing(false);
  };
  return (
    <div className="cb-panel">
      <h4>🔍 BRAVE WEB SEARCH</h4>
      <div className="row-knob">
        <div><div className="lbl">Enable web search tool</div><div className="sub">agents with the WEB tool can call <code>[SEARCH: query]</code></div></div>
        <div className={`pxswitch ${s.braveEnabled?'on':''}`} onClick={()=>update({braveEnabled: !s.braveEnabled})}><div className="nub"/></div>
      </div>
      <div className="form-row" style={{marginBottom:8}}>
        <label>API KEY</label>
        <input type="password" placeholder={keyHas ? 'BSA-… (saved)' : 'BSA-…'}
          {...NO_MANGLE_PROPS}
          onBlur={save} />
        <span className="hint">kept in this browser and by this office, so jobs on Home can search while no window is open</span>
      </div>
      <div className="row-knob">
        <div>
          <div className="lbl">Connection test</div>
          <div className="sub">
            {probing ? 'probing…' : result ? (result.ok ? `✓ ${result.detail}` : `✕ ${result.detail}`) : 'verifies key works'}
          </div>
        </div>
        <button className="px-btn secondary" onClick={test} disabled={probing || !keyHas}>
          {probing ? '…' : 'TEST'}
        </button>
      </div>
    </div>
  );
}

