"""Whole notes a coworker writes for itself, a project or the team.

A fact is a line. What a coworker worked out over a job rarely fits one: how
the build runs, why a price was chosen, what was tried and did not work. That
is a note: a title, as much text as it takes, and [[links]] to other notes.

Notes are plain Markdown in the Library, beside the facts:

    Agents/<Name>/notes/pages/<title>.md
    Projects/<Project>/notes/pages/<title>.md
    Team/notes/pages/<title>.md

Who wrote one, in which job, and how to put it back is kept by cos/kit_facts.py,
which treats a note written this way as one thing instead of a pile of facts.
"""
import re
import time

from . import kit_files as files
from .kit_facts import PAGES, is_page, page_title
from .kit_files import Refused

NOTES_MAX = 12                  # notes taken from one answer
TITLE_MAX = 90
LINK = re.compile(r'\[\[([^\]\n|#]{1,200})(?:#[^\]\n|]*)?(?:\|[^\]\n]*)?\]\]')
# A note in an answer, for an AI that has no tools: it opens and closes on lines of its own.
BLOCK = re.compile(r'(?ms)^[ \t>*#-]*Note( for everyone)?:[ \t*]*(\S[^\n]*)\n(.*?)^[ \t>*#-]*End of note[ \t.*]*$')


def path_of(title):
    name = files.topic_name(title)
    if not name:
        raise Refused('The note needs a title.')
    return PAGES + name + '.md'


def links_in(text):
    """The titles a note links to, code left out."""
    plain = re.sub(r'(?s)```.*?(?:```|$)|`[^`\n]*`', ' ', text)
    out = []
    for m in LINK.finditer(plain):
        t = ' '.join(m.group(1).split())
        if t and t not in out:
            out.append(t)
    return out[:200]


def check(title, text):
    """-> (title, text) as they will be kept, or Refused."""
    title = ' '.join(files.clean(title, 400, 'The title').strip('#* ').split())[:TITLE_MAX]
    body = files.clean(text, files.NOTE_MAX - 200, 'The note')
    body = re.sub(r'\A#\s+[^\n]*\n+', '', body) if page_title('', body).lower() == title.lower() else body
    path_of(title)
    return title, body


def write(memory, scope, title, text, add=False):
    """Save a note. One with this title is replaced, or added to with
    add=True. -> (path inside the scope's folder, sentence)"""
    title, body = check(title, text)
    rel = path_of(title)
    full = scope.folder + '/' + rel
    old = (memory.lib.read(full) or '').strip()
    if old and body in old:
        return rel, 'That was already in the note.'
    new = '%s\n\n## %s\n\n%s' % (old, time.strftime('%Y-%m-%d'), body) if old and add else '# %s\n\n%s' % (title, body)
    if len(new) > files.NOTE_MAX:
        raise Refused('That note is full. Start another one and link the two.')
    memory.lib.write(full, new + '\n')
    return rel, ('Added to the note %s.' if old and add else 'The note %s is rewritten.' if old else 'Saved the note %s.') % title


def find(memory, scopes, title):
    """(scope, path, text) of the note with this title, looking in each memory in turn."""
    want = files.topic_name(re.sub(r'(?i)\.md$', '', str(title or '').replace('\\', '/').rsplit('/', 1)[-1]))
    if not want:
        return None
    for scope in scopes:
        for n in memory.notes(scope):
            if n['path'] != files.BEFORE and files.topic_name(n['path'].rsplit('/', 1)[-1][:-3]) == want:
                text = memory.lib.read(scope.folder + '/' + n['path'])
                if text is not None:
                    return scope, n['path'], text
    return None


def in_answer(said):
    """The notes in an answer, and the answer without them:
    ([(for everyone, title, text)], the rest)"""
    said = str(said or '')
    out = [(bool(m.group(1)), m.group(2).strip().strip('*').strip(), m.group(3)) for m in BLOCK.finditer(said)]
    return out[:NOTES_MAX], BLOCK.sub('', said)


__all__ = ['write', 'check', 'find', 'in_answer', 'links_in', 'is_page', 'path_of', 'NOTES_MAX']
