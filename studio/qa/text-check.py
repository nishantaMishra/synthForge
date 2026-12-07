"""Meaning-preservation and text lifecycle regressions without model downloads."""
import asyncio
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from aiohttp import web
from docx import Document
from docx.oxml.ns import qn

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from text_pipeline import TextStudio, UnusableEdit, candidate_check, chunks, decode_file, protected


def word_document(body, prolog=''):
    buffer = BytesIO()
    xml = (f'{prolog}<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           f'<w:body>{body}</w:body></w:document>')
    with ZipFile(buffer, 'w', compression=ZIP_DEFLATED) as document:
        document.writestr('word/document.xml', xml)
    return buffer.getvalue()


class PreservationChecks(unittest.TestCase):
    def test_encoding_round_trip(self):
        for encoding, bom in [('utf-8', b''), ('utf-8', b'\xef\xbb\xbf'), ('utf-16-le', b'\xff\xfe'), ('utf-16-be', b'\xfe\xff'), ('cp1252', b'')]:
            source = 'Maria’s schedule\r\n\r\nThe budget is $42.50.\r\n'
            data = bom + source.encode(encoding)
            text, detected, marker = decode_file(data)
            self.assertEqual(text, source)
            self.assertEqual(bytes.fromhex(marker) + text.encode(detected), data)

    def test_facts_qualifications_and_quotes_cannot_change(self):
        source = 'Maria may deliver 42 boxes in June 2025. She said "not yet". See https://example.com/report.'
        for candidate in [source.replace('42', '43'), source.replace('Maria', 'Marie'), source.replace('may', 'will'),
                          source.replace('not yet', 'ready now'), source.replace('/report', '/other')]:
            actual, reason, _ = candidate_check(source, candidate, .5, 'utf-8')
            self.assertEqual(actual, source)
            self.assertTrue(reason)
        source = "Maria can't deliver 42 boxes."
        self.assertEqual(candidate_check(source, source.replace("can't", 'can'), 1, 'utf-8')[0], source)
        source = 'The decrease was 10% and the budget was $42.'
        self.assertEqual(candidate_check(source, source.replace('10%', '10'), 1, 'utf-8')[0], source)
        self.assertEqual(candidate_check(source, source.replace('$42', '42'), 1, 'utf-8')[0], source)

    def test_small_edit_is_allowed_and_structure_is_preserved(self):
        source = 'Maria has planned to deliver 42 boxes in June 2025.\r\n'
        candidate = source.replace('planned', 'scheduled')
        actual, reason, change = candidate_check(source, candidate, .12, 'utf-8')
        self.assertEqual(actual, candidate)
        self.assertFalse(reason)
        self.assertLess(change, .12)
        original = '# Schedule\n- Maria may deliver 42 boxes.\n'
        altered = original.replace('# Schedule\n- ', 'Schedule\n')
        self.assertEqual(candidate_check(original, altered, 1, 'utf-8')[0], original)

    def test_chunks_retain_every_character_and_fenced_code(self):
        source = 'Prose sentence. '*600 + '\r\n\r\n```python\r\nvalue = 42\r\n```\r\n\r\nMore prose.\r\n'
        pieces = chunks(source)
        self.assertEqual(''.join(part for part, editable in pieces), source)
        code = next((part, editable) for part, editable in pieces if 'value = 42' in part)
        self.assertFalse(code[1])
        source = 'Intro.\n\n```python\nvalue = 42\n'
        pieces = chunks(source)
        self.assertEqual(''.join(part for part, editable in pieces), source)
        self.assertFalse(pieces[-1][1], 'An unclosed code fence must remain unchanged')

    def test_mixed_line_endings_and_markdown_hard_breaks(self):
        source = 'Maria has planned to deliver 42 boxes.  \r\nThe team may follow.\nAll records remain.\rFinal note.'
        proposed = source.replace('planned', 'scheduled').replace('\r\n', '\n').replace('\r', '\n').replace('  \n', '\n')
        actual, reason, _ = candidate_check(source, proposed, .12, 'utf-8')
        self.assertFalse(reason)
        self.assertEqual(actual, source.replace('planned', 'scheduled'))

    def test_excessive_edits_and_unencodable_edits_keep_original(self):
        source = 'The plan is clear and the team is ready.'
        self.assertEqual(candidate_check(source, 'The proposal describes a completely different approach.', .12, 'utf-8')[0], source)
        self.assertEqual(candidate_check(source, source + ' 😀', 1, 'cp1252')[0], source)


class LifecycleChecks(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.model_info = {'name': 'fixture', 'size': 100, 'size_vram': 100}
        self.requests = []
        class Response:
            status = 200
            def __init__(self, data): self.data = data
            async def __aenter__(self): return self
            async def __aexit__(self, *args): pass
            def raise_for_status(self): pass
            async def json(self): return self.data
        def post(url, *, json, timeout):
            self.requests.append((url, json))
            return Response({'message': {'content': '{"text":"Fixture", "reason":""}'}})
        def get(url, *, timeout):
            self.assertTrue(url.endswith('/api/ps'))
            return Response({'models': [self.model_info]})
        self.manager = TextStudio(SimpleNamespace(session=SimpleNamespace(post=post, get=get)), self.root)
        self.source = 'Maria has planned to deliver 42 boxes in June 2025.\r\n'
        identifier = str(uuid4())
        directory = self.root / 'data/text/uploads' / identifier
        directory.mkdir(parents=True)
        (directory / 'example.txt').write_bytes(b'\xff\xfe' + self.source.encode('utf-16-le'))
        (directory / 'metadata.json').write_text(json.dumps({'id': identifier, 'filename': 'example.txt', 'encoding': 'utf-16-le', 'bom': 'fffe', 'words': 12}))
        self.report = {'id': str(uuid4()), 'prompt_id': '', 'status': 'queued', 'input_id': identifier, 'model': 'fixture', 'edit_limit': .12, 'nodes': {}}
        self.manager.save(self.report)

    async def asyncTearDown(self):
        await self.manager.close()
        self.temp.cleanup()

    async def run_fixture(self, preserved):
        async def chat(model, instruction, content, schema, tokens):
            if preserved is None:
                raise UnusableEdit('Fixture partial model response')
            if 'text' in schema['properties']:
                return {'text': content.replace('planned', 'scheduled'), 'reason': 'Use a more specific verb.'}
            return {'preserved': preserved, 'reason': 'Fixture semantic assessment'}
        self.manager.chat = chat
        class Detector:
            returncode = 0
            async def communicate(self):
                return json.dumps({'outcome': 'not_detected', 'probability': .25, 'message': 'Fixture estimate'}).encode(), b''
        async def spawn(*args, **kwargs): return Detector()
        with patch('text_pipeline.asyncio.create_subprocess_exec', spawn):
            await self.manager.run(self.report)
        filename = self.root / 'data/text/jobs' / self.report['id'] / self.report['output']['filename']
        return filename.read_bytes()

    async def test_plain_text_review_keeps_original_and_reports_detector_outcome(self):
        data = await self.run_fixture(True)
        self.assertIn(b'Use a more specific verb.', data)
        self.assertIn(self.source.strip().encode(), data)
        self.assertIn(self.source.strip().replace('planned', 'scheduled').encode(), data)
        self.assertEqual(self.manager.input(self.report['input_id'])[1], self.source)
        self.assertEqual(self.report['status'], 'complete')
        self.assertEqual(self.report['output']['filename'], 'example-review.txt')
        self.assertEqual(self.report['output']['flagged_passages'], 1)
        self.assertEqual(self.report['verification']['providers'][0]['outcome'], 'not_detected')

    async def test_review_reports_ollama_placement_and_uses_the_same_setting_for_generation(self):
        for memory, device in [(100, 'GPU'), (40, 'CPU + GPU'), (0, 'CPU')]:
            self.model_info['size_vram'] = memory
            self.assertEqual(await self.manager.model_device('fixture'), device)
        self.model_info['size_vram'] = 100
        with patch('text_pipeline.TEXT_GPU_LAYERS', -1):
            await self.manager.chat('fixture', 'Review', 'Fixture', {}, 32)
            await self.run_fixture(True)
        self.assertEqual(self.report['nodes']['text-model']['details']['device'], 'GPU')
        self.assertEqual([payload['options']['num_gpu'] for _, payload in self.requests], [-1, -1])

    async def upload_word(self, data):
        field = SimpleNamespace(name='file', filename='Report.DOCX', read_chunk=AsyncMock(side_effect=[data, b'']))
        request = SimpleNamespace(multipart=AsyncMock(return_value=SimpleNamespace(next=AsyncMock(return_value=field))))
        return json.loads((await self.manager.upload(request)).text)

    async def test_word_review_anchors_comments_and_preserves_text_and_formatting(self):
        original = Document()
        paragraph = original.add_paragraph()
        paragraph.add_run('Maria has planned to deliver ').bold = True
        paragraph.add_run('42 boxes in June 2025.')
        cell = original.add_table(rows=1, cols=1).cell(0, 0)
        cell.text = 'Résumé\tUpdate\nReady.'
        original.add_comment(cell.paragraphs[0].runs, 'Existing feedback', author='Prior reviewer')
        buffer = BytesIO()
        original.save(buffer)
        document = buffer.getvalue()
        upload = await self.upload_word(document)
        self.source = 'Maria has planned to deliver 42 boxes in June 2025.\n\nRésumé\tUpdate\nReady.'
        self.assertEqual(upload['filename'], 'Report.DOCX')
        self.assertEqual(upload['text'], self.source)
        restored = await self.manager.get_input(SimpleNamespace(match_info={'identifier': upload['id']}))
        self.assertEqual(json.loads(restored.text), upload)
        self.assertEqual((self.root / 'data/text/uploads' / upload['id'] / 'Report.DOCX').read_bytes(), document)
        self.report['input_id'] = upload['id']
        reviewed = Document(BytesIO(await self.run_fixture(True)))
        self.assertEqual(self.report['status'], 'complete')
        self.assertEqual(self.report['output']['filename'], 'Report-review.docx')
        self.assertEqual(reviewed.paragraphs[0].text, paragraph.text)
        self.assertTrue(reviewed.paragraphs[0].runs[0].bold)
        self.assertEqual(reviewed.tables[0].cell(0, 0).text, cell.text)
        self.assertEqual(reviewed.comments.get(0).text, 'Existing feedback')
        self.assertIn(paragraph.text.replace('planned', 'scheduled'), reviewed.comments.get(1).text)
        for tag in ('commentRangeStart', 'commentRangeEnd', 'commentReference'):
            marker = next(reviewed.paragraphs[0]._p.iter(qn(f'w:{tag}')))
            self.assertEqual(marker.get(qn('w:id')), '1')
        preview = await self.manager.preview(SimpleNamespace(match_info={'identifier': self.report['id']}))
        self.assertEqual(json.loads(preview.text), {'flagged_passages': 1})

    async def test_word_upload_rejects_invalid_and_empty_documents(self):
        for document, message in [(b'Invalid ZIP', 'valid, unprotected .docx'),
                                  (word_document('', '<!DOCTYPE w:document>'), 'valid, unprotected .docx'),
                                  (word_document('<w:p/>'), 'no readable body text')]:
            with self.subTest(message=message):
                with self.assertRaises(web.HTTPBadRequest) as caught:
                    await self.upload_word(document)
                self.assertIn(message, caught.exception.text)

    async def test_semantic_rejection_retains_original(self):
        data = await self.run_fixture(False)
        self.assertNotIn(b'scheduled', data)
        self.assertEqual(self.report['output']['flagged_passages'], 0)
        self.assertEqual(len(self.report['nodes']['text-meaning']['details']['omitted_suggestions']), 1)

    async def test_partial_model_output_cannot_truncate_the_file(self):
        data = await self.run_fixture(None)
        self.assertIn(b'Passages flagged: 0', data)
        self.assertEqual(self.report['status'], 'complete')
        self.assertEqual(self.report['output']['flagged_passages'], 0)

    async def test_cancellation_while_queued(self):
        self.manager.reports[self.report['id']] = self.report
        await self.manager.lock.acquire()
        self.manager.tasks[self.report['id']] = asyncio.create_task(self.manager.run(self.report))
        await asyncio.sleep(0)
        await self.manager.cancel(SimpleNamespace(match_info={'identifier': self.report['id']}))
        self.manager.lock.release()
        self.assertEqual(self.report['status'], 'cancelled')
        self.assertNotIn('output', self.report)


if __name__ == '__main__': unittest.main()
