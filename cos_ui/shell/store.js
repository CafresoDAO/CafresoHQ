/* What the desktop remembers on this computer between visits: window places,
   the theme, recent commands. Nothing here leaves the browser. */
export const stored = (k, d) => { try { const v = localStorage.getItem('cos.' + k); return v === null ? d : JSON.parse(v); } catch { return d; } };
export const store = (k, v) => { try { localStorage.setItem('cos.' + k, JSON.stringify(v)); } catch { /* a private window keeps nothing */ } };
