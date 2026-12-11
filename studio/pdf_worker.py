"""Extract and revise PDF text in the isolated PDF runtime."""
from collections import Counter
from io import BytesIO
from itertools import chain
import json
from pathlib import Path
import re
import sys

import pymupdf as pdf
from fontTools.ttLib import TTFont, TTLibError, newTable
from fontTools.ttLib.tables._c_m_a_p import CmapSubtable

TEXT_FLAGS = pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES
STANDARD_FONTS = {name: alias for alias, name in pdf.Base14_fontdict.items()
                  if name not in ('Symbol', 'ZapfDingbats')}


def is_content_credential(spec):
    return pdf.mupdf.pdf_to_name(pdf.mupdf.pdf_dict_gets(spec, 'AFRelationship')) == 'C2PA_Manifest'


def clean_attachment_tree(native, node, visited, *, root=False):
    """Remove credential entries while keeping other names and tree limits."""
    m = pdf.mupdf
    xref = m.pdf_to_num(node)
    if xref and xref in visited:
        raise ValueError('The PDF attachment name tree is invalid.')
    if xref:
        visited.add(xref)

    names = m.pdf_dict_gets(node, 'Names')
    kids = m.pdf_dict_gets(node, 'Kids')
    removed = False
    for index in range(m.pdf_array_len(names) - 1, 0, -2):
        if is_content_credential(m.pdf_array_get(names, index)):
            m.pdf_array_delete(names, index)
            m.pdf_array_delete(names, index - 1)
            removed = True

    for index in reversed(range(m.pdf_array_len(kids))):
        child = m.pdf_array_get(kids, index)
        changed, has_entries = clean_attachment_tree(native, child, visited)
        if changed:
            removed = True
            if not has_entries:
                m.pdf_array_delete(kids, index)

    size = m.pdf_array_len(names)
    kid_count = m.pdf_array_len(kids)
    if removed and (size or kid_count) and not root:
        if size:
            first, last = m.pdf_array_get(names, 0), m.pdf_array_get(names, size - 2)
        else:
            first_child = m.pdf_dict_gets(m.pdf_array_get(kids, 0), 'Limits')
            last_child = m.pdf_dict_gets(m.pdf_array_get(kids, kid_count - 1), 'Limits')
            first, last = m.pdf_array_get(first_child, 0), m.pdf_array_get(last_child, 1)
        limits = m.pdf_new_array(native, 2)
        m.pdf_array_push(limits, first)
        m.pdf_array_push(limits, last)
        m.pdf_dict_puts(node, 'Limits', limits)
    return removed, bool(size or kid_count)


def remove_content_credentials(document, destination):
    m = pdf.mupdf
    native = m.pdf_document_from_fz_document(document.this)
    catalog = m.pdf_dict_gets(m.pdf_trailer(native), 'Root')
    names = m.pdf_dict_gets(catalog, 'Names')
    attachments = m.pdf_dict_gets(names, 'EmbeddedFiles')
    removed, has_attachments = clean_attachment_tree(native, attachments, set(), root=True)
    if removed and not has_attachments:
        m.pdf_dict_dels(names, 'EmbeddedFiles')
        if not m.pdf_dict_len(names):
            m.pdf_dict_dels(catalog, 'Names')

    for xref in range(1, document.xref_length()):
        if document.xref_get_key(xref, 'AF')[0] == 'null':
            continue
        owner = m.pdf_load_object(native, xref)
        associated = m.pdf_dict_gets(owner, 'AF')
        if m.pdf_is_array(associated):
            count = m.pdf_array_len(associated)
            for index in reversed(range(count)):
                if is_content_credential(m.pdf_array_get(associated, index)):
                    m.pdf_array_delete(associated, index)
                    removed = True
            if count and not m.pdf_array_len(associated):
                m.pdf_dict_dels(owner, 'AF')
        elif is_content_credential(associated):
            m.pdf_dict_dels(owner, 'AF')
            removed = True

    if removed:
        # Save a fresh file so removed manifest streams and prior revisions are discarded.
        document.save(destination, garbage=1, raise_on_repair=True)
        with pdf.open(destination) as cleaned:
            if any(cleaned.xref_get_key(xref, 'AFRelationship') == ('name', '/C2PA_Manifest')
                   for xref in range(1, cleaned.xref_length())):
                destination.unlink()
                raise ValueError('The PDF has a Content Credentials reference that could not be removed.')
    return {'credentials_removed': removed}


def read_document(document):
    if document.needs_pass or document.metadata.get('encryption'):
        raise ValueError('Choose an unencrypted PDF.')
    signatures = document.get_sigflags()
    if signatures > 0 and signatures & 1:
        raise ValueError('Choose an unsigned PDF. Revising a signed PDF would invalidate the signature.')
    if document.page_count > 300:
        raise ValueError('Choose a PDF with up to 300 pages.')
    text = '\n\n'.join(page.get_text(sort=True).strip() for page in document).strip()
    if not text:
        raise ValueError('This PDF has no readable text. Export a PDF with selectable text before uploading.')
    if len(text.encode('utf-8')) > 2 * 1024**2:
        raise ValueError('The extracted PDF text is larger than 2 MB.')
    return text


def page_blocks(page):
    return [block['lines'] for block in page.get_text('dict', flags=TEXT_FLAGS, sort=True)['blocks']]


def embedded_fonts(page):
    fonts = {}
    for xref, extension, _, name, *_ in page.get_fonts():
        if extension in ('ttf', 'otf', 'cff'):
            fonts.setdefault(name.split('+')[-1], set()).add(xref)
    return fonts


def restore_font_cmap(buffer, name, page):
    # Subsets embedded with a PDF ToUnicode map can omit the font's own cmap.
    # Reuse the PDF's observed Unicode-to-glyph mapping and preserve glyph IDs.
    with TTFont(BytesIO(buffer)) as font:
        if 'cmap' in font and font.getBestCmap():
            return buffer
        glyphs = font.getGlyphOrder()
        cmap = {}
        for span in page.get_texttrace():
            if span['font'].split('+')[-1] == name:
                for codepoint, glyph, *_ in span['chars']:
                    if 0 < glyph < len(glyphs) and 0 <= codepoint <= 0x10ffff and codepoint != 0xfffd:
                        if cmap.setdefault(codepoint, glyphs[glyph]) != glyphs[glyph]:
                            return buffer
        if not cmap:
            return buffer
        table = CmapSubtable.newSubtable(12)
        table.platformID, table.platEncID, table.language, table.cmap = 3, 10, 0, cmap
        font['cmap'] = newTable('cmap')
        font['cmap'].tableVersion, font['cmap'].tables = 0, [table]
        output = BytesIO()
        font.save(output)
        return output.getvalue()


def find_font(page, name, fonts, cache):
    xrefs = fonts.get(name, ())
    if len(xrefs) == 1:
        xref = next(iter(xrefs))
        if xref not in cache:
            try:
                _, extension, _, buffer = page.parent.extract_font(xref)
                if extension == 'ttf':
                    buffer = restore_font_cmap(buffer, name, page)
                cache[xref] = pdf.Font(fontbuffer=buffer)
            except (RuntimeError, ValueError, TTLibError):
                cache[xref] = None
        return cache[xref]
    if not xrefs and name in STANDARD_FONTS:
        return pdf.Font(fontname=STANDARD_FONTS[name])
    return None


def line_key(line):
    return ' '.join(''.join(span['text'] for span in line['spans']).split())


def passages(page):
    annotations = list(page.annots())
    if page.rotation or any(annot.type[0] == pdf.PDF_ANNOT_REDACT for annot in annotations):
        return
    blocks = page_blocks(page)
    lines = list(chain.from_iterable(blocks))
    protected = [pdf.Rect(link['from']) for link in page.get_links()]
    protected.extend(annot.rect for annot in annotations)
    protected.extend(widget.rect for widget in page.widgets())
    protected.extend(pdf.Rect(image['bbox']) for image in page.get_image_info())
    fonts = embedded_fonts(page)
    cache = {}
    for block in blocks:
        text = '\n'.join(line_key(line) for line in block)
        if len(text.split()) < 8 or len(text) > 3000:
            continue
        parts = []
        for line in block:
            if line['dir'] != (1.0, 0.0) or len(line['spans']) != 1:
                break
            span = line['spans'][0]
            bounds = pdf.Rect(span['bbox'])
            if (span.get('alpha') != 255 or not span.get('char_flags', 0) & 16 or bounds.is_empty
                    or span['text'].strip() != line_key(line)
                    or not page.rect.contains(bounds)
                    or any(bounds.intersects(rect) for rect in protected)):
                break
            # A thin band through the glyphs avoids cutting neighboring lines with tall font boxes.
            baseline = span['origin'][1] - span['size'] * .25
            removal = pdf.Rect(bounds.x0 - .1, baseline - .1, bounds.x1 + .1, baseline + .1)
            if any(removal.intersects(pdf.Rect(other['bbox'])) for other in lines if other is not line):
                break
            font = find_font(page, span['font'].split('+')[-1], fonts, cache)
            if font is None:
                break
            parts.append((span, bounds, removal, font))
        else:
            yield text, parts


def replacement(page, part, text):
    span, bounds, removal, font = part
    if not text or any(not font.has_glyph(ord(char), fallback=False) for char in text):
        return None
    width = font.text_length(text, fontsize=span['size'])
    if not width or bounds.width < .9 * width:
        return None
    origin = pdf.Point(span['origin'])
    writer = pdf.TextWriter(page.rect)
    writer.append(origin, text, font=font, fontsize=span['size'])
    return removal, writer, pdf.sRGB_to_pdf(span['color']), (origin, pdf.Matrix(min(1, bounds.width / width), 1))


def revise(document, destination, edits):
    index, applied = 0, 0
    expected = {}
    for page in document:
        pending = []
        original = Counter(line_key(line) for line in chain.from_iterable(page_blocks(page)))
        for text, parts in passages(page):
            candidate = edits.get(str(index), text).split('\n')
            index += 1
            source = text.split('\n')
            if len(candidate) != len(source):
                continue
            changes = [(old, new, replacement(page, part, new))
                       for part, old, new in zip(parts, source, candidate) if old != new]
            if changes and all(change is not None for _, _, change in changes):
                for old, new, change in changes:
                    original[old] -= 1
                    original[new] += 1
                    pending.append(change)
                applied += 1
        if pending:
            for rect, *_ in pending:
                page.add_redact_annot(rect, fill=False, cross_out=False)
            page.apply_redactions(images=pdf.PDF_REDACT_IMAGE_NONE, graphics=pdf.PDF_REDACT_LINE_ART_NONE)
            for _, writer, color, morph in pending:
                writer.write_text(page, color=color, morph=morph)
            expected[page.number] = +original
    if not applied:
        return {'applied': 0}

    document.save(destination, garbage=1, deflate=True, raise_on_repair=True)
    with pdf.open(destination) as revised:
        for number, lines in expected.items():
            if Counter(line_key(line) for line in chain.from_iterable(page_blocks(revised[number]))) != lines:
                destination.unlink()
                return {'applied': 0, 'layout_failed': True}
        return {'applied': applied, 'text': read_document(revised)}


def main():
    action, source, *args = sys.argv[1:]
    with open(source, 'rb') as stream:
        if b'%PDF-' not in stream.read(1024):
            raise ValueError('Choose a valid PDF file.')
    with pdf.open(source, filetype='pdf') as document:
        if action == 'read':
            result = {'text': read_document(document), 'pages': document.page_count}
        elif action == 'prepare':
            result = {'passages': [text for page in document for text, _ in passages(page)]}
        elif action == 'clean':
            read_document(document)
            result = remove_content_credentials(document, Path(args[0]))
        else:
            result = revise(document, Path(args[0]), json.load(sys.stdin))
    print(json.dumps(result))


if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, ValueError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
