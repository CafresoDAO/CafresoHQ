/* The attention queue.

   Pure helpers behind "N need you". Import-free so scripts/test_attention.py
   runs this file verbatim under node.

   The queue answers ONE question: how many things need the boss? It was
   answering a different one — how many times has something been reported — and
   the gap between those is not cosmetic. */

/* Same coworker + same sentence = the same problem recurring. Deliberately
   strict: it keys on the WHOLE text, so "failed 'Draft the brief'" and
   "failed 'Ship the page'" stay separate items — those are two pieces of
   work stuck, not one thing repeated. Only genuinely identical reports
   collapse. */
function attentionKey(entry) {
  if (!entry) return '';
  /* '::' is safe as a separator here — agent ids are short slugs (`a1`,
     `a_tir7pj`), so it cannot collide with a real id and merge two
     coworkers' items. */
  return String(entry.agentId || entry.agentName || '') + '::' + String(entry.text || '');
}

/* Collapse a newest-first list into newest-first groups.

   Each group carries `entry` (the most recent occurrence — the one a Retry
   should act on), `count`, and `ids` (every entry it stands for, so marking
   the group read can mark all of them and the count can't drift). */
function groupAttention(entries) {
  const list = Array.isArray(entries) ? entries : [];
  const byKey = new Map();
  const order = [];
  for (const e of list) {
    if (!e) continue;
    const k = attentionKey(e);
    if (!byKey.has(k)) {
      byKey.set(k, { key: k, entry: e, count: 0, ids: [] });
      order.push(k);
    }
    const g = byKey.get(k);
    g.count += 1;
    if (e.id) g.ids.push(e.id);
  }
  return order.map(k => byKey.get(k));
}

/* An item raised by a coworker who has since been let go is not the boss's
   problem any more. */
function onRoster(entries, agents) {
  const list = Array.isArray(entries) ? entries : [];
  if (!Array.isArray(agents)) return list;
  const ids = new Set();
  const names = new Set();
  for (const a of agents) {
    if (!a) continue;
    if (a.id) ids.add(a.id);
    if (a.name) names.add(String(a.name).toLowerCase());
  }
  return list.filter(e => {
    if (!e) return false;
    if (e.agentId) return ids.has(e.agentId);
    if (e.agentName) return names.has(String(e.agentName).toLowerCase());
    return true;
  });
}

/* How many things need the boss, counting each distinct problem once.
   Pending approvals are always their own item — two stamps waiting are two
   decisions even when they read alike. */
function attentionCount(activity, approvals, agents) {
  const unread = onRoster(activity, agents)
    .filter(e => e && e.priority === 'attention' && e.unread);
  const pending = Array.isArray(approvals) ? approvals.length : 0;
  return groupAttention(unread).length + pending;
}

export { attentionCount, attentionKey, groupAttention, onRoster };
