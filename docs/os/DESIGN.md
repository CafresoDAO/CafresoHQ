# Daylight: how the CafresoHQ desktop looks and feels

Warm paper, dark ink, one orange for the thing to press. Everything on screen is made from the tokens in `cos_ui/design/tokens.css`, the blocks in `cos_ui/design/ui.jsx` and the icons in `cos_ui/design/icons.jsx`. Every one of them is shown, in every state, in the hidden gallery app: open `/cos.html?demo#gallery`. Copy from there.

## Five principles

1. **Colour means state, and nothing else.** Green is working, amber needs your yes, red stopped, violet is on the Internet Computer, grey has nothing to say. Never colour a thing to decorate it. Never let colour say it alone: a state always has its word, a diff line its + or −.
2. **One accent.** Orange is for the one thing we think you came to press. One primary button on a screen.
3. **Say it in a sentence.** A button says what happens. An error says what went wrong and what to do. Nothing says a thing worked unless it did.
4. **Calm until something is alive.** Nothing moves for longer than a blink, unless a coworker is working behind it. Then it breathes.
5. **The same on a phone.** Same blocks, same words. Things you press get bigger; sheets and menus come up from the bottom.

## Tokens

Apps never write a colour, a size or a shadow of their own.

| Group | Tokens | Use |
|---|---|---|
| Paper | `--paper` `--paper-2` `--paper-3` | The desk, then windows and cards, then raised things (menus, inputs). |
| Ink | `--ink` `--ink-2` `--ink-3` | What you read, second lines, hints and times. |
| Lines | `--line` `--line-2` `--line-3` | Hairlines, the edge of a button, the edge of an input or switch (3 to 1). |
| Accent | `--accent` `--accent-strong` `--accent-soft` `--accent-ink` | The thing to press; under the pointer; a tint; words on it. |
| State | `--working` `--asks` `--stopped` `--quiet` `--chain`, each with `-soft`, `-strong`, `-ink` | `--x` is words and icons, on paper or on `--x-soft`. `--x-strong` is a solid mark (dot, ring, meter) with `--x-ink` words on it. |
| Fixed jobs | `--focus-ring` `--tip` `--code` `--add` `--remove` `--knob` `--scrim` | One job each; see the gallery. |
| Type | `--t-xs` 11 · `--t-sm` 12.5 · `--t-md` 14 · `--t-lg` 16 · `--t-xl` 20 · `--t-2xl` 28 · `--t-3xl` 40; `--w-regular` `--w-medium` `--w-bold`; `--lh` `--lh-tight` | Labels, hints, body, lead, titles, big numbers, one big thing. |
| Space | `--s-0` 2 · `--s-1` 4 · `--s-2` 8 · `--s-3` 12 · `--s-4` 16 · `--s-5` 24 · `--s-6` 32 · `--s-7` 48 · `--s-8` 64 | `<Stack gap={3}>` is `--s-3`. |
| Shape | `--r-xs` `--r-sm` `--r-md` `--r-lg` `--r-xl` `--r-pill`; `--h-sm` 28 · `--h-md` 36 · `--h-touch` 44 | Rounder as things get bigger. |
| Height | `--shadow-1` `--shadow-2` `--shadow-3` | Rests on the desk; floats; in front of everything. |
| Motion | `--fast` 120 ms · `--med` 220 ms · `--slow` 420 ms · `--breath` 2.4 s; `--ease` `--ease-out` `--ease-move` | See Motion. |
| Layers | `--z-window` `--z-dock` `--z-sheet` `--z-pop` `--z-bar` `--z-toast` `--z-tip` | Never a number of your own. |

Light is the default; `data-theme="dark"` on `<html>` turns the lights down, and `<Theme mode="dark">` does it for one part of a page. Every text and state pair is checked for WCAG AA in both themes: `python3 scripts/test_the_new_desktop_colours_can_be_read.py`. Run it after any change to a colour.

## Which block when

| You want to | Use |
|---|---|
| Lay out a screen | `Page` (title, one line, actions), then `Stack`, `Row`, `Grow`, `Grid`, `Card`, `Divider` |
| Words | `Title`, `Sub`, `Label` (small capitals above a group), `Hint` |
| Let someone act | `Button` (`primary`, plain, `danger`, `ghost`; `small`, `icon`, `busy`), `IconButton` (always with `label`), `Menu` for what is done less often |
| Guard what cannot be undone | `ConfirmButton` (press twice; `hold` for press and hold). Anything that leaves a room still goes through a door. |
| Say a state | `StatePill state={job.state}`; `Pill` for a state in your own words; `Avatar state=` for a coworker |
| Name a kind of thing | `Tag` (a project, a file type). Not for state. |
| Ask for something | `Field` (label, hint, `error`) around `Input`, `TextArea`, `Select`; `Toggle` for on or off; `Segmented` to choose a setting |
| Change what is shown | `Tabs` (with counts). `Segmented` is for settings, not views. |
| Show things to open | `List` and `Item` |
| Show things to compare | `Table` (sorts, folds into cards on a phone) |
| Show what happened | `Timeline` |
| Show a number | `Stat` (with trend and spark), `Meter` (amber at 80%, red when over), `ProgressRing` |
| Show what a computer wrote | `CodeBlock`, `Diff` (takes what `git diff` prints), `KeyHint` |
| Decide or fill in | `Sheet`. To look closer without losing your place: `Drawer`. |
| Explain a little | `Tooltip`: never the only place something is said |
| Wait | `Loaded load={useLoad(...)}`, `Skeleton` for your own shape, `Spinner` when nobody knows how long |
| Tell | `Banner` (needs attention, `bad`, `good`, `info`), `Empty` with what to do next |

Icons are 24 by 24, a 1.8 stroke in `currentColor`, no fill: `import { Rooms } from '../design/icons.jsx'`. An icon sits beside a word or carries a `title`.

A coworker's face is grown from the name: a small pixel character, a nod to the pixel office, the same on every machine. The ring says how they are: green and breathing is working, amber with a dot needs your yes, red and greyed is stopped.

## The words for states

Always through `StatePill`, so they are the same everywhere.

| State | Word | Colour |
|---|---|---|
| `working` | Working | green, breathing |
| `ready` | Ready | green |
| `asks` | Needs your yes | amber |
| `waiting` | Waiting its turn | grey |
| `paused` · `asleep` · `done` | Paused · Asleep · Done | grey |
| `failed` | Did not work | red |
| `stopped` · `interrupted` | Stopped · Interrupted | red |

Say coworker, room, your AIs, the Internet Computer. No ids, ports, paths to our code or error codes.

## Motion

- `--fast` for what is under the pointer. `--med` for what appears. `--slow` for a whole surface or a meter filling. Nothing else.
- Arrive with `--ease`, leave with `--ease-out`, move with `--ease-move`. Move with `transform` and `opacity` only.
- Only something alive loops: a working coworker's dot and ring breathe on `--breath`. A spinner turns when nobody knows how long.
- With reduced motion the three speeds are zero and the loops stop. The spinner keeps turning, slowly, because it is the only sign of life.

## Phones

- Everything you press is at least 44 px. Small buttons keep their look and get a larger place to hit. The blocks do this; do not undo it.
- Inputs are 16 px so the phone does not zoom. Nothing scrolls sideways: a `Table` folds into cards, code scrolls inside its own box.
- `Sheet`, `Drawer` and `Menu` come up from the bottom, with their buttons under the thumb.
- Design at 360 wide first. `os.phone` is true under 720.

## Do and do not

- Do use `Loaded` and `Empty`; a blank screen is a bug.
- Do keep the keyboard working: every block does already; a `div` with `onClick` does not.
- Do put the primary button last in a row of actions, and the dangerous one first and apart.
- Do not write a hex colour, a pixel size or a `z-index`. Need something? Ask the design owner, or add a class with your app's prefix in a CSS file beside your app, using tokens only.
- Do not use red or green for anything that is not a state. Do not use the accent for a second button.
- Do not show a state with colour only, or an icon with no word.
- Do not animate layout (`width`, `top`); do not make anything bounce.
