#!/usr/bin/env python3
"""A Word or PDF file a coworker makes shows bold words, not **bold** words.

The exports used to know headings and one level of bullets. Everything else in
the Markdown was printed as typed: asterisks, backticks, links as [text](url),
and a table as rows of pipes. Nor did any installer carry the libraries that
make these files, so on a member's computer the coworker was told to run pip.

Run: python3 scripts/test_a_document_does_not_print_its_marks.py
"""
import pathlib
import re
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import exporters as X  # noqa: E402

FAILS = []
DOC = r'''# Plan for **Q&A** <TODO>

One *slanted* and **bold** word, `a_b*c`, ~~gone~~ and [the site](https://example.com/a_(b)?x=1&y=2).
Left alone: snake_case_name, 2 * 3 * 4, 5 > 3, \*typed\*, [no](javascript:alert).

3. three
4. four
   - inner **bit**
     - deeper

Another list:

1. one
2) two
- [x] done
- [ ] to do

| Name | Cost |
|:-----|-----:|
| **Tea** | 3 \| 4 |
| Milk |

> A quote with _feeling_

---

```python
if a < b:
    print("**raw**")
```

#### Small heading ##
'''


def check(name, ok, detail=''):
    print('  %s %s%s' % ('ok   ' if ok else 'FAIL ', name, '' if ok else '  — ' + str(detail)[:600]))
    if not ok:
        FAILS.append(name)


class Office(object):
    """The part of the office an export talks to."""
    def __init__(self, path, content):
        self.body, self.sent = {'path': path, 'content': content}, None

    def _read_json_body(self):
        return self.body

    def _send_json(self, status, answer):
        self.sent = (status, answer)

    def _vault_binary_path(self, rel, ends):
        return X._vault_binary_path(self, rel, ends)


def make(door, path, content):
    office = Office(path, content)
    door(office)
    return office.sent


def reading():
    print('\nReading it')
    runs = X._runs('a **b *c* d** `e*f*` [g](https://h.i/j_(k)) \\*l\\* m_n_o 2 * 3 * 4')
    check('bold, slanted, code and links are told apart',
          runs[1:5] == [('b ', {'bold'}, ''), ('c', {'bold', 'italic'}, ''), (' d', {'bold'}, ''), (' ', set(), '')]
          and ('e*f*', {'code'}, '') in runs and ('g', set(), 'https://h.i/j_(k)') in runs, runs)
    check('what only looks like a mark stays', ''.join(r[0] for r in runs).endswith('*l* m_n_o 2 * 3 * 4'), runs)
    check('a link that is not to a page is only its words', X._runs('[x](javascript:alert)') == [('x', set(), '')], X._runs('[x](javascript:alert)'))
    said = X._pdf_words('**Q&A** <TODO> `<b>` [x](https://e.f/?a=1&b="2")')
    check('& and < are escaped for the PDF', '<b>Q&amp;A</b> &lt;TODO&gt;' in said and '&lt;b&gt;' in said and 'a=1&amp;b=' in said, said)
    blocks = list(X._blocks(DOC))
    check('lists know their number and depth', [b[1:] for b in blocks if b[0] == 'item'] == [
        (0, 3, 'three'), (0, 4, 'four'), (1, None, 'inner **bit**'), (2, None, 'deeper'), (0, 1, 'one'), (0, 2, 'two'),
        (0, None, '☑ done'), (0, None, '☐ to do')], blocks)
    check('a table is a table, and a short row is filled up',
          [b[1] for b in blocks if b[0] == 'table'] == [[['Name', 'Cost'], ['**Tea**', '3 | 4'], ['Milk', '']]], blocks)
    check('code is left as it is', ('code', 'if a < b:\n    print("**raw**")') in blocks, blocks)
    check('code nobody closed is not lost', list(X._blocks('```\na\nb')) == [('code', 'a\nb')], list(X._blocks('```\na\nb')))
    check('a pipe in a sentence is not a table', list(X._blocks('a | b\nc')) == [('text', 'a | b'), ('text', 'c')], list(X._blocks('a | b\nc')))


def word(tmp):
    print('\nWord')
    try:
        import docx
    except ImportError:
        return print('  SKIPPED: python-docx is not installed')
    sent = make(X._export_docx, 'plan.docx', DOC + '\nA \x07bell\n')
    check('it is made', sent[0] == 200, sent)
    doc = docx.Document(str(tmp / sent[1]['path']))
    text = '\n'.join(p.text for p in doc.paragraphs)
    check('no marks are printed', not re.search(r'\*\*(?!raw)|~~|(?<!raw)\*\*|`|\]\(|^#|^\|', text.replace('**raw**', ''), re.M), text)
    check('every word is there', all(w in text for w in ('Plan for Q&A <TODO>', 'snake_case_name', '2 * 3 * 4', '*typed*', 'a_b*c', 'the site',
                                                        'print("**raw**")', 'A bell')), text)
    look = {r.text: r for p in doc.paragraphs for r in p.runs}
    check('bold is bold and slanted is slanted', look['bold'].bold and look['slanted'].italic and look['gone'].font.strike and look['a_b*c'].font.name == 'Courier New')
    links = [h.address for p in doc.paragraphs for h in p.hyperlinks]
    check('the link works', links == ['https://example.com/a_(b)?x=1&y=2'], links)
    check('the table is a real one', [[c.text for c in r.cells] for r in doc.tables[0].rows] == [['Name', 'Cost'], ['Tea', '3 | 4'], ['Milk', '']])
    starts, ids = {}, []
    for n in doc.part.numbering_part.element.num_lst:
        for o in n.lvlOverride_lst:
            starts[n.numId] = o.startOverride.val
    for p in doc.paragraphs:
        if p.style.name == 'List Number':
            ids.append(starts.get(p._p.pPr.numPr.numId.val))
    check('each numbered list starts at its own number', ids == [3, 3, 1, 1], ids)
    check('lists inside lists go in', [p.style.name for p in doc.paragraphs if p.text in ('inner bit', 'deeper')] == ['List Bullet 2', 'List Bullet 3'])


def pdf(tmp):
    print('\nPDF')
    try:
        import reportlab  # noqa: F401
    except ImportError:
        return print('  SKIPPED: reportlab is not installed')
    long_ones = '\n\n```\n' + 'x' * 400 + '\n' + '\n'.join('line %d' % n for n in range(200)) + '\n```\n\n| A | B |\n|---|---|\n| ' + 'word ' * 3000 + '| b |\n'
    for name, content in (('plan', DOC), ('long', DOC + long_ones), ('greek', DOC + '\nΚαλημέρα → мир ≤ 5\n'), ('chinese', '# 你好\n\n- **世界** `代码`\n')):
        sent = make(X._export_pdf, name + '.pdf', content)
        check('%s: it is made' % name, sent[0] == 200 and (tmp / sent[1]['path']).stat().st_size > 1000, sent)
    # Unescaped, reportlab read "Q&A" as "Q&A;" and left "<TODO>" out, and still said it was fine.
    hard = 'Q&A <TODO> AT&T <b>'
    story = X._pdf_story('# {0}\n## {0}\n- {0}\n1. {0}\n> {0}\n\n{0}\n\n| {0} |\n|---|\n| {0} |\n\n```\n{0}\n```\n'.format(hard), 500)
    said = [p.getPlainText().replace('\u00a0', ' ') for f in story for p in ([f] if hasattr(f, 'getPlainText') else
                                                       [c for row in getattr(f, '_cellvalues', []) for c in row])]
    check('& and < are written wherever they stand', said == [hard] * 9, said)


def slides(tmp):
    print('\nPowerPoint')
    try:
        import pptx
    except ImportError:
        return print('  SKIPPED: python-pptx is not installed')
    sent = make(X._export_pptx, 'deck.pptx', '# The **deck**\n\n## Slide 1: `One`\n- a **bold** point\n  - under it\n1. first\n\n| A | B |\n|---|---|\n| 1 | 2 |\n')
    check('it is made', sent[0] == 200, sent)
    all_ = [[p for s in slide.shapes if s.has_text_frame for p in s.text_frame.paragraphs] for slide in pptx.Presentation(str(tmp / sent[1]['path'])).slides]
    check('no marks, and points inside points', [[(p.level, p.text) for p in ps if p.text] for ps in all_]
          == [[(0, 'The deck')], [(0, 'One'), (0, 'a bold point'), (1, 'under it'), (0, 'first'), (0, 'A | B'), (0, '1 | 2')]], [[p.text for p in ps] for ps in all_])


def main():
    print('a document does not print its marks')
    reading()
    with tempfile.TemporaryDirectory() as tmp:
        X._vault_root, X._vault_hidden_part = (lambda: tmp), (lambda rel: None)
        for part in (word, pdf, slides):
            part(pathlib.Path(tmp).resolve())
    print('\nWhat the office ships with')
    for name in ('electron/requirements-desktop.txt', 'docker/requirements-serve.txt'):
        has = (ROOT / name).read_text(encoding='utf-8')
        check('%s has all three' % name, all(re.search(r'(?m)^%s==' % lib, has) for lib in ('python-docx', 'python-pptx', 'reportlab')))
    print('\nFAILED: %s' % ', '.join(FAILS) if FAILS else '\nall passed')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
