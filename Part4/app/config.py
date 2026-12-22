"""Settings of the PolicyFlow application (environment variables override the defaults)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]            # Part4/
REPO = ROOT.parent
PART2, PART3_ML = REPO / 'Part2', REPO / 'Part3' / 'ml'

RUNTIME = Path(os.environ.get('P4_RUNTIME', ROOT / 'runtime')).resolve()
DOCUMENTS = RUNTIME / 'documents'                     # document zone of the lake
INBOX = RUNTIME / 'inbox'                             # files dropped here are ingested automatically
TRAINING = RUNTIME / 'training'                       # labelled corpus of Part III (working copy)
SEED_ODS = PART2 / 'ods_demo.sqlite'                  # Part II operational database with the lake data

MONITOR_SECONDS = int(os.environ.get('P4_MONITOR_SECONDS', '60'))
MIN_NEW_LABELS = int(os.environ.get('P4_MIN_NEW_LABELS', '20'))    # new outcomes that start a retraining
PORT = int(os.environ.get('P4_PORT', '8765'))


def database_url():
    """SQLite file by default; P4_DATABASE_URL selects PostgreSQL (Supabase). The password can
    be left out of the URL: libpq then reads it from the PGPASSWORD environment variable."""
    url = os.environ.get('P4_DATABASE_URL') or f"sqlite:///{(RUNTIME / 'ods.sqlite').as_posix()}"
    for prefix in ('postgresql://', 'postgres://'):
        if url.startswith(prefix):
            url = 'postgresql+psycopg://' + url[len(prefix):]
    return url
