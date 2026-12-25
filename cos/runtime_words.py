"""The runtime's sentences: what a person reads about a job (cos/runtime.py).

Everything here turns the office's own records into plain words. No ids, no
ports, no paths to our code, and "coworker" and "AI", never the words the code
uses for them.
"""
import re

# What a step is, said as "<name> is ...". Both the office's own tools and the
# ones a command-line AI brings.
_DOING = {
    'list_files': 'looking through the files', 'Glob': 'looking through the files', 'LS': 'looking through the files',
    'read_file': 'reading %s', 'Read': 'reading %s',
    'search_files': 'searching for %s', 'Grep': 'searching for %s',
    'write_file': 'writing %s', 'Write': 'writing %s',
    'edit_file': 'changing %s', 'Edit': 'changing %s', 'MultiEdit': 'changing %s',
    'run_command': 'running %s', 'Bash': 'running %s', 'room_command': 'running %s in its room',
    'start_linux': 'getting a Linux computer for its room',
    'ask_helpers': 'asking helpers', 'hand_off': 'handing the rest to a colleague',
    'update_plan': 'writing down its plan', 'WebFetch': 'reading a web page', 'WebSearch': 'searching the web',
}
_WANTS = {'run_command': 'run a command', 'write_file': 'write a file', 'edit_file': 'change a file',
          'bring_in': 'bring in another AI'}


def title_of(prompt):
    line = next((l.strip() for l in str(prompt or '').splitlines() if l.strip()), '')
    return (line[:77] + '…') if len(line) > 78 else (line or 'A job')


def short(text, n=140):
    text = ' '.join(str(text or '').split())
    return text if len(text) <= n else text[:n - 1] + '…'


def doing(name, arg=''):
    words = _DOING.get(name)
    if not words:
        return 'working on the next step'
    if '%s' in words:
        return words % (short(arg, 90) or 'something')
    return words


def wants(name, arg=''):
    what = _WANTS.get(name, 'do something that needs your yes')
    return 'wants to %s: %s' % (what, short(arg, 120)) if arg else 'wants to %s' % what


_PLAIN = ((re.compile(r'\bthat brain\b', re.I), 'its AI'), (re.compile(r'\bbrains\b', re.I), 'AIs'),
          (re.compile(r'\bbrain\b', re.I), 'AI'), (re.compile(r'\bagents\b', re.I), 'coworkers'),
          (re.compile(r'\bagent\b', re.I), 'coworker'), (re.compile(r'\bdriver\b', re.I), 'AI'),
          (re.compile(r'\brun_[0-9a-f]{16}\b'), 'that job'), (re.compile(r'\bjob_[0-9a-f]{12}\b'), 'that job'),
          (re.compile(r'\broom_[0-9a-f]{12}\b'), 'that room'),
          (re.compile(r'https?://(127\.0\.0\.1|localhost)(:\d+)?\S*'), 'this computer'))


def plain(text, n=400):
    """A sentence from the old office, in the new office's words."""
    text = ' '.join(str(text or '').split())
    for rx, to in _PLAIN:
        text = rx.sub(to, text)
    if text and text[0].islower():
        text = text[0].upper() + text[1:]
    return short(text, n)


def money_words(amount):
    amount = float(amount or 0)
    return ('$%.4f' if 0 < amount < 0.01 else '$%.2f') % amount


def cost_words(job):
    """What a job cost so far, as far as the office can tell."""
    bill = job.get('billing') or ''
    if bill == 'free':
        return 'Free: it runs on this computer'
    if bill == 'plan':
        return 'Covered by a plan you already pay for'
    cost = float(job.get('cost') or 0)
    if not job.get('cost_known', True):
        return ('About %s so far, and some of it at a price the office does not know' % money_words(cost)) if cost \
            else 'The office does not know the price of this AI'
    return ('About %s' % money_words(cost)) if cost else 'Nothing yet'


def joined(names):
    names = [n for n in names if n]
    if len(names) <= 1:
        return ''.join(names)
    return ', '.join(names[:-1]) + ' and ' + names[-1]


def count(n, one, many=None):
    return '%d %s' % (n, one if n == 1 else (many or one + 's'))
