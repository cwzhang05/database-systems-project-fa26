"""
Deploy the Part III physical design and model results to the Part II database
(Supabase PostgreSQL 17 for this submission; any PostgreSQL 15+ works).

    pip install "psycopg[binary]"
    $env:PGPASSWORD = '<database password>'
    python cloud/deploy_part3.py "host=<host> port=5432 dbname=postgres user=<user> sslmode=require"

    optional, to copy the ML files into the lake (Supabase Storage bucket "ml"):
    $env:SUPABASE_URL = 'https://<project-ref>.supabase.co'; $env:SUPABASE_KEY = '<secret key>'

Steps
    1. check that the Part II schema and lake data are loaded
    2. schema/04_physical_design.sql            in ONE transaction
    3. schema/05_ml_results.sql                 in ONE transaction (\\copy -> COPY FROM STDIN)
    4. schema/07_cloud_analytics.sql            in ONE transaction: the county model is
       prepared, trained, validated and applied inside the database
    5. schema/06_maintenance_verification.sql   statement by statement (autocommit);
       all output is written to cloud/part3_verification.txt
    6. county dashboard query: base tables vs materialized view (server time, median of 5)
    7. Supabase only: no REST API access to the tables
    8. if SUPABASE_URL / SUPABASE_KEY are set: upload ml/ files to the bucket "ml"
The password and key are read from the environment and never printed.
"""
import json
import os
import re
import sys
import time
import urllib.parse
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / 'schema'
OUT = ROOT / 'cloud' / 'part3_verification.txt'
log_lines = []

# objects of an earlier trial deployment of this project; removed if present so
# that the database contains exactly the design described in the report
TRIAL_OBJECTS = [
    'DROP MATERIALIZED VIEW IF EXISTS mv_underwriting_queue CASCADE',
    'DROP MATERIALIZED VIEW IF EXISTS mv_county_risk_summary CASCADE',
    'DROP VIEW IF EXISTS v_party_masked CASCADE',
    'DROP TABLE IF EXISTS party_pii CASCADE',
    'DROP SCHEMA IF EXISTS audit CASCADE',
    'DROP SCHEMA IF EXISTS ml CASCADE',
    'DROP INDEX IF EXISTS ix_contract_quoted_pending',
    'DROP INDEX IF EXISTS ix_claim_benefit_cover',
    'DROP INDEX IF EXISTS ix_claim_open',
    'DROP INDEX IF EXISTS brin_claim_date',
    'DROP INDEX IF EXISTS ix_document_ocr_trgm',
    'DROP INDEX IF EXISTS ix_observation_indicator_year_county',
    'DROP STATISTICS IF EXISTS st_obs_indicator_year',
    'DROP STATISTICS IF EXISTS st_party_zip_type',
    'DROP STATISTICS IF EXISTS st_claim_status_date',
    'DROP FUNCTION IF EXISTS enforce_quote_retention() CASCADE',
]


def log(text=''):
    print(text)
    log_lines.append(text)


def fmt(cur):
    """Format the current result set as a plain-text table."""
    if cur.description is None:
        return f'({cur.statusmessage})'
    cols = [d.name for d in cur.description]
    rows = [['' if v is None else str(v) for v in r] for r in cur.fetchall()]
    if cols == ['QUERY PLAN']:
        return '\n'.join(r[0] for r in rows)
    w = [max([len(c)] + [len(r[i]) for r in rows]) for i, c in enumerate(cols)]
    line = lambda vals: '  '.join(v.ljust(w[i]) for i, v in enumerate(vals)).rstrip()
    return '\n'.join([line(cols), line(['-' * x for x in w])] + [line(r) for r in rows] +
                     [f'({len(rows)} rows)'])


def statements(sql):
    """Split a file without $$ blocks into statements (semicolon at the end of a line)."""
    sql = re.sub(r'^\s*--.*$', '', sql, flags=re.M)
    return [s.strip() for s in re.split(r';\s*$', sql, flags=re.M) if s.strip()]


def run_with_copies(cur, sql):
    """Run SQL text whose \\copy lines are streamed from local files."""
    parts = re.split(r"^\\copy\s+([\w.]+(?:\s*\([^)]*\))?)\s+FROM\s+'([^']+)'.*$", sql, flags=re.M)
    for i in range(0, len(parts), 3):
        chunk = parts[i]
        if re.search(r'^\s*[^-\s]', chunk, re.M):
            cur.execute(chunk)
        if i + 2 < len(parts):
            target, path = parts[i + 1], parts[i + 2]
            with cur.copy(f'COPY {target} FROM STDIN WITH (FORMAT csv, HEADER true)') as cp:
                cp.write((ROOT / path).read_bytes())
            log(f'      loaded {path}')


def upload_artefacts():
    base, key = os.environ.get('SUPABASE_URL', '').rstrip('/'), os.environ.get('SUPABASE_KEY', '')
    if not base or not key:
        log('[8/8] SUPABASE_URL / SUPABASE_KEY not set: ML files not uploaded to Storage')
        return
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from upload_storage import CHUNK, request, upload_resumable   # Part II helper (standard library)
    api = base + '/storage/v1'
    status, text, _ = request('POST', api + '/bucket', key,
                              json.dumps({'id': 'ml', 'name': 'ml', 'public': False}).encode())
    if status >= 300 and 'already exists' not in text.lower() and 'duplicate' not in text.lower():
        sys.exit(f'could not create bucket ml (HTTP {status}): {text}')
    ctypes = {'.csv': 'text/csv', '.json': 'application/json', '.png': 'image/png',
              '.pkl': 'application/octet-stream'}
    n = size = 0
    for folder in ('lake_results', 'lake_figures', 'results', 'figures', 'models', 'data'):
        for p in sorted((ROOT / 'ml' / folder).glob('*')):
            if not p.is_file():
                continue
            name = f'{folder}/{p.name}'
            data = p.read_bytes()
            ctype = ctypes.get(p.suffix, 'application/octet-stream')
            if len(data) > CHUNK:
                status, text = upload_resumable(api, key, 'ml', name, data, ctype)
            else:
                url = f'{api}/object/ml/' + urllib.parse.quote(name, safe='/')
                status, text, _ = request('POST', url, key, data, ctype, upsert=True)
            if status >= 300:
                sys.exit(f'upload of ml/{name} failed (HTTP {status}): {text}')
            n += 1
            size += len(data)
    log(f'[8/8] uploaded {n} ML files ({size / 1e6:.1f} MB) to Storage bucket "ml" (private)')


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    if len(args) != 1:
        sys.exit(__doc__)
    with psycopg.connect(args[0]) as con:
        v = con.info.server_version
        log(f'Part III deployment - {time.strftime("%Y-%m-%d %H:%M:%S")}')
        log(f'connected to {con.info.host}, PostgreSQL {v // 10000}.{v % 10000}, database {con.info.dbname}')
        with con.cursor() as cur:
            cur.execute("SELECT to_regclass('public.county'), to_regclass('public.indicatorobservation')")
            if None in cur.fetchone():
                sys.exit('Part II schema not found: load it first (Part II cloud/load_postgres.py).')
            cur.execute('SELECT (SELECT count(*) FROM county), (SELECT count(*) FROM indicatorobservation)')
            c, o = cur.fetchone()
            log(f'[1/8] Part II found: {c:,} counties, {o:,} indicator observations')
            for st in TRIAL_OBJECTS:
                cur.execute(st)
            cur.execute((SCHEMA / '04_physical_design.sql').read_text(encoding='utf8'))
            con.commit()
            log('[2/8] 04_physical_design.sql applied (one transaction)')
            run_with_copies(cur, (SCHEMA / '05_ml_results.sql').read_text(encoding='utf8'))
            con.commit()
            log('[3/8] 05_ml_results.sql applied (one transaction)')
            t0 = time.perf_counter()
            cur.execute((SCHEMA / '07_cloud_analytics.sql').read_text(encoding='utf8'))
            con.commit()
            cur.execute("SELECT trainrows, metricvalue FROM ml.model_registry "
                        "WHERE modelversion = 'county-diab-cloud-v1.0'")
            rows, r2 = cur.fetchone()
            con.commit()
            log(f'[4/8] 07_cloud_analytics.sql applied (one transaction, {time.perf_counter() - t0:.1f} s): '
                f'county model trained in the database on {rows:,} counties, R2 (held-out states) {r2}')

        con.autocommit = True
        log('[5/8] 06_maintenance_verification.sql')
        with con.cursor() as cur:
            for st in statements((SCHEMA / '06_maintenance_verification.sql').read_text(encoding='utf8')):
                t0 = time.perf_counter()
                cur.execute(st)
                ms = (time.perf_counter() - t0) * 1000
                log('\n> ' + ' '.join(st.split())[:170] + f'   [{ms:.0f} ms]')
                log(fmt(cur))

            base_q = """SELECT co.countyfips, co.countyname,
                               max(o.value) FILTER (WHERE o.indicatorid = 'PLACES_DIABETES'),
                               max(o.value) FILTER (WHERE o.indicatorid = 'PLACES_OBESITY'),
                               max(o.value) FILTER (WHERE o.indicatorid = 'PLACES_CSMOKING'),
                               max(r.risk_tier)
                        FROM county co
                        JOIN indicatorobservation o ON o.countyfips = co.countyfips
                        LEFT JOIN ml.county_risk_score r ON r.countyfips = co.countyfips
                                                         AND r.modelversion = 'county-diab-cloud-v1.0'
                        WHERE co.statecode = 'GA' GROUP BY co.countyfips, co.countyname"""
            mv_q = """SELECT countyfips, countyname, diabetes_pct, obesity_pct, smoking_pct, risk_tier
                      FROM mv_county_risk_profile WHERE statecode = 'GA'"""
            res = {}
            for label, q in (('base tables', base_q), ('materialized view', mv_q)):
                times = []
                for _ in range(5):
                    cur.execute('EXPLAIN (ANALYZE, FORMAT JSON) ' + q)
                    times.append(cur.fetchone()[0][0]['Execution Time'])
                res[label] = sorted(times)[2]
            log('\n[6/8] county dashboard query for one state (server execution time, median of 5):')
            for k, ms in res.items():
                log(f'      {k:<18} {ms:8.2f} ms')
            log(f"      speed-up           {res['base tables'] / res['materialized view']:8.1f} x")

            cur.execute("SELECT string_agg(rolname, ', ') FROM pg_roles WHERE rolname IN ('anon', 'authenticated')")
            api_roles = cur.fetchone()[0]
            if api_roles:
                for schema in ('public', 'ml'):
                    cur.execute(f'REVOKE ALL ON ALL TABLES IN SCHEMA {schema} FROM {api_roles}')
                    cur.execute(f'REVOKE ALL ON ALL SEQUENCES IN SCHEMA {schema} FROM {api_roles}')
                cur.execute(f'REVOKE USAGE ON SCHEMA ml FROM {api_roles}')
                log(f'[7/8] revoked REST API access for roles: {api_roles} (schemas public, ml)')
            else:
                log('[7/8] no Supabase API roles on this server: nothing to revoke')
    upload_artefacts()
    OUT.write_text('\n'.join(log_lines) + '\n', encoding='utf8')
    print(f'\nsaved {OUT}')


if __name__ == '__main__':
    main()
