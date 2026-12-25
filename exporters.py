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
import subprocess
import tempfile
import time
import urllib.request

# Injected by serve.py right after import.
_vault_root = None
# Also injected by serve.py, and called WITHOUT a None-guard on purpose: if
# the injection is ever lost, every export door should fail loudly rather
# than quietly go back to filing deliverables the Library can never list
# (#141 — the write doors learned this question in #140; these five doors
# ride a different resolver and had never been asked it).
_vault_hidden_part = None


# ── Claims made by a door that never filed anything (#401) ───────────────────
# _vault_binary_path CLAIMS its answer on disk — O_CREAT|O_EXCL, a real
# zero-byte file — before any rendering or provider call starts, because that
# is the only way two exports racing the same name cannot erase each other.
# The claim is correct. What was missing is the other half: a door that then
# FAILS has written a file into the boss's Library that nobody asked for and
# nobody is told about. Measured on a real server with no provider keys set —
# the ordinary first-run state — three refused /generate/image calls for
# `Art/hero.png` left `hero.png`, `hero (2).png` and `hero (3).png` on disk at
# zero bytes each, and the fourth attempt, the one that finally works, is
# filed as `hero (4).png`. The husks even win the race they were meant to
# settle: each one falsely holds the name against the next caller.
#
# fs_routes already knows this move — _fs_rename_unclaim undoes a
# claimed-but-never-filled destination "so a failed rename does not leave a
# phantom empty file/folder behind at `to` (which would then itself falsely
# win the next claim)". The export doors ride the same claim_name and never
# got the same undo.
#
# Kept in a thread-local rather than on `self` because this is a ThreadingMixIn
# server (one door per thread, and keep-alive reuses one handler across
# requests) and because _vault_binary_path is also called directly, with no
# handler at all, by the export-race regression test. Outside a door
# `pending` is None and nothing is remembered: whoever called the helper by
# hand owns what it claimed.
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
        _claims.pending = []
        try:
            return door(self, *a, **kw)
        finally:
            claimed, _claims.pending = _claims.pending, None
            for p in claimed:
                try:
                    if p.stat().st_size == 0:
                        p.unlink()
                except OSError:
                    pass   # already gone, or not ours to remove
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
    # deliverable about to be rendered into a folder no listing will ever
    # show — a success receipt over a file that just left every list the
    # Library keeps. Same sentence as the write doors (#140), so a coworker's
    # EXPORT_* tool and the boss's own save hear the same refusal. `..` is
    # NOT hidden — it falls through to the escape check below, which refuses
    # it as the traversal it is.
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
    # A deliverable already filed under this name steps aside — never
    # silently replaced. This used to be a bare `candidate.exists()` check
    # (fs_routes.free_name's shape) with the export itself — a pptx/docx/pdf
    # render, or an image-gen call that can sit on a provider's API for up to
    # three minutes (see _generate_image below) — happening well after, so
    # two callers naming the same conventional path (Sloan exporting
    # Slides/q3.pptx twice back to back, two coworkers both told to
    # illustrate the same slide, or a client retry-after-timeout that
    # resubmits the identical export while the first is still mid-render)
    # could both see the name free and both write it, the second one erasing
    # the first with no error anywhere — exactly the "is this name free?"
    # question fs_routes.claim_name exists to make unaskable-twice for the
    # upload doors. This door asked the same question the same non-atomic
    # way and never got the fix. O_CREAT|O_EXCL now claims the name up
    # front, before any rendering or network call starts, so a second caller
    # racing in behind it gets EEXIST and steps to the next numbered variant
    # instead of a silent overwrite. The receipt below derives from the path
    # actually written, and the export tools carry it out on
    # _ctx.meta.filedAs, so the sidestep is said, not hidden.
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
        slide.shapes.title.text = title_line.lstrip('#').strip()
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
            p.text = b
            p.level = 0
    for ln in lines:
        s = ln.rstrip()
        if s.startswith('## '):
            flush()
            cur_title = s[3:].strip()
            # Strip leading "Slide N:" prefix the agents tend to write.
            cur_title = re.sub(r'^Slide\s*\d+\s*[:\-]\s*', '', cur_title, flags=re.IGNORECASE)
            cur_bullets = []
        elif re.match(r'^\s*[-*•]\s+', s):
            cur_bullets.append(re.sub(r'^\s*[-*•]\s+', '', s))
        elif s.strip() and cur_title is not None:
            # Plain paragraph under a slide → also a bullet.
            cur_bullets.append(s.strip())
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
    Supports headings (# / ## / ###), bullets (- / *), and paragraphs.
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
        from docx import Document  # noqa: PLC0415
    except ImportError:
        return self._send_json(503, {'error': 'python-docx not installed — run: pip install python-docx'})

    doc = Document()
    for ln in content.splitlines():
        s = ln.rstrip()
        if not s.strip():
            continue
        if s.startswith('### '):
            doc.add_heading(s[4:].strip(), level=3)
        elif s.startswith('## '):
            doc.add_heading(s[3:].strip(), level=2)
        elif s.startswith('# '):
            doc.add_heading(s[2:].strip(), level=1)
        elif re.match(r'^\s*[-*•]\s+', s):
            doc.add_paragraph(re.sub(r'^\s*[-*•]\s+', '', s), style='List Bullet')
        elif re.match(r'^\s*\d+\.\s+', s):
            doc.add_paragraph(re.sub(r'^\s*\d+\.\s+', '', s), style='List Number')
        else:
            doc.add_paragraph(s.strip())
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
        from reportlab.lib.styles import getSampleStyleSheet  # noqa: PLC0415
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer  # noqa: PLC0415
        from xml.sax.saxutils import escape as _xml_escape  # noqa: PLC0415
    except ImportError:
        return self._send_json(503, {'error': 'install either weasyprint+markdown OR reportlab — run: pip install weasyprint markdown  (or)  pip install reportlab'})

    doc = SimpleDocTemplate(str(out_path), pagesize=letter, topMargin=48, bottomMargin=48, leftMargin=48, rightMargin=48)
    styles = getSampleStyleSheet()
    story = []
    for ln in content.splitlines():
        s = ln.rstrip()
        if not s.strip():
            story.append(Spacer(1, 6))
            continue
        # Paragraph() parses its text as reportlab's own small XML markup
        # (<b>, <i>, &entities;, …) — raw note text with an unescaped "&" or
        # "<"/">" silently corrupts instead of erroring: "Q&A" became "Q&A;"
        # and "<TODO>" vanished outright, with doc.build() still succeeding.
        if s.startswith('# '):
            story.append(Paragraph(_xml_escape(s[2:].strip()), styles['Title']))
        elif s.startswith('## '):
            story.append(Paragraph(_xml_escape(s[3:].strip()), styles['Heading2']))
        elif s.startswith('### '):
            story.append(Paragraph(_xml_escape(s[4:].strip()), styles['Heading3']))
        elif re.match(r'^\s*[-*•]\s+', s):
            story.append(Paragraph('• ' + _xml_escape(re.sub(r'^\s*[-*•]\s+', '', s)), styles['BodyText']))
        else:
            story.append(Paragraph(_xml_escape(s.strip()), styles['BodyText']))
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
