"""Document zone of the lake: validation, text extraction, content hash, storage, retention."""
import hashlib
import io
import os
import re

from pypdf import PdfReader

import config
from errors import WorkflowError

MAX_BYTES = 5_000_000
# Text read from the text layer of a PDF or a text file has no recognition errors.  The model was
# trained on OCR confidences up to 0.99, so this upper bound is used instead of 1.
TEXT_LAYER_CONFIDENCE = 0.99


class Extracted:
    def __init__(self, data, filename):
        if not data:
            raise WorkflowError('The document is empty.')
        if len(data) > MAX_BYTES:
            raise WorkflowError('The document is larger than 5 MB.')
        self.data, self.sha256 = data, hashlib.sha256(data).hexdigest()
        if data[:5] == b'%PDF-':
            self.mime, self.ext = 'application/pdf', 'pdf'
            try:
                pages = PdfReader(io.BytesIO(data)).pages
                self.text, self.pages = '\n'.join(p.extract_text() or '' for p in pages), len(pages)
            except Exception as ex:
                raise WorkflowError('The PDF file cannot be read.') from ex
        else:
            self.mime, self.ext, self.pages = 'text/plain', 'txt', 1
            try:
                self.text = data.decode('utf-8-sig')
            except UnicodeDecodeError as ex:
                raise WorkflowError('Only PDF files with a text layer and UTF-8 text files are accepted.') from ex
        self.text = re.sub(r'\s+', ' ', self.text).strip()
        if len(re.findall(r'[A-Za-z]{2,}', self.text)) < 3:
            raise WorkflowError('No text was found. A scanned page must first be processed by OCR.')
        self.confidence, self.filename = TEXT_LAYER_CONFIDENCE, os.path.basename(filename or 'document')[:100]


def path_of(storageuri):
    p = (config.DOCUMENTS / storageuri.removeprefix('documents/')).resolve()
    if config.DOCUMENTS.resolve() not in p.parents:
        raise WorkflowError('Invalid storage location.')
    return p


def store(contractnumber, doc):
    """Write the file and its text next to each other; the name is the content hash."""
    uri = f'documents/{contractnumber}/{doc.sha256}.{doc.ext}'
    target = path_of(uri)
    target.parent.mkdir(parents=True, exist_ok=True)
    for p, data in ((target, doc.data), (target.with_suffix('.ocr.txt'), doc.text.encode('utf-8'))):
        tmp = p.with_name(p.name + '.tmp')
        tmp.write_bytes(data)
        os.replace(tmp, p)
    return uri


def read_text(document):
    """Text of a stored document, after checking that the file was not changed."""
    p = path_of(document.storageuri)
    if hashlib.sha256(p.read_bytes()).hexdigest() != document.sha256.strip():
        raise WorkflowError(f'Document {document.documentid}: the content does not match its SHA-256 hash.')
    return p.with_suffix('.ocr.txt').read_text(encoding='utf-8')


def delete(storageuri):
    p = path_of(storageuri)
    p.unlink(missing_ok=True)
    p.with_suffix('.ocr.txt').unlink(missing_ok=True)
