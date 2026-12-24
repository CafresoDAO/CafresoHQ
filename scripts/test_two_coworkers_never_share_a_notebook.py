#!/usr/bin/env python3
"""Every coworker has a private notebook of their own, whatever script their name is in.

memoryRoot() turned everything but A-Z, 0-9, _ and - into "_", so a coworker
called さくら and one called たろう were both given Agents/_ and read each other's
private notes. Names with Latin letters keep the folder they have.

Run: python3 scripts/test_two_coworkers_never_share_a_notebook.py
"""
import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
src = (ROOT / 'app' / 'cast.jsx').read_text(encoding='utf-8')
fn = re.search(r'^function memoryRoot\(agent\) \{.*?^\}', src, re.S | re.M).group(0)
names = ['さくら', 'たろう', 'Анна', 'Mia', 'Ann Lee', 'Zoë', '../x', '🤖', '']
out = subprocess.run(['node', '-e', fn + '\nconsole.log(JSON.stringify(%s.map(name => memoryRoot({name}))))'
                      % json.dumps(names)], capture_output=True, text=True, timeout=30, check=True)
got = dict(zip(names, json.loads(out.stdout)))
want = {'さくら': 'Agents/さくら', 'たろう': 'Agents/たろう', 'Анна': 'Agents/Анна', 'Mia': 'Agents/Mia',
        'Ann Lee': 'Agents/Ann_Lee', 'Zoë': 'Agents/Zo_', '../x': 'Agents/_x', '🤖': 'Agents/_', '': 'Agents/agent'}
bad = {n: got[n] for n in names if got[n] != want[n]}
print('%d FAILED: %s' % (len(bad), bad) if bad else 'all passed')
sys.exit(1 if bad else 0)
