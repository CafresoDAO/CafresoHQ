#!/usr/bin/env python3
"""The Library graph's brain layout, activity pulses and replay.

Anthony, 2026-12-01: "Build the brain lobes layout with activity pulses. This will be a great way
to see how Claude's CafresoHQ builds and thinks over time."

1. Every note has a lobe, decided by its folder, then its type; the same Library always draws
   the same brain.
2. The view can switch between the links map and the brain, and remembers the choice.
3. A note the office just touched pulses; one touched in the last day keeps a ring.
4. Replay fills the Library in, oldest edit first, and says honestly what it is.
5. Reduced motion: no glide, no travelling ring, no replay animation.

Source checks, plus the lobe rules run for real under node.
"""
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
ENGINE = (ROOT / 'graph-engine.js').read_text(encoding='utf-8')
SHAPE = (ROOT / 'graph-brain.js').read_text(encoding='utf-8')
VIEW = (ROOT / 'views' / 'graph.jsx').read_text(encoding='utf-8')
FAILS = []


def check(name, ok, detail=''):
    print(('  ok   ' if ok else '  FAIL ') + name + (('  [%s]' % detail) if detail and not ok else ''))
    if not ok:
        FAILS.append(name)


def lobes_of(cases):
    """Runs the engine's own lobeOf on [id, type, isBinary] cases."""
    start = ENGINE.index('const LOBE_WORDS = [')
    end = ENGINE.index('const PULSE_MS')
    js = ENGINE[start:end] + '\nconsole.log(JSON.stringify(%s.map(([id, type, bin]) => lobeOf(id, type, bin ? { isBinary: true } : null))));' % json.dumps(cases)
    return json.loads(subprocess.run(['node', '-e', js], capture_output=True, text=True, check=True).stdout)


def main():
    print('The Library graph as a brain')
    cases = [
        ['Plans/Backlog.md', 'note', False, 'frontal'],
        ['Ops/Autopilot log.md', 'note', False, 'parietal'],
        ['Research/ckbat supply.md', 'note', False, 'occipital'],
        ['Reports/agent-board trust check.md', 'note', False, 'temporal'],
        ['Plans/Design reviews/cycles-calc kit v1.md', 'note', False, 'cerebellum'],   # the deepest folder wins
        ['Plans/Customer orders/h2cnvdyq ckuni-tracker.md', 'note', False, 'parietal'],
        ['Plans/Copy/ckbat-flow.md', 'note', False, 'cerebellum'],
        ['loose note.md', 'note', False, 'temporal'],                                  # says nothing: memory
        ['loose decision.md', 'decision', False, 'frontal'],                           # then the type
        ['Somewhere/task 12.md', 'task', False, 'parietal'],
        ['Somewhere/picture.png', 'note', True, 'cerebellum'],
        ['PLANS/Shouting.md', 'note', False, 'frontal'],
    ]
    got = lobes_of([c[:3] for c in cases])
    for c, g in zip(cases, got):
        check('%s goes to %s' % (c[0], c[3]), g == c[3], g)

    check('five lobes, each with a name and what it does',
          all(("id: '%s'" % i) in ENGINE for i in ('frontal', 'parietal', 'occipital', 'temporal', 'cerebellum'))
          and all(("hint: '%s'" % h) in ENGINE for h in ('deciding', 'doing', 'taking in', 'remembering', 'making')))
    check('a note is placed by rule, so the brain never reshuffles (test_the_library_brain_has_a_shape.py)',
          'return placeNotes(' in ENGINE and 'Math.random(' not in SHAPE
          and 'Math.random' not in ENGINE[ENGINE.index('_brainPositions() {'):ENGINE.index('_place(positions) {')])
    check('the brain opens already in place, like the links map',
          "if (this.layout === 'brain') { this._mode = 'static'; this._place(this._brainPositions()); }" in ENGINE)
    check('dots take their lobe colour in a form the renderer can read',
          'hslToRgb(l.hue' in ENGINE and 'const color = `rgb(${Math.round(r)}' in ENGINE)
    check('the lobes are drawn under the links, and on the first frame',
          "createCanvasContext('lobes', { beforeLayer: 'edges'" in ENGINE and 'this.renderer.resize(true);' in ENGINE
          and "this.renderer.on('afterRender', () => { this._drawLobes(); this._drawPulses(); });" in ENGINE)

    check('the view has a Brain switch and remembers it',
          "persisted.layout === 'links' ? 'links' : 'brain'" in VIEW and "source, scope, layout });" in VIEW
          and "e.setLayout(source === 'links' && layout === 'brain' ? 'brain' : 'links')" in VIEW)
    check('the Library opens as a brain, once for everyone, then keeps their choice',
          "if (!persisted.brainFirst) { persisted.brainFirst = true; persisted.layout = 'brain'; }" in VIEW
          and "...persisted, colorMode" in VIEW)
    check('...only for notes, never for the concept map',
          "const brain = sourceRef.current === 'links' && layoutRef.current === 'brain';" in VIEW)
    check('leaving the brain never hands the links map brain coordinates',
          "keptPositions() { return this.layout === 'brain' ? (this._linksPositions || null) : this.positions(); }" in ENGINE
          and 'eng.keptPositions()' in VIEW)
    check('the camera only goes back to the layout it was looking at',
          "kept.layout === (brain ? 'brain' : 'links') ? kept.camera : null" in VIEW)

    check('a note that is new or newer since the last load pulses',
          'before[n.id] === undefined || (n.mtime || 0) > before[n.id]' in VIEW and 'eng.pulse(touched)' in VIEW)
    check('...but the first load, and a bulk change, do not light up the whole map',
          'if (before && (' in VIEW and 'touched.length <= 60' in VIEW)
    check('a note touched in the last day keeps a ring',
          'const RECENT_MS = 24 * 3600 * 1000;' in ENGINE and '<= RECENT_MS)' in ENGINE)

    check('replay fills in by last edit and says so', 'oldest edit\n     first", not a recording' in ENGINE
          and "'Replay: watch the Library fill in, oldest edit first'" in VIEW)
    check('replay hides what has not appeared yet and always ends with everything shown',
          'if (this._replay && !(d._mtime && d._mtime <= this._replay.cut)) return false;' in ENGINE
          and 'this._replay = null; this._replayRaf = 0; this._fibres = null; this._refreshReducers();' in ENGINE)
    check('replay can be stopped', 'stopReplay()' in ENGINE and 'e.stopReplay()' in VIEW)

    check('reduced motion: the layouts swap without a glide',
          'if (this._reduced) { this._place(to); this._releaseFrame(); this.fit(); return; }' in ENGINE)
    check('...the ring does not travel', 'const k = this._reduced ? 0.45 :' in ENGINE)
    check('...and replay jumps to the end', "if (this._reduced) { this._emit('replay', { at: times[total - 1][0], done: true" in ENGINE)

    print()
    print(('%d FAILED: %s' % (len(FAILS), FAILS)) if FAILS else 'brain graph: all checks passed')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
