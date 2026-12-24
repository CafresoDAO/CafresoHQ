#!/usr/bin/env python3
"""Daylight's colours can be read, with the lights on and with the lights down.

Reads cos_ui/design/tokens.css itself (nothing is copied here), works out the
WCAG contrast of every pair the building blocks put together, in both themes.

What must hold:
  · text on its background is at least 4.5 to 1
  · large text, the edges of controls, focus rings and state marks are at
    least 3 to 1
  · every token the light theme names as a colour is also set for the dark
  · no token that existed in the first version has gone missing

Run: python3 scripts/test_the_new_desktop_colours_can_be_read.py [-v]
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKENS = os.path.join(ROOT, 'cos_ui', 'design', 'tokens.css')
VERBOSE = '-v' in sys.argv
FAILS = []


def check(name, cond):
    if VERBOSE or not cond:
        print(('  ok   ' if cond else '  FAIL ') + name)
    if not cond:
        FAILS.append(name)


def blocks(css):
    """{'light': {name: value}, 'dark': {...}} from the two theme blocks."""
    css = re.sub(r'/\*.*?\*/', '', css, flags=re.S)
    out = {'light': {}, 'dark': {}}
    for m in re.finditer(r'([^{}]+)\{([^{}]*)\}', css):
        sel, body = m.group(1).strip(), m.group(2)
        if '@media' in sel or 'reduce' in sel:
            continue
        theme = 'dark' if 'dark' in sel else 'light' if (':root' in sel or 'light' in sel) else None
        if theme is None:
            continue
        for name, value in re.findall(r'(--[a-z0-9-]+)\s*:\s*([^;]+);', body):
            out[theme][name] = value.strip()
    return out


def resolve(tokens, name, depth=0):
    value = tokens.get(name, '')
    m = re.fullmatch(r'var\((--[a-z0-9-]+)\)', value)
    if m and depth < 8:
        return resolve(tokens, m.group(1), depth + 1)
    return value


def rgb(hex_):
    h = hex_.lstrip('#')
    if len(h) == 3:
        h = ''.join(c * 2 for c in h)
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def luminance(hex_):
    def lin(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in rgb(hex_))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


STATES = ('working', 'asks', 'stopped', 'quiet', 'chain')
SURFACES = ('paper', 'paper-2', 'paper-3')
SOFTS = tuple(s + '-soft' for s in STATES) + ('accent-soft',)

# (what is drawn, what it is drawn on, the least it may be, why)
PAIRS = []
for surface in SURFACES:
    for ink in ('ink', 'ink-2', 'ink-3'):
        PAIRS.append((ink, surface, 4.5, 'text'))
    for tone in STATES + ('accent',):
        PAIRS.append((tone, surface, 4.5, 'coloured text and links'))
        PAIRS.append((tone + '-strong', surface, 3.0, 'state marks, meters and rings'))
    PAIRS.append(('line-3', surface, 3.0, 'the edge of an input or a switch'))
    PAIRS.append(('focus-ring', surface, 3.0, 'the focus ring'))
for soft in SOFTS:
    PAIRS.append(('ink', soft, 4.5, 'text in a banner'))
    PAIRS.append(('ink-2', soft, 4.5, 'second line in a banner'))
    PAIRS.append((soft[:-5], soft, 4.5, 'the words in a pill'))
PAIRS.append(('ink-3', 'quiet-soft', 4.5, 'a hint on a quiet patch'))
for tone in STATES:
    PAIRS.append((tone + '-ink', tone + '-strong', 4.5, 'words on a solid state colour'))
PAIRS += [
    ('accent-ink', 'accent', 4.5, 'the words on the button to press'),
    ('accent-ink', 'accent-strong', 4.5, 'the same button under the pointer'),
    ('knob', 'line-3', 3.0, 'a switch that is off'),
    ('knob', 'working-strong', 3.0, 'a switch that is on'),
    ('tip-ink', 'tip', 4.5, 'a tooltip'),
    ('add', 'add-soft', 4.5, 'an added line in a diff'),
    ('remove', 'remove-soft', 4.5, 'a removed line in a diff'),
    ('ink', 'add-soft', 4.5, 'the text of an added line'),
    ('ink', 'remove-soft', 4.5, 'the text of a removed line'),
    ('ink', 'code', 4.5, 'code'),
    ('ink-3', 'code', 4.5, 'line numbers beside code'),
]

# Every name the first version of tokens.css had. Other apps use them.
FIRST_VERSION = '''paper paper-2 paper-3 ink ink-2 ink-3 line line-2 accent accent-ink accent-soft
working working-soft asks asks-soft stopped stopped-soft quiet quiet-soft chain chain-soft
font mono t-xs t-sm t-md t-lg t-xl t-2xl t-3xl lh s-1 s-2 s-3 s-4 s-5 s-6 s-7
r-sm r-md r-lg r-xl r-pill shadow-1 shadow-2 shadow-3 focus fast med slow ease
z-window z-dock z-sheet z-bar z-toast dock-h top-h'''.split()

with open(TOKENS, encoding='utf-8') as f:
    themes = blocks(f.read())
light = themes['light']
dark = dict(light, **themes['dark'])

check('tokens.css has a light and a dark theme', len(themes['light']) > 40 and len(themes['dark']) > 15)
for name in FIRST_VERSION:
    check('--%s is still there' % name, '--' + name in light)

HEX = re.compile(r'#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?$')
for name in sorted(light):
    if HEX.match(resolve(light, name)):
        check('--%s has a value for the dark' % name[2:], name in themes['dark'])

worst = {}
for theme_name, tokens in (('light', light), ('dark', dark)):
    for fg, bg, least, why in PAIRS:
        a, b = resolve(tokens, '--' + fg), resolve(tokens, '--' + bg)
        if not (HEX.match(a) and HEX.match(b)):
            check('%s: --%s on --%s are plain colours' % (theme_name, fg, bg), False)
            continue
        ratio = contrast(a, b)
        worst[theme_name] = min(worst.get(theme_name, 99), ratio / least)
        check('%-5s --%s on --%s is %.2f to 1 (needs %.1f for %s)' % (theme_name, fg, bg, ratio, least, why), ratio >= least)

print('%d pairs checked in each theme' % len(PAIRS))
if FAILS:
    print('%d FAILED' % len(FAILS))
    sys.exit(1)
print('all passed')
