"""Every test session uses its own runtime folder and database; the project data are not touched.

    python -m pytest Part4/tests                                   SQLite
    set TEST_DATABASE_URL=postgresql://...  then the same command   PostgreSQL (a disposable copy of Part III)
"""
import os
import sys
import tempfile
from pathlib import Path

import pytest

os.environ['P4_RUNTIME'] = tempfile.mkdtemp(prefix='p4_test_')
os.environ['P4_DATABASE_URL'] = os.environ.get('TEST_DATABASE_URL', '')
os.environ['P4_MIN_NEW_LABELS'] = '10'
sys.path[:0] = [str(Path(__file__).resolve().parents[1] / d) for d in ('app', 'tools')]

import db  # noqa: E402
import pipeline  # noqa: E402
import services  # noqa: E402

SEVERE = (b'Body mass index above thirty five. Chronic obstructive pulmonary disease. Hospitalisation for chest pain. '
          b'History of type two diabetes managed with metformin. Irregular sleep night shift. Father died of myocardial infarction.')
HEALTHY = b'Routine physical examination unremarkable. No family history of chronic disease. Denies tobacco use.'


@pytest.fixture(scope='session', autouse=True)
def application():
    db.migrate()
    pipeline.register_baseline()
    yield
    db.dispose()


@pytest.fixture
def form():
    p = next(p for p in services.plans() if p.plancode == 'CI-100')
    return {'product': str(p.productid), 'riders': [], 'coverage': '50000', 'payment': 'Quarterly', 'first': 'Alex',
            'last': 'Sample', 'gender': 'M', 'zip': '37725', 'dob': '1957-03-15'}


@pytest.fixture
def quote(form):
    return lambda text=SEVERE, **kw: services.create_quote({**form, **kw}, text, 'questionnaire.txt')
