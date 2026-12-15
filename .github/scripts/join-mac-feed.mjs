// Joins the latest-mac.yml files written by separate Mac build jobs (one per
// arch) into one update feed, so electron-updater on either arch finds its
// own .zip. Keeps the first file's top-level fields and adds every other
// file's entries under "files:". electron-builder writes this format itself;
// no YAML library is needed for it.
//
//   node join-mac-feed.mjs arm64/latest-mac.yml x64/latest-mac.yml > latest-mac.yml
import { readFileSync } from 'node:fs';

function split(text) {
  const lines = text.replace(/\r\n/g, '\n').trimEnd().split('\n');
  const start = lines.indexOf('files:');
  if (start < 0) throw new Error('no "files:" key');
  let end = start + 1;
  while (end < lines.length && /^\s/.test(lines[end])) end++;
  return { head: lines.slice(0, start + 1), files: lines.slice(start + 1, end), tail: lines.slice(end) };
}

const paths = process.argv.slice(2);
if (paths.length < 1) {
  console.error('usage: join-mac-feed.mjs feed.yml [feed.yml ...]');
  process.exit(2);
}
const parts = paths.map((p) => split(readFileSync(p, 'utf8')));
const version = (t) => (t.head.find((l) => l.startsWith('version:')) || '').trim();
for (const p of parts.slice(1)) {
  if (version(p) !== version(parts[0])) {
    console.error(`version mismatch: ${version(parts[0])} vs ${version(p)}`);
    process.exit(1);
  }
}
const seen = new Set();
const files = [];
for (const p of parts) {
  // Group "  - url: …" entries with their indented fields, drop repeats.
  let cur = null;
  for (const line of p.files) {
    if (/^\s*- /.test(line)) { cur = [line]; files.push(cur); }
    else if (cur) cur.push(line);
  }
}
const out = files.filter((f) => !seen.has(f[0]) && seen.add(f[0])).flat();
process.stdout.write([...parts[0].head, ...out, ...parts[0].tail].join('\n') + '\n');
