#!/usr/bin/env python3
"""A coworker hired from the front desk on LM Studio is saved as `local-model`,
which LM Studio answers with whatever is in memory. The office sends the model
picked in Settings instead, or the one the office was set up with.

Run: python3 scripts/test_a_ready_made_coworker_uses_the_chosen_local_model.py
"""
import json
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
CLIENT = (ROOT / 'claude-client.jsx').read_text('utf-8')


def main():
    if not shutil.which('node'):
        print('  skip  needs node')
        return 0
    start = CLIENT.index('function lmStudioModel(')
    source = CLIENT[start:CLIENT.index('\nfunction streamOllama', start)]
    p = subprocess.run(['node', '-e', '''
const make = (picked, brain) => new Function('_settings', '_managedBrain', 'sharedBrainDirect', '_proxied', 'streamOpenAICompat',
  SRC + '; return m => streamLMStudio({ model: m }).model;')({ lmstudioModel: picked, lmstudioUrl: '' }, brain,
  () => !!(brain && brain.via === 'direct'), u => u, o => o);
const gpu = { model: 'google/gemma', via: 'direct' };
console.log(JSON.stringify([make('', gpu)('local-model'), make('mine/own', gpu)('local-model'),
  make('', gpu)('other/named'), make('', null)('local-model'), make('', { model: 'x', via: 'hermes' })('local-model')]));
'''.replace('SRC', json.dumps(source))], capture_output=True, text=True, timeout=60)
    if p.returncode:
        print(p.stderr[-800:])
        return 1
    want = ['google/gemma', 'mine/own', 'other/named', 'local-model', 'local-model']
    fails = 0
    for label, got, right in zip(('the model the office was set up with', 'one picked in Settings goes first',
                                  'a coworker on a named model keeps it', 'nothing chosen: LM Studio decides, as before',
                                  'a gateway in front: also as before'), json.loads(p.stdout), want):
        fails += got != right
        print(f'  {"ok  " if got == right else "FAIL"}  {label}' + ('' if got == right else f': {got}'))
    print('\nall passed' if not fails else f'\n{fails} FAILED')
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
