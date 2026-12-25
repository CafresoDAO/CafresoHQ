"""Export / generate endpoints — extracted from serve.py.

PowerPoint / Word / PDF exporters and the image/video generators. Written as
plain functions taking serve.py's request handler as `self` and bound onto
its Handler class, so self._send_json / self._read_json etc. resolve there.
serve.py injects _vault_root as a zero-arg callable after import — the vault
root is settable from the UI, so a snapshot would go stale.
"""
import base64
import fs_routes
import functools
import json
import threading
import uuid
import sys
import secrets
import os
import pathlib
import re
import time
import urllib.request

# Injected by serve.py right after import.
_vault_root = None
_vault_hidden_part = None


# _vault_binary_path CLAIMS its answer on disk — O_CREAT|O_EXCL, a real
# zero-byte file — before any rendering or provider call starts, because that is
# the only way two exports racing the same name cannot erase each other. The
# claim is correct. What was missing is the other half: a door that then FAILS
# has written a file into the boss's Library that nobody asked for and nobody is
# told about.
_claims = threading.local()


def _remember_claim(path):
    pending = getattr(_claims, 'pending', None)
    if pending is not None:
        pending.append(path)


def _unfilled_claim_is_not_a_deliverable(door):
    """Wrap an export door so a claim it never filled leaves no file behind.

    Zero bytes is a measurement, not a guess: every one of these five doors
    ends by writing the rendered deck / document / PDF / image / video into
    the claimed path, so a claim still empty when the door returns is one no
    deliverable ever reached. A door that succeeded has bytes and is kept
    untouched — including the pdf door's Path A, which fills the same claim
    weasyprint failed on when reportlab takes over.
    """
    @functools.wraps(door)
    def guarded(self, *a, **kw):
        # The answer waits until the claim is dealt with: a page that looked in
        # the Library the moment it heard "failed" still saw the empty file.
        _claims.pending, answers = [], []
        self._send_json = lambda *a, **kw: answers.append((a, kw))
        try:
            got = door(self, *a, **kw)
        finally:
            del self._send_json
            claimed, _claims.pending = _claims.pending, None
            for p in claimed:
                try:
                    if p.stat().st_size == 0:
                        p.unlink()
                except OSError:
                    pass   # already gone, or not ours to remove
        for a, kw in answers:
            self._send_json(*a, **kw)
        return got
    return guarded


def _scrub(text, *secret_values):
    """Return `text` with every non-empty secret in `secret_values` replaced by
    a fixed marker.

    The generate endpoints hand an exception's str() straight back to the
    browser, and the browser renders it as a toast the tester will screenshot
    or paste into a bug report. urllib's own error strings quote the URL it
    was asked to open, so anything living in that URL travels with them. The
    Google branches below no longer put the key in the URL at all (see the
    x-goog-api-key note), but this is the belt to that fix's braces: a
    provider that echoes the credential in its 4xx body, or an exception type
    nobody anticipated, must still not be able to hand the tester's own
    credential back to them in plain text.
    """
    out = str(text)
    for s in secret_values:
        s = (s or '').strip()
        if len(s) >= 8:
            out = out.replace(s, '<redacted>')
    return out


# ---- Export endpoints (PowerPoint / Word / PDF) ----------------------
def _vault_binary_path(self, rel: str, allowed_ext: tuple) -> pathlib.Path:
    """Resolve `rel` under the vault for binary files. Mirrors
    _vault_resolve but allows the caller's extension instead of forcing
    .md. Used by export/generate endpoints to drop files into the vault."""
    if not _vault_root():
        raise ValueError('vault directory not configured')
    root = pathlib.Path(_vault_root()).resolve()
    if not root.is_dir():
        raise ValueError(f'vault directory does not exist: {root}')
    rel = (rel or '').lstrip('/').replace('\\', '/').strip()
    if not rel:
        raise ValueError('path required')
    rel_in = rel  # what the caller asked for, for the refusals below
    # Before the extension check and before any mkdir: a dotted segment is a
    # deliverable about to be rendered into a folder no listing will ever show — a
    # success receipt over a file that just left every list the Library keeps.
    hidden = _vault_hidden_part(rel)
    if hidden:
        raise ValueError(
            'hidden files are not accepted — the Library never lists '
            f'anything under "{hidden}". Drop the leading dot to file '
            'this where it can be seen.')
    # `.suffix` is not "the file's type" — it is "everything after the last
    # dot", and a deliverable TITLE carries dots that were never an
    # extension. "Q3 v1.2 plan" has suffix ".2 plan"; "Meeting 2026.08.30"
    # has ".30". Read naively, both looked like a WRONG extension, so this
    # door refused them outright — "extension must be one of ('.pptx',), got
    # .2 plan" — and a coworker's EXPORT_* on a dated or versioned title,
    # which is most of them, could never file its deck at all. serve.py's
    # `_vault_resolve` learned this exact lesson for the note-write doors
    # and named these two very titles; the export doors ride this resolver
    # instead and had never been told. So a suffix only counts as a file
    # type when it is SHAPED like one: 1-8 alphanumerics with at least one
    # letter. Every real extension qualifies ('.md', '.pptx', '.7z'); a
    # version number, a date fragment and anything carrying a space do not,
    # and fall through to the append arm below like the bare title they are.
    _suffix = pathlib.PurePosixPath(rel).suffix
    ext = _suffix.lower() if re.fullmatch(
        r'\.(?=[^.]*[A-Za-z])[A-Za-z0-9]{1,8}', _suffix) else ''
    if ext not in allowed_ext:
        # If no extension was given, append the first allowed one.
        if not ext:
            rel = rel + allowed_ext[0]
            ext = allowed_ext[0]
            # …and then ask the hidden question AGAIN, about the name we are
            # actually about to file. The check above ran on the caller's
            # string; this line can turn a visible one into a hidden one.
            # "Slides/" — a folder, which is what an EXPORT_* tool hands over
            # when it means "put it in Slides" — becomes "Slides/.pptx", a
            # file whose whole name is the extension. Every listing the
            # Library keeps drops it (fs, oci and REST all filter a dotted
            # part), so the door was returning 200 and a path over a
            # deliverable that had just left every list — the exact
            # disappearance the check above exists to refuse. "." and ".."
            # land the same way, as "..pptx" and "...pptx".
            hidden = _vault_hidden_part(rel)
            if hidden:
                raise ValueError(
                    f'"{rel_in}" has no file name — appending {allowed_ext[0]} '
                    f'would file it as "{hidden}", and the Library never lists '
                    'anything under a leading dot. Name the file, not just '
                    'the folder.')
        else:
            raise ValueError(f'extension must be one of {allowed_ext}, got {ext}')
    # The folder, not the file: Windows cannot always resolve a name another
    # export is making at this moment. A link at the name itself is never
    # followed, because claim_name below only takes a name nothing holds.
    candidate = (root / rel).parent.resolve() / pathlib.PurePath(rel).name
    try: candidate.relative_to(root)
    except ValueError: raise ValueError('path escapes vault directory')
    parent = candidate.parent
    parent.mkdir(parents=True, exist_ok=True)
    # A deliverable already filed under this name steps aside — never silently
    # replaced.
    fd, _, candidate, _ = fs_routes.claim_name(candidate.name, lambda c: parent / c)
    os.close(fd)
    # …and the claim is only half the transaction — see
    # _unfilled_claim_is_not_a_deliverable above for the undo.
    _remember_claim(candidate)
    return candidate

def _read_json_body(self):
    length = int(self.headers.get('content-length', 0) or 0)
    try:
        return json.loads(self.rfile.read(length).decode('utf-8') or '{}')
    except json.JSONDecodeError:
        return None

# ---- Markdown, as far as a document needs it ---------------------------------
# Coworkers write Markdown. These two read it once for all three kinds of file,
# so none of them prints the marks.
_BAD_IN_XML = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]')
_ITEM = re.compile(r'^(\s*)(?:([-*+•])|(\d{1,9})[.)])\s+(.*)$')
_TABLE_RULE = re.compile(r'^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$')
_INLINE = re.compile(
    r'\\(?P<plain>[\\`*_{}\[\]()#+\-.!|~>])'
    r'|(?P<tick>`+)(?P<code>.+?)(?<!`)(?P=tick)(?!`)'
    r'|!\[(?P<alt>[^\]]*)\]\([^)\s]*(?:\s+"[^"]*")?\)'
    r'|\[(?P<text>[^\]]+)\]\((?P<url>(?:[^()\s]|\([^()\s]*\))+)(?:\s+"[^"]*")?\)'
    r'|\*\*(?=\S)(?P<b>.+?)(?<=\S)\*\*(?!\*)'
    r'|(?<!\w)__(?=\S)(?P<b2>.+?)(?<=\S)__(?!\w)'
    r'|~~(?=\S)(?P<s>.+?)(?<=\S)~~'
    r'|\*(?=[^\s*])(?P<i>.+?)(?<=[^\s])\*(?!\*)'
    r'|(?<!\w)_(?=[^\s_])(?P<i2>.+?)(?<=\S)_(?!\w)')


def _runs(text, look=frozenset(), url=''):
    """[(words, how they look, link)] for one line. How they look is a set of
    'bold', 'italic', 'strike' and 'code'."""
    out, at = [], 0
    for m in _INLINE.finditer(text):
        if m.start() > at:
            out.append((text[at:m.start()], look, url))
        at = m.end()
        g = m.groupdict()
        if g['plain']:
            out.append((g['plain'], look, url))
        elif g['code'] is not None:
            out.append((g['code'].strip() or g['code'], look | {'code'}, url))
        elif g['alt'] is not None:
            out.append((g['alt'], look, url))
        elif g['text'] is not None:
            to = g['url'] if re.match(r'(?i)(https?://|mailto:)', g['url']) else ''
            out += _runs(g['text'], look, to or url)
        else:
            for name, how in (('b', 'bold'), ('b2', 'bold'), ('s', 'strike'), ('i', 'italic'), ('i2', 'italic')):
                if g[name] is not None:
                    out += _runs(g[name], look | {how}, url)
    if at < len(text):
        out.append((text[at:], look, url))
    return [r for r in out if r[0]]


def _plain(text):
    return ''.join(words for words, _look, _url in _runs(text))


def _cells(line):
    line = line.strip()
    line = line[1:] if line.startswith('|') else line
    line = line[:-1] if line.endswith('|') and not line.endswith('\\|') else line
    return [c.strip().replace('\\|', '|') for c in re.split(r'(?<!\\)\|', line)]


def _blocks(content):
    """The document in order, as tuples:
    ('heading', level, text), ('text', text), ('quote', text), ('code', text), ('rule',),
    ('item', depth, number or None, text), ('table', [[cell, ...], ...]), its first row the heading."""
    lines, i, indents = _BAD_IN_XML.sub('', content).splitlines(), 0, []
    while i < len(lines):
        line = lines[i].rstrip().expandtabs(4)
        i += 1
        s = line.strip()
        if not s:
            continue
        fence = re.match(r'(`{3,}|~{3,})[^`]*$', s)
        if fence:
            body = []
            while i < len(lines) and not re.fullmatch(re.escape(fence[1][0]) + '{%d,}' % len(fence[1]), lines[i].strip()):
                body.append(lines[i].rstrip())
                i += 1
            i += 1
            yield ('code', '\n'.join(body))
            continue
        item = _ITEM.match(line)
        if not item and not line.startswith(' '):
            indents = []
        if re.fullmatch(r'([-*_])(\s*\1){2,}', s):
            yield ('rule',)
        elif re.match(r'#{1,6}\s+\S', s):
            level = len(s) - len(s.lstrip('#'))
            yield ('heading', level, re.sub(r'\s+#+$', '', s[level:]).strip())
        elif '|' in s and i < len(lines) and '|' in lines[i] and _TABLE_RULE.match(lines[i]):
            head = _cells(s)
            rows, i = [head], i + 1
            while i < len(lines) and '|' in lines[i] and lines[i].strip():
                row = _cells(lines[i])
                rows.append((row + [''] * len(head))[:max(len(head), len(row))])
                i += 1
            wide = max(map(len, rows))
            yield ('table', [r + [''] * (wide - len(r)) for r in rows])
        elif item:
            indent = len(item[1])
            while indents and indent < indents[-1]:
                indents.pop()
            if not indents or indent > indents[-1]:
                indents.append(indent)
            words = re.sub(r'^\[([ xX])\]\s+', lambda m: '☐ ' if m[1] == ' ' else '☑ ', item[4])
            yield ('item', len(indents) - 1, int(item[3]) if item[3] else None, words)
        elif s.startswith('>'):
            words = s.lstrip('> ').strip()
            if words:
                yield ('quote', words)
        else:
            yield ('text', s)


def _docx_runs(p, text, bold=False):
    from docx.opc.constants import RELATIONSHIP_TYPE  # noqa: PLC0415
    from docx.oxml import OxmlElement  # noqa: PLC0415
    from docx.oxml.ns import qn  # noqa: PLC0415
    from docx.shared import RGBColor  # noqa: PLC0415
    for words, look, url in _runs(text):
        run = p.add_run(words)
        run.bold = True if bold or 'bold' in look else None
        run.italic = True if 'italic' in look else None
        run.font.strike = True if 'strike' in look else None
        if 'code' in look:
            run.font.name = 'Courier New'
        if url:
            run.font.underline = True
            run.font.color.rgb = RGBColor(0x05, 0x63, 0xC1)
            link = OxmlElement('w:hyperlink')
            link.set(qn('r:id'), p.part.relate_to(url, RELATIONSHIP_TYPE.HYPERLINK, is_external=True))
            p._p.append(link)
            link.append(run._r)
    return p


def _docx_of(content):
    from docx import Document  # noqa: PLC0415
    from docx.shared import Pt  # noqa: PLC0415
    doc = Document()
    numbering = doc.part.numbering_part.element
    lists = {}                                      # depth -> the numbered list going on there
    for block in _blocks(content):
        kind = block[0]
        if kind != 'item':
            lists = {}
        if kind == 'heading':
            _docx_runs(doc.add_heading('', level=block[1]), block[2])
        elif kind == 'text':
            _docx_runs(doc.add_paragraph(), block[1])
        elif kind == 'quote':
            _docx_runs(doc.add_paragraph(style='Quote'), block[1])
        elif kind == 'rule':
            doc.add_paragraph('⁂').alignment = 1
        elif kind == 'code':
            p = doc.add_paragraph()
            run = p.add_run(block[1])
            run.font.name, run.font.size = 'Courier New', Pt(9)
        elif kind == 'item':
            _, depth, number, words = block
            lists = {d: n for d, n in lists.items() if d <= depth}
            style = ('List Number' if number is not None else 'List Bullet') + ('' if not depth else ' %d' % min(depth + 1, 3))
            p = _docx_runs(doc.add_paragraph(style=style), words)
            if number is None:
                lists.pop(depth, None)
                continue
            if depth not in lists:                  # its own list, or Word counts on from the last one
                like = p.style.element.pPr.numPr.numId.val
                like = next(n for n in numbering.num_lst if n.numId == like).abstractNumId.val
                lists[depth] = numbering.add_num(like)
                lists[depth].add_lvlOverride(ilvl=0).add_startOverride(number)
            num = p._p.get_or_add_pPr().get_or_add_numPr()
            num.get_or_add_ilvl().val = 0
            num.get_or_add_numId().val = lists[depth].numId
        elif kind == 'table':
            table = doc.add_table(rows=0, cols=len(block[1][0]), style='Table Grid')
            for n, row in enumerate(block[1]):
                for cell, words in zip(table.add_row().cells, row):
                    _docx_runs(cell.paragraphs[0], words, bold=not n)
            doc.add_paragraph()
    return doc


# Fonts that come with the system, for words the PDF's own fonts cannot write
# (Greek, Cyrillic, arrows). Regular, bold, italic, bold italic.
_PDF_FONTS = (
    ('/System/Library/Fonts/Supplemental/', ('Arial.ttf', 'Arial Bold.ttf', 'Arial Italic.ttf', 'Arial Bold Italic.ttf')),
    (os.path.join(os.environ.get('SystemRoot') or 'C:\\Windows', 'Fonts'), ('arial.ttf', 'arialbd.ttf', 'ariali.ttf', 'arialbi.ttf')),
    ('/usr/share/fonts/truetype/dejavu', ('DejaVuSans.ttf', 'DejaVuSans-Bold.ttf', 'DejaVuSans-Oblique.ttf', 'DejaVuSans-BoldOblique.ttf')),
    ('/usr/share/fonts/truetype/liberation', ('LiberationSans-Regular.ttf', 'LiberationSans-Bold.ttf', 'LiberationSans-Italic.ttf', 'LiberationSans-BoldItalic.ttf')),
    # One face each, for everything else (Chinese, Japanese, Korean, Arabic).
    ('/System/Library/Fonts/Supplemental/', ('Arial Unicode.ttf',)),
    ('/usr/share/fonts/truetype/droid', ('DroidSansFallbackFull.ttf',)),
)


def _pdf_font(content):
    """The font to write this in: the built-in one when it has every letter,
    else the installed one that has the most of them."""
    from reportlab.lib.fonts import addMapping  # noqa: PLC0415
    from reportlab.pdfbase import pdfmetrics  # noqa: PLC0415
    from reportlab.pdfbase.ttfonts import TTFont  # noqa: PLC0415
    odd = {c for c in content if ord(c) > 126 and not c.isspace() and not c.encode('cp1252', 'ignore')}
    best, most = 'Helvetica', 0
    for n, (folder, files) in enumerate(_PDF_FONTS if odd else ()):
        paths, family = [os.path.join(folder, f) for f in files], 'Office%d' % n
        if not all(os.path.isfile(p) for p in paths):
            continue
        try:
            faces = [TTFont('%s-%d' % (family, i), p) for i, p in enumerate(paths)]
        except Exception:                                        # noqa: BLE001 — a font it cannot read is one it does not use
            continue
        has = sum(ord(c) in faces[0].face.charToGlyph for c in odd)
        if has <= most:
            continue
        for face in faces:
            pdfmetrics.registerFont(face)
        for i in range(4):
            addMapping(family, i & 1, i >> 1, faces[min(i, len(faces) - 1)].fontName)
        best, most = faces[0].fontName, has
    if any('\u3040' <= c <= '\uffef' for c in odd) and most < len(odd):
        # No font here has them all. These come with the program that shows the PDF.
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont  # noqa: PLC0415
        best = ('HYSMyeongJo-Medium' if any('\uac00' <= c <= '\ud7a3' for c in odd)
                else 'HeiseiMin-W3' if any('\u3040' <= c <= '\u30ff' for c in odd) else 'STSong-Light')
        pdfmetrics.registerFont(UnicodeCIDFont(best))
        for i in range(4):
            addMapping(best, i & 1, i >> 1, best)
    return best


def _pdf_words(text):
    """One line in reportlab's own small markup. Everything a person wrote is
    escaped: unescaped, "Q&A" became "Q&A;" and "<TODO>" vanished."""
    from xml.sax.saxutils import escape, quoteattr  # noqa: PLC0415
    out = []
    for words, look, url in _runs(text):
        s = escape(words)
        for how, tag in (('bold', 'b'), ('italic', 'i'), ('strike', 'strike')):
            if how in look:
                s = f'<{tag}>{s}</{tag}>'
        if 'code' in look and not words.encode('ascii', 'replace').count(b'?') > words.count('?'):
            s = f'<font name="Courier">{s}</font>'
        if url:
            s = f'<a href={quoteattr(url)} color="#0563C1"><u>{s}</u></a>'
        out.append(s)
    return ''.join(out)


def _pdf_story(content, width):
    from reportlab.lib import colors  # noqa: PLC0415
    from reportlab.lib.styles import ParagraphStyle  # noqa: PLC0415
    from reportlab.platypus import HRFlowable, Paragraph, Spacer, Table  # noqa: PLC0415
    from xml.sax.saxutils import escape  # noqa: PLC0415
    font = _pdf_font(content)
    body = ParagraphStyle('body', fontName=font, fontSize=10.5, leading=15, spaceAfter=6,
                          wordWrap='CJK' if re.search('[\u3040-\u30ff\u4e00-\u9fff]', content) else None)
    head = [ParagraphStyle('h%d' % n, parent=body, fontSize=size, leading=size * 1.25, spaceBefore=12, spaceAfter=6, keepWithNext=1)
            for n, size in enumerate((20, 15, 12.5, 11, 10.5, 10.5))]
    quote = ParagraphStyle('quote', parent=body, leftIndent=16, textColor=colors.HexColor('#555555'))
    # With no letters outside ASCII it is set as code. Otherwise in the font that has them.
    code = ParagraphStyle('code', parent=body, fontName='Courier' if content.isascii() or font == 'Helvetica' else font,
                          fontSize=8.5, leading=11.5, backColor=colors.HexColor('#F4F4F4'), borderPadding=6, leftIndent=6,
                          rightIndent=6, spaceBefore=8, spaceAfter=12, splitLongWords=1)
    cell = ParagraphStyle('cell', parent=body, fontSize=9, leading=12, spaceAfter=0)
    story = []
    for block in _blocks(content):
        kind = block[0]
        if kind == 'heading':
            story.append(Paragraph('<b>%s</b>' % _pdf_words(block[2]), head[block[1] - 1]))
        elif kind == 'text':
            story.append(Paragraph(_pdf_words(block[1]), body))
        elif kind == 'quote':
            story.append(Paragraph(_pdf_words(block[1]), quote))
        elif kind == 'rule':
            story.append(HRFlowable(width='100%', color=colors.HexColor('#BBBBBB'), spaceBefore=6, spaceAfter=10))
        elif kind == 'code':
            lines = [re.sub(r' (?= )|^ ', '\u00a0', escape(ln)) for ln in block[1].split('\n')]
            story.append(Paragraph('<br/>'.join(lines) or ' ', code))
        elif kind == 'item':
            _, depth, number, words = block
            words = words.replace('☑', '[x]').replace('☐', '[ ]')       # few fonts have these
            left = 16 + 16 * min(depth, 5)
            story.append(Paragraph(_pdf_words(words), ParagraphStyle('item', parent=body, leftIndent=left, bulletIndent=left - 14, spaceAfter=3),
                                   bulletText='•' if number is None else '%d.' % number))
        elif kind == 'table':
            rows = [[Paragraph('<b>%s</b>' % _pdf_words(c) if not n else _pdf_words(c), cell) for c in row] for n, row in enumerate(block[1])]
            wide = len(rows[0])
            story += [Table(rows, colWidths=[width / wide] * wide, repeatRows=1, splitInRow=1, hAlign='LEFT',
                            style=[('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#BBBBBB')), ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                                   ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#F0F0F0'))]), Spacer(1, 10)]
    return story


@_unfilled_claim_is_not_a_deliverable
def _export_pptx(self):
    """Render a markdown outline into a real .pptx and save to vault.
    Body: { path, content }. The outline uses `## Slide N: Title` headers
    and bullet lists; each `##` becomes a slide. Requires python-pptx."""
    body = self._read_json_body()
    if body is None: return self._send_json(400, {'error': 'bad json'})
    rel = (body.get('path') or '').strip()
    content = body.get('content') or ''
    if not rel or not content.strip():
        return self._send_json(400, {'error': 'path and content required'})
    try:
        out_path = self._vault_binary_path(rel, ('.pptx',))
    except ValueError as e:
        return self._send_json(400, {'error': str(e)})
    try:
        from pptx import Presentation  # noqa: PLC0415
        from pptx.util import Inches, Pt  # noqa: PLC0415
    except ImportError:
        return self._send_json(503, {'error': 'python-pptx not installed — run: pip install python-pptx'})

    prs = Presentation()
    # Title slide from first H1 if any.
    lines = content.splitlines()
    title_line = next((l for l in lines if l.strip().startswith('# ')), None)
    if title_line:
        layout = prs.slide_layouts[0]
        slide = prs.slides.add_slide(layout)
        slide.shapes.title.text = _plain(title_line.lstrip('#').strip())
    # Each ## section becomes a slide.
    cur_title = None
    cur_bullets = []
    def flush():
        if cur_title is None and not cur_bullets: return
        layout = prs.slide_layouts[1]  # Title + Content
        slide = prs.slides.add_slide(layout)
        slide.shapes.title.text = cur_title or 'Slide'
        tf = slide.placeholders[1].text_frame
        tf.clear()
        for i, b in enumerate(cur_bullets):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            level, words = b
            p.level = min(level, 4)
            for text, look, _url in _runs(words):
                run = p.add_run()
                run.text = text
                run.font.bold = True if 'bold' in look else None
                run.font.italic = True if 'italic' in look else None
    for block in _blocks(content):
        kind = block[0]
        if kind == 'heading' and block[1] == 2:
            flush()
            # Strip leading "Slide N:" prefix the agents tend to write.
            cur_title = re.sub(r'^Slide\s*\d+\s*[:\-]\s*', '', _plain(block[2]), flags=re.IGNORECASE)
            cur_bullets = []
        elif kind == 'item':
            cur_bullets.append((block[1], block[3]))
        elif cur_title is None or kind == 'rule':
            continue
        elif kind == 'table':
            cur_bullets += [(0, ' | '.join(row)) for row in block[1]]
        elif kind == 'heading':
            cur_bullets.append((0, '**%s**' % _plain(block[2])))
        else:
            # Plain paragraph under a slide → also a bullet.
            cur_bullets += [(0, words) for words in block[1].splitlines()]
    flush()

    try:
        prs.save(str(out_path))
    except Exception as e:
        return self._send_json(500, {'error': f'save failed: {e}'})
    rel_out = str(out_path.relative_to(pathlib.Path(_vault_root()).resolve())).replace('\\', '/')
    return self._send_json(200, {'path': rel_out, 'slides': len(prs.slides)})

@_unfilled_claim_is_not_a_deliverable
def _export_docx(self):
    """Render markdown into a real .docx and save to vault. Body: {path, content}.
    Requires python-docx."""
    body = self._read_json_body()
    if body is None: return self._send_json(400, {'error': 'bad json'})
    rel = (body.get('path') or '').strip()
    content = body.get('content') or ''
    if not rel or not content.strip():
        return self._send_json(400, {'error': 'path and content required'})
    try:
        out_path = self._vault_binary_path(rel, ('.docx',))
    except ValueError as e:
        return self._send_json(400, {'error': str(e)})
    try:
        import docx  # noqa: F401, PLC0415
    except ImportError:
        return self._send_json(503, {'error': 'python-docx not installed — run: pip install python-docx'})

    doc = _docx_of(content)
    try:
        doc.save(str(out_path))
    except Exception as e:
        return self._send_json(500, {'error': f'save failed: {e}'})
    rel_out = str(out_path.relative_to(pathlib.Path(_vault_root()).resolve())).replace('\\', '/')
    return self._send_json(200, {'path': rel_out})

@_unfilled_claim_is_not_a_deliverable
def _export_pdf(self):
    """Render markdown into a .pdf and save to vault. Body: {path, content}.
    Tries weasyprint (best) → reportlab (fallback). Returns 503 if neither."""
    body = self._read_json_body()
    if body is None: return self._send_json(400, {'error': 'bad json'})
    rel = (body.get('path') or '').strip()
    content = body.get('content') or ''
    if not rel or not content.strip():
        return self._send_json(400, {'error': 'path and content required'})
    try:
        out_path = self._vault_binary_path(rel, ('.pdf',))
    except ValueError as e:
        return self._send_json(400, {'error': str(e)})

    # Path A — weasyprint (real CSS, good typography).
    try:
        import markdown as _md  # noqa: PLC0415
        from weasyprint import HTML as _WeasyHTML  # noqa: PLC0415
        html_body = _md.markdown(content, extensions=['tables', 'fenced_code'])
        full_html = f'<html><head><meta charset="utf-8"><style>body{{font-family:Helvetica,Arial,sans-serif;line-height:1.5;padding:48px;}} h1,h2,h3{{color:#222}} code{{background:#f4f4f4;padding:2px 6px;border-radius:3px}} pre{{background:#f4f4f4;padding:12px;border-radius:6px;overflow-x:auto}}</style></head><body>{html_body}</body></html>'
        _WeasyHTML(string=full_html).write_pdf(str(out_path))
        rel_out = str(out_path.relative_to(pathlib.Path(_vault_root()).resolve())).replace('\\', '/')
        return self._send_json(200, {'path': rel_out, 'renderer': 'weasyprint'})
    except ImportError:
        pass
    except Exception as e:
        sys.stderr.write(f'[export pdf] weasyprint failed: {e}\n')

    # Path B — reportlab (simpler, no CSS, ships with most Pythons via pip).
    try:
        from reportlab.lib.pagesizes import letter  # noqa: PLC0415
        from reportlab.platypus import SimpleDocTemplate  # noqa: PLC0415
    except ImportError:
        return self._send_json(503, {'error': 'install either weasyprint+markdown OR reportlab — run: pip install weasyprint markdown  (or)  pip install reportlab'})

    doc = SimpleDocTemplate(str(out_path), pagesize=letter, topMargin=48, bottomMargin=48, leftMargin=48, rightMargin=48)
    story = _pdf_story(content, doc.width - 12)
    try:
        doc.build(story)
    except Exception as e:
        return self._send_json(500, {'error': f'pdf build: {e}'})
    rel_out = str(out_path.relative_to(pathlib.Path(_vault_root()).resolve())).replace('\\', '/')
    return self._send_json(200, {'path': rel_out, 'renderer': 'reportlab'})

# ---- Image / video generation (user-configured provider) -------------
@_unfilled_claim_is_not_a_deliverable
def _generate_image(self):
    """Generate an image via the user's configured provider, save to vault.
    Body: { path, prompt, provider, model, size?, apiKey? }
    - provider: 'openai' | 'google' | 'fal'
    - apiKey: forwarded from the browser (decrypted client-side); server
      env vars override if set."""
    body = self._read_json_body()
    if body is None: return self._send_json(400, {'error': 'bad json'})
    rel = (body.get('path') or '').strip()
    prompt = (body.get('prompt') or '').strip()
    provider = (body.get('provider') or '').strip().lower()
    model = (body.get('model') or '').strip()
    size = (body.get('size') or '1024x1024').strip()
    if not rel or not prompt or not provider:
        return self._send_json(400, {'error': 'path, prompt, and provider required'})
    try:
        out_path = self._vault_binary_path(rel, ('.png', '.jpg', '.jpeg', '.webp'))
    except ValueError as e:
        return self._send_json(400, {'error': str(e)})

    api_key = body.get('apiKey') or ''
    if provider == 'openai':
        api_key = os.environ.get('OPENAI_API_KEY') or api_key
        if not api_key: return self._send_json(400, {'error': 'OPENAI_API_KEY required'})
        payload = {'model': model or 'gpt-image-2.6-flare', 'prompt': prompt, 'size': size, 'n': 1}
        if 'dall-e' in payload['model']:       # the newer models refuse this, and always answer so
            payload['response_format'] = 'b64_json'
        try:
            req = urllib.request.Request('https://api.openai.com/v1/images/generations',
                data=json.dumps(payload).encode('utf-8'),
                headers={'authorization': f'Bearer {api_key}', 'content-type': 'application/json'})
            with urllib.request.urlopen(req, timeout=120) as r:
                j = json.loads(r.read().decode('utf-8'))
            b64 = j.get('data', [{}])[0].get('b64_json', '')
            if not b64: return self._send_json(502, {'error': 'no image returned'})
            out_path.write_bytes(base64.b64decode(b64))
        except urllib.error.HTTPError as e:
            return self._send_json(e.code, {'error': _scrub(e.read().decode('utf-8', 'replace'), api_key)[:600]})
        except Exception as e:
            return self._send_json(500, {'error': _scrub(e, api_key)})
    elif provider == 'google':
        api_key = os.environ.get('GOOGLE_API_KEY') or api_key
        if not api_key: return self._send_json(400, {'error': 'GOOGLE_API_KEY required'})
        model_id = model or 'gemini-nano-banana-2.1'
        # Two flavors of Google image gen:
        #  - Imagen (imagen-3.0-*, imagen-4-*) → :predict endpoint, predictions[].bytesBase64Encoded
        #  - Gemini Flash Image / "nano banana" (gemini-*-image-*) → :generateContent,
        #    candidates[0].content.parts[*].inlineData.data
        # We pick the right endpoint based on the model name so the same
        # GOOGLE_API_KEY works for both — no extra setting required.
        #
        # #322: both URLs used to carry `?key={api_key}`. Google accepts that,
        # but a credential in a URL is a credential in every string that ever
        # quotes the URL — and `model_id` is free text the tester types into
        # Settings → Media. Type a model name with a space in it ("imagen 4")
        # and urllib refuses the URL before any socket opens, with
        # ValueError("URL can't contain control characters. '<the whole URL>'").
        # The Exception arm below returned str(e) to the browser, so the app
        # answered the tester's own image request with their plaintext Google
        # key in the error toast. The key rides a header now; the URL holds
        # nothing worth reading.
        is_gemini = 'gemini' in model_id.lower()
        try:
            if is_gemini:
                url = f'https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent'
                payload = {
                    'contents': [{'parts': [{'text': prompt}]}],
                    'generationConfig': {'responseModalities': ['IMAGE']},
                }
                req = urllib.request.Request(url, data=json.dumps(payload).encode('utf-8'),
                    headers={'content-type': 'application/json',
                             'x-goog-api-key': api_key})
                with urllib.request.urlopen(req, timeout=180) as r:
                    j = json.loads(r.read().decode('utf-8'))
                b64 = ''
                mime = ''
                cands = j.get('candidates') or []
                if cands:
                    for part in (cands[0].get('content', {}).get('parts') or []):
                        inline = part.get('inlineData') or part.get('inline_data') or {}
                        if inline.get('data'):
                            b64 = inline['data']
                            mime = (inline.get('mimeType') or inline.get('mime_type') or '').lower()
                            break
                if not b64:
                    # Surface text fallback if model returned a refusal instead of image bytes
                    text_out = ''
                    for c in cands:
                        for p in (c.get('content', {}).get('parts') or []):
                            if p.get('text'): text_out += p['text']
                    return self._send_json(502, {'error': f'no image bytes in Gemini response{": " + text_out[:200] if text_out else ""}'})
                out_path.write_bytes(base64.b64decode(b64))
            else:
                url = f'https://generativelanguage.googleapis.com/v1beta/models/{model_id}:predict'
                payload = {'instances': [{'prompt': prompt}], 'parameters': {'sampleCount': 1}}
                req = urllib.request.Request(url, data=json.dumps(payload).encode('utf-8'),
                    headers={'content-type': 'application/json',
                             'x-goog-api-key': api_key})
                with urllib.request.urlopen(req, timeout=120) as r:
                    j = json.loads(r.read().decode('utf-8'))
                preds = j.get('predictions', [])
                if not preds: return self._send_json(502, {'error': 'no image returned'})
                b64 = preds[0].get('bytesBase64Encoded') or preds[0].get('image', {}).get('bytesBase64Encoded') or ''
                if not b64: return self._send_json(502, {'error': 'no image bytes in response'})
                out_path.write_bytes(base64.b64decode(b64))
        except urllib.error.HTTPError as e:
            return self._send_json(e.code, {'error': _scrub(e.read().decode('utf-8', 'replace'), api_key)[:600]})
        except Exception as e:
            return self._send_json(500, {'error': _scrub(e, api_key)})
    elif provider == 'fal':
        api_key = os.environ.get('FAL_KEY') or api_key
        if not api_key: return self._send_json(400, {'error': 'FAL_KEY required'})
        model_id = model or 'fal-ai/flux/schnell'
        try:
            req = urllib.request.Request(f'https://fal.run/{model_id}',
                data=json.dumps({'prompt': prompt}).encode('utf-8'),
                headers={'authorization': f'Key {api_key}', 'content-type': 'application/json'})
            with urllib.request.urlopen(req, timeout=180) as r:
                j = json.loads(r.read().decode('utf-8'))
            img_url = ((j.get('images') or [{}])[0]).get('url')
            if not img_url: return self._send_json(502, {'error': 'no image url in fal response'})
            with urllib.request.urlopen(img_url, timeout=60) as img:
                out_path.write_bytes(img.read())
        except urllib.error.HTTPError as e:
            return self._send_json(e.code, {'error': _scrub(e.read().decode('utf-8', 'replace'), api_key)[:600]})
        except Exception as e:
            return self._send_json(500, {'error': _scrub(e, api_key)})
    elif provider == 'a1111':
        # Automatic1111 Stable Diffusion WebUI — REST API at /sdapi/v1/txt2img.
        # Run A1111 with --api (or --api --listen for LAN). No API key needed.
        base = (body.get('baseUrl') or 'http://127.0.0.1:7860').rstrip('/')
        try:
            w, h = (int(x) for x in size.split('x')[:2]) if 'x' in size else (1024, 1024)
        except Exception:
            w, h = 1024, 1024
        payload = {
            'prompt': prompt,
            'width': w, 'height': h,
            'steps': int(body.get('steps') or 25),
            'cfg_scale': float(body.get('cfgScale') or 7.5),
            'sampler_name': body.get('sampler') or 'DPM++ 2M Karras',
        }
        if model: payload['override_settings'] = {'sd_model_checkpoint': model}
        try:
            req = urllib.request.Request(f'{base}/sdapi/v1/txt2img',
                data=json.dumps(payload).encode('utf-8'),
                headers={'content-type': 'application/json'})
            with urllib.request.urlopen(req, timeout=300) as r:
                j = json.loads(r.read().decode('utf-8'))
            imgs = j.get('images') or []
            if not imgs: return self._send_json(502, {'error': 'no images in A1111 response'})
            out_path.write_bytes(base64.b64decode(imgs[0]))
        except urllib.error.URLError as e:
            return self._send_json(502, {'error': f'A1111 not reachable at {base} — start it with --api flag: {e}'})
        except Exception as e:
            return self._send_json(500, {'error': f'A1111: {e}'})
    elif provider == 'comfyui':
        # ComfyUI — accepts a `workflow` JSON OR a simple `prompt` that we
        # wrap into a minimal txt2img graph. Polls /history for completion
        # then downloads the image bytes from /view.
        base = (body.get('baseUrl') or 'http://127.0.0.1:8188').rstrip('/')
        workflow = body.get('workflow')
        if not workflow:
            # Default minimal txt2img workflow — assumes a SD1.5/SDXL ckpt is
            # loaded under the name in `model` (or "model.safetensors").
            ckpt = model or 'model.safetensors'
            try:
                w, h = (int(x) for x in size.split('x')[:2]) if 'x' in size else (1024, 1024)
            except Exception:
                w, h = 1024, 1024
            workflow = {
                "3": {"class_type": "KSampler", "inputs": {"seed": secrets.randbits(31),
                      "steps": int(body.get('steps') or 25), "cfg": float(body.get('cfgScale') or 7.5),
                      "sampler_name": "euler", "scheduler": "normal", "denoise": 1.0,
                      "model": ["4", 0], "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["5", 0]}},
                "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
                "5": {"class_type": "EmptyLatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
                "6": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["4", 1]}},
                "7": {"class_type": "CLIPTextEncode", "inputs": {"text": body.get('negative') or '', "clip": ["4", 1]}},
                "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
                "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "cafresohq", "images": ["8", 0]}},
            }
        client_id = uuid.uuid4().hex
        try:
            # Queue the prompt.
            req = urllib.request.Request(f'{base}/prompt',
                data=json.dumps({'prompt': workflow, 'client_id': client_id}).encode('utf-8'),
                headers={'content-type': 'application/json'})
            with urllib.request.urlopen(req, timeout=30) as r:
                j = json.loads(r.read().decode('utf-8'))
            prompt_id = j.get('prompt_id')
            if not prompt_id: return self._send_json(502, {'error': 'no prompt_id in ComfyUI response'})
            # Poll history until done (max ~5 min).
            hist = None
            for _i in range(150):
                time.sleep(2)
                try:
                    with urllib.request.urlopen(f'{base}/history/{prompt_id}', timeout=10) as r:
                        h = json.loads(r.read().decode('utf-8'))
                    if h.get(prompt_id):
                        hist = h[prompt_id]
                        break
                except Exception:
                    continue
            if not hist: return self._send_json(504, {'error': 'ComfyUI: prompt did not complete within 5 minutes'})
            # Find first image output.
            outputs = hist.get('outputs') or {}
            img_meta = None
            for _node_id, node_out in outputs.items():
                if node_out.get('images'):
                    img_meta = node_out['images'][0]
                    break
            if not img_meta: return self._send_json(502, {'error': 'ComfyUI: no image in outputs'})
            # Download the image bytes.
            qs = urllib.parse.urlencode({k: v for k, v in img_meta.items() if k in ('filename','subfolder','type')})
            with urllib.request.urlopen(f'{base}/view?{qs}', timeout=60) as img:
                out_path.write_bytes(img.read())
        except urllib.error.URLError as e:
            return self._send_json(502, {'error': f'ComfyUI not reachable at {base}: {e}'})
        except Exception as e:
            return self._send_json(500, {'error': f'ComfyUI: {e}'})
    else:
        return self._send_json(400, {'error': f'unsupported provider: {provider}'})
    rel_out = str(out_path.relative_to(pathlib.Path(_vault_root()).resolve())).replace('\\', '/')
    return self._send_json(200, {'path': rel_out, 'provider': provider, 'model': model})

@_unfilled_claim_is_not_a_deliverable
def _generate_video(self):
    """Generate a video via the user's configured provider, save to vault.
    Body: { path, prompt, provider, model, duration?, apiKey? }
    Most video APIs are long-running — this endpoint kicks off the job,
    polls for completion, then writes the bytes. Times out after 10min."""
    body = self._read_json_body()
    if body is None: return self._send_json(400, {'error': 'bad json'})
    rel = (body.get('path') or '').strip()
    prompt = (body.get('prompt') or '').strip()
    provider = (body.get('provider') or '').strip().lower()
    model = (body.get('model') or '').strip()
    duration = int(body.get('duration') or 5)
    if not rel or not prompt or not provider:
        return self._send_json(400, {'error': 'path, prompt, and provider required'})
    try:
        out_path = self._vault_binary_path(rel, ('.mp4', '.mov', '.webm'))
    except ValueError as e:
        return self._send_json(400, {'error': str(e)})

    api_key = body.get('apiKey') or ''
    if provider == 'fal':
        api_key = os.environ.get('FAL_KEY') or api_key
        if not api_key: return self._send_json(400, {'error': 'FAL_KEY required'})
        model_id = model or 'fal-ai/bytedance/seedance/v1/lite/text-to-video'
        try:
            req = urllib.request.Request(f'https://fal.run/{model_id}',
                data=json.dumps({'prompt': prompt, 'duration': duration}).encode('utf-8'),
                headers={'authorization': f'Key {api_key}', 'content-type': 'application/json'})
            with urllib.request.urlopen(req, timeout=600) as r:
                j = json.loads(r.read().decode('utf-8'))
            video_url = (j.get('video') or {}).get('url') or j.get('url') or ''
            if not video_url: return self._send_json(502, {'error': 'no video url in fal response'})
            with urllib.request.urlopen(video_url, timeout=300) as vid:
                out_path.write_bytes(vid.read())
        except urllib.error.HTTPError as e:
            return self._send_json(e.code, {'error': _scrub(e.read().decode('utf-8', 'replace'), api_key)[:600]})
        except Exception as e:
            return self._send_json(500, {'error': _scrub(e, api_key)})
    elif provider == 'openai':
        # Sora API is gated; we provide the call shape but most accounts
        # will get a 403. The error message guides the user.
        api_key = os.environ.get('OPENAI_API_KEY') or api_key
        if not api_key: return self._send_json(400, {'error': 'OPENAI_API_KEY required'})
        return self._send_json(501, {'error': 'OpenAI Sora video generation not yet wired (API still gated). Try provider=fal with a Seedance/Veo model instead.'})
    elif provider == 'google':
        return self._send_json(501, {'error': 'Google Veo direct API not yet wired. Try provider=fal with a Veo model instead.'})
    elif provider == 'comfyui':
        # ComfyUI for video — caller passes a `workflow` JSON describing
        # an AnimateDiff / SVD / Hunyuan / Mochi graph. We don't synthesize
        # a default one because video workflows are model-specific.
        base = (body.get('baseUrl') or 'http://127.0.0.1:8188').rstrip('/')
        workflow = body.get('workflow')
        if not workflow:
            return self._send_json(400, {
                'error': 'ComfyUI video requires a `workflow` JSON (export from your AnimateDiff/SVD/Mochi/Hunyuan setup). Auto-default not provided because video workflows are model-specific. See docs.'
            })
        client_id = uuid.uuid4().hex
        try:
            req = urllib.request.Request(f'{base}/prompt',
                data=json.dumps({'prompt': workflow, 'client_id': client_id}).encode('utf-8'),
                headers={'content-type': 'application/json'})
            with urllib.request.urlopen(req, timeout=30) as r:
                j = json.loads(r.read().decode('utf-8'))
            prompt_id = j.get('prompt_id')
            if not prompt_id: return self._send_json(502, {'error': 'no prompt_id in ComfyUI response'})
            hist = None
            for _i in range(300):  # video takes longer — up to ~10 min
                time.sleep(2)
                try:
                    with urllib.request.urlopen(f'{base}/history/{prompt_id}', timeout=10) as r:
                        h = json.loads(r.read().decode('utf-8'))
                    if h.get(prompt_id):
                        hist = h[prompt_id]
                        break
                except Exception:
                    continue
            if not hist: return self._send_json(504, {'error': 'ComfyUI: prompt did not complete within 10 minutes'})
            outputs = hist.get('outputs') or {}
            # Look for video output — VHS_VideoCombine, SaveVideo, etc.
            vid_meta = None
            for _node_id, node_out in outputs.items():
                for key in ('videos', 'gifs', 'images'):  # some nodes call the file 'images' even for mp4
                    if node_out.get(key):
                        vid_meta = node_out[key][0]
                        break
                if vid_meta: break
            if not vid_meta: return self._send_json(502, {'error': 'ComfyUI: no video in outputs — does your workflow include VHS_VideoCombine or SaveVideo?'})
            qs = urllib.parse.urlencode({k: v for k, v in vid_meta.items() if k in ('filename','subfolder','type')})
            with urllib.request.urlopen(f'{base}/view?{qs}', timeout=300) as vid:
                out_path.write_bytes(vid.read())
        except urllib.error.URLError as e:
            return self._send_json(502, {'error': f'ComfyUI not reachable at {base}: {e}'})
        except Exception as e:
            return self._send_json(500, {'error': f'ComfyUI: {e}'})
    else:
        return self._send_json(400, {'error': f'unsupported provider: {provider}'})
    rel_out = str(out_path.relative_to(pathlib.Path(_vault_root()).resolve())).replace('\\', '/')
    return self._send_json(200, {'path': rel_out, 'provider': provider, 'model': model})
