"""Make a review copy with native comments anchored to body paragraphs."""
import re
from shutil import copyfile
from zipfile import ZipFile

from docx import Document
from docx.oxml.ns import qn
from docx.opc.exceptions import PackageNotFoundError
from docx.text.paragraph import Paragraph
from docx.text.run import Run
from lxml.etree import LxmlError

MAX_UNPACKED_BYTES = 64 * 1024**2
INVALID_XML_TEXT = re.compile(r'[^\x09\x0a\x0d\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]')


class WordReview:
    def __init__(self, path):
        self.path = path
        with ZipFile(path) as package:
            if sum(part.file_size for part in package.infolist()) > MAX_UNPACKED_BYTES:
                raise ValueError('This Word document expands beyond the review size limit.')
        try:
            self.document = Document(path)
        except (LxmlError, PackageNotFoundError) as error:
            raise ValueError('The Word package could not be opened for comments.') from error
        self.paragraphs = []
        for element in self.document.element.body.iter(qn('w:p')):
            paragraph = Paragraph(element, self.document)
            runs = []
            for item in paragraph.iter_inner_content():
                runs.extend([item] if isinstance(item, Run) else item.runs)
            runs = [run for run in runs if run.text]
            if runs:
                self.paragraphs.append((paragraph.text, runs))

    def save(self, path, notes):
        if not notes:
            copyfile(self.path, path)
            return
        for index, comments in notes.items():
            _, runs = self.paragraphs[index]
            text = INVALID_XML_TEXT.sub('', '\n\n'.join(comments))
            self.document.add_comment(runs, text=text, author='Synth Forge', initials='SF')
        self.document.save(path)
