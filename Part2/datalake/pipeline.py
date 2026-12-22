"""
Insurance health data lake pipeline (Project Part 2).

What it does
    Builds the small data lake of the report (Section 2) and the demo operational database.
    Every processing step is in this one file; each step can be run on its own:

    python pipeline.py ingest      # download sources into raw/ (immutable, partitioned by ingest date)
    python pipeline.py transform   # raw -> cleansed (typed Parquet) -> curated (county-level facts)
    python pipeline.py documents   # create sample internal claim documents in documents/
    python pipeline.py load        # build the ODS demo database (SQLite) from the logical schema and load curated data
    python pipeline.py all         # all four steps in this order

Lake layout (folders next to this file)
    _catalog/catalog.json     configuration: sources, datasets + URLs, indicators, risk factors, diseases
    _catalog/datasets.jsonl   lineage log, one JSON record per produced file (becomes the Dataset table)
    raw/        exact copies of the downloads              (never modified)
    cleansed/   typed, de-duplicated Parquet               (one file per dataset version)
    curated/    business-ready tables keyed by FIPS / ZIP  (loaded into the database)
    documents/  unstructured files (synthetic samples)     (referenced by the Document table)

Lineage
    Every step writes lineage records (Dataset rows with SHA-256 and parent dataset) to _catalog/datasets.jsonl,
    so every value in the database can be traced back to the exact downloaded file.

Scope
    The pipeline only collects, cleans and links data. It computes no statistics, trends or scores
    (the assignment says not to generate insights in Part II).

Standard library + pandas/pyarrow only (matplotlib for the sample documents). Paths are relative to this file's folder.
"""
import datetime as dt, hashlib, io, json, os, re, sqlite3, sys, urllib.request, zipfile
from pathlib import Path

import pandas as pd

# ---------------------------------------------------------------- configuration
LAKE = Path(__file__).resolve().parent                                          # the datalake/ folder
CAT = json.loads((LAKE / '_catalog' / 'catalog.json').read_text(encoding='utf8'))  # sources, datasets, mappings
LOG = LAKE / '_catalog' / 'datasets.jsonl'                                     # append-only lineage log
SCHEMA = LAKE.parent / 'schema' / '01_logical_schema.sql'                      # DDL used to build the demo ODS
TODAY = dt.date.today().isoformat()                                            # ingest date used in folder names
UA = {'User-Agent': 'nyu-db-course-project/1.0'}                              # identify the client politely

# State FIPS code -> (postal abbreviation, name). Used to build StateRef, to map county FIPS
# prefixes to states, and to translate EPA state names to abbreviations.
STATES = {  # FIPS -> (abbr, name)
 '01':('AL','Alabama'),'02':('AK','Alaska'),'04':('AZ','Arizona'),'05':('AR','Arkansas'),'06':('CA','California'),
 '08':('CO','Colorado'),'09':('CT','Connecticut'),'10':('DE','Delaware'),'11':('DC','District of Columbia'),
 '12':('FL','Florida'),'13':('GA','Georgia'),'15':('HI','Hawaii'),'16':('ID','Idaho'),'17':('IL','Illinois'),
 '18':('IN','Indiana'),'19':('IA','Iowa'),'20':('KS','Kansas'),'21':('KY','Kentucky'),'22':('LA','Louisiana'),
 '23':('ME','Maine'),'24':('MD','Maryland'),'25':('MA','Massachusetts'),'26':('MI','Michigan'),'27':('MN','Minnesota'),
 '28':('MS','Mississippi'),'29':('MO','Missouri'),'30':('MT','Montana'),'31':('NE','Nebraska'),'32':('NV','Nevada'),
 '33':('NH','New Hampshire'),'34':('NJ','New Jersey'),'35':('NM','New Mexico'),'36':('NY','New York'),
 '37':('NC','North Carolina'),'38':('ND','North Dakota'),'39':('OH','Ohio'),'40':('OK','Oklahoma'),'41':('OR','Oregon'),
 '42':('PA','Pennsylvania'),'44':('RI','Rhode Island'),'45':('SC','South Carolina'),'46':('SD','South Dakota'),
 '47':('TN','Tennessee'),'48':('TX','Texas'),'49':('UT','Utah'),'50':('VT','Vermont'),'51':('VA','Virginia'),
 '53':('WA','Washington'),'54':('WV','West Virginia'),'55':('WI','Wisconsin'),'56':('WY','Wyoming'),'72':('PR','Puerto Rico')}

# ---------------------------------------------------------------- helpers
def sha256(path):
    """SHA-256 of a file, read in 1 MB chunks (files can be larger than memory)."""
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()

_next_id = [None]   # next DatasetID; initialised lazily from the existing log so ids keep increasing
def log_dataset(key, zone, path, records=None, parent=None, quality='Unchecked', kind=None, fmt=None, name=None):
    """Append a Dataset lineage record and return its id.

    key      dataset key from catalog.json (descriptive fields are copied from there)
    zone     lake zone of the file: raw, cleansed or curated
    path     file that was produced; its hash and lake-relative path are recorded
    records  row count (None for files that are not tables)
    parent   DatasetID of the file this one was derived from (raw -> cleansed lineage)
    quality  Unchecked / Passed / Warning / Failed, the result of the quality check of this step
    """
    # Descriptive metadata of the dataset, if the key is defined in the catalog
    meta = next(d for d in CAT['datasets'] if d['key'] == key) if key in {d['key'] for d in CAT['datasets']} else {}
    if _next_id[0] is None:
        _next_id[0] = 1 + max([json.loads(l)['DatasetID'] for l in LOG.read_text(encoding='utf8').splitlines()] or [0]) if LOG.exists() else 1
    rec = {
        'DatasetID': _next_id[0], 'key': key, 'SourceID': meta.get('SourceID', 'INTERNAL'),
        'DatasetName': name or (meta.get('DatasetName', key) + f' [{zone}]'),
        'DataKind': kind or meta.get('DataKind', 'Structured'), 'FileFormat': fmt or meta.get('FileFormat', ''),
        'LakeZone': zone, 'StorageURI': str(Path(path).relative_to(LAKE)).replace('\\', '/'),
        'GeoGrain': meta.get('GeoGrain'), 'TimeGrain': meta.get('TimeGrain'),
        'IngestedAt': dt.datetime.now().isoformat(timespec='seconds'), 'RecordCount': records,
        'SHA256': sha256(path) if Path(path).is_file() else None, 'ParentDatasetID': parent, 'QualityStatus': quality}
    _next_id[0] += 1
    with open(LOG, 'a', encoding='utf8') as f:      # append only: earlier records are never rewritten
        f.write(json.dumps(rec) + '\n')
    return rec['DatasetID']

def latest(key, zone):
    """Most recent lineage record of a dataset in a zone (None if the dataset was never produced)."""
    if not LOG.exists():
        return None
    recs = [json.loads(l) for l in LOG.read_text(encoding='utf8').splitlines()]
    recs = [r for r in recs if r['key'] == key and r['LakeZone'] == zone]
    return recs[-1] if recs else None

# ---------------------------------------------------------------- step 1: ingest
def ingest(only=None):
    """Download every dataset marked "ingest": true in catalog.json into the raw zone.

    Files are stored unchanged under raw/<source>/<dataset>/ingest_date=<date>/ so that a later
    download never overwrites an earlier one. `only` limits the run to some dataset keys.
    """
    for d in CAT['datasets']:
        if not d['ingest'] or (only and d['key'] not in only):
            continue                                    # registered-only or not selected
        ext = {'CSV': 'csv', 'JSON': 'json', 'ZIP/CSV': 'zip', 'HTML': 'html'}.get(d['FileFormat'], 'txt')
        target = LAKE / 'raw' / d['SourceID'].lower() / d['key'] / f'ingest_date={TODAY}' / f"{d['key']}.{ext}"
        target.parent.mkdir(parents=True, exist_ok=True)
        print('ingest', d['key'], '...', end=' ', flush=True)
        req = urllib.request.Request(d['url'], headers=UA)
        with urllib.request.urlopen(req, timeout=300) as r, open(target, 'wb') as f:
            while chunk := r.read(1 << 20):             # stream in 1 MB chunks
                f.write(chunk)
        print(f'{target.stat().st_size/1e6:.1f} MB')
        log_dataset(d['key'], 'raw', target)            # lineage record with the file hash
        if d['key'] == 'mmwr_reports':                  # only if MMWR ingest is enabled in the catalog
            ingest_mmwr_articles(target)

def ingest_mmwr_articles(index_file, n=3):
    """Follow up to n report links from the MMWR index page (unstructured text).

    Not used in the submitted run: cdc.gov answered HTTP 403 to automated downloads, so the
    MMWR dataset is marked "ingest": false in catalog.json. Kept for when access is allowed.
    """
    html = index_file.read_text(encoding='utf8', errors='ignore')
    links = []
    for href in re.findall(r'href="(/mmwr/volumes/[^"#]+?\.htm)"', html):
        if href not in links:                           # keep the first occurrence, preserve order
            links.append(href)
    parent = latest('mmwr_reports', 'raw')['DatasetID']
    for href in links[:n]:
        url = 'https://www.cdc.gov' + href
        target = index_file.parent / ('article_' + href.rstrip('/').split('/')[-1])
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120) as r:
            target.write_bytes(r.read())
        log_dataset('mmwr_reports', 'raw', target, parent=parent, name='MMWR article ' + href.split('/')[-1], kind='Unstructured', fmt='HTML')
        print('  article', target.name)

# ---------------------------------------------------------------- step 2: transform
def raw_path(key):
    """Path and DatasetID of the latest raw file of a dataset; stops if ingest has not run."""
    r = latest(key, 'raw')
    if not r:
        raise SystemExit(f'run ingest first: {key}')
    return LAKE / r['StorageURI'], r['DatasetID']

def write_parquet(df, key, zone, parent, quality='Passed'):
    """Write a DataFrame to <zone>/<key>/<key>_<date>.parquet and log it with its parent dataset."""
    out = LAKE / zone / key / f'{key}_{TODAY}.parquet'
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out, index=False)
    return log_dataset(key, zone, out, records=len(df), parent=parent, quality=quality, fmt='Parquet')

def transform():
    """raw -> cleansed -> curated.

    Each source is cleaned into the cleansed zone, then all county-level values are combined into
    one long table (IndicatorObservation: indicator, county, year, value, CI, source dataset).
    County and ZIP reference tables are built at the same time.
    """
    facts = []          # curated IndicatorObservation rows
    counties = {}       # CountyFIPS -> (name, state)

    # --- CDC PLACES: one row per county x measure (age-adjusted prevalence) ---------------------
    p, pid = raw_path('places_county')
    df = pd.read_csv(p, dtype={'locationid': str})                       # keep FIPS as text (leading zeros)
    df = df[['year', 'stateabbr', 'locationname', 'locationid', 'measureid', 'data_value', 'low_confidence_limit', 'high_confidence_limit']]
    df = df.dropna(subset=['data_value']).drop_duplicates(['locationid', 'measureid', 'year'])
    df['locationid'] = df['locationid'].str.zfill(5)                     # FIPS always 5 digits
    cid = write_parquet(df, 'places_county', 'cleansed', pid)
    for r in df.itertuples():
        if isinstance(r.locationname, str):                              # a few rows have no county name
            counties.setdefault(r.locationid, (r.locationname, r.stateabbr))
        facts.append(('PLACES_' + r.measureid, r.locationid, int(r.year), float(r.data_value), r.low_confidence_limit, r.high_confidence_limit, cid))

    # --- County Health Rankings: row 0 = labels, row 1 = variable codes ---------------------------
    p, pid = raw_path('chr_2024')
    chr_ = pd.read_csv(p, header=1, dtype={'fipscode': str}, low_memory=False, encoding='latin-1')
    # v058 = % rural (urbanization), v053 = % aged 65+ (population aging), v063 = median income (living standard)
    cols = {'v058_rawvalue': 'pct_rural', 'v053_rawvalue': 'pct_65plus', 'v063_rawvalue': 'median_income'}
    chr_ = chr_[['fipscode', 'county', 'state', 'year', *cols]].rename(columns=cols)
    chr_ = chr_[chr_['fipscode'].str.len() == 5]
    chr_ = chr_[~chr_['fipscode'].str.endswith('000')]                  # drop state / national rows
    for c in cols.values():
        chr_[c] = pd.to_numeric(chr_[c], errors='coerce')               # sentinel / blank values -> NaN
    cid = write_parquet(chr_, 'chr_2024', 'cleansed', pid)
    for r in chr_.itertuples():
        counties.setdefault(r.fipscode, (r.county.replace(' County', '').replace(' Parish', ''), r.state))
        # CHR stores shares as 0-1; multiply by 100 so every percentage in the lake uses 0-100
        if pd.notna(r.pct_rural):     facts.append(('CHR_PCT_RURAL', r.fipscode, int(r.year), round(float(r.pct_rural) * 100, 4), None, None, cid))
        if pd.notna(r.pct_65plus):    facts.append(('CHR_PCT_65PLUS', r.fipscode, int(r.year), round(float(r.pct_65plus) * 100, 4), None, None, cid))
        if pd.notna(r.median_income): facts.append(('CHR_MEDIAN_INCOME', r.fipscode, int(r.year), float(r.median_income), None, None, cid))

    # --- EPA AQI: county names only -> match on (state name, county name) -------------------------
    p, pid = raw_path('epa_aqi_2023')
    with zipfile.ZipFile(p) as z:                                        # the download is a ZIP with one CSV
        aqi = pd.read_csv(z.open(z.namelist()[0]))
    name_to_fips = {}                                                    # (state abbr, lower-case name) -> FIPS
    for f, (n, s) in counties.items():
        if not isinstance(n, str) or not isinstance(s, str):
            continue
        name_to_fips[(s, n.lower().replace(' county', '').replace(' parish', '').strip())] = f
    abbr = {v[1]: v[0] for v in STATES.values()}                        # state name -> abbreviation
    aqi['CountyFIPS'] = [name_to_fips.get((abbr.get(s), c.lower().strip())) for s, c in zip(aqi['State'], aqi['County'])]
    matched = aqi['CountyFIPS'].notna().mean()                          # quality metric of this step
    cid = write_parquet(aqi, 'epa_aqi_2023', 'cleansed', pid, quality='Passed' if matched > .9 else 'Warning')
    for f, y, v in aqi.dropna(subset=['CountyFIPS'])[['CountyFIPS', 'Year', 'Median AQI']].itertuples(index=False):
        facts.append(('EPA_MEDIAN_AQI', f, int(y), float(v), None, None, cid))
    print(f'EPA AQI county match rate: {matched:.1%}')

    # --- Census ZCTA -> County: primary county = largest land-area share --------------------------
    p, pid = raw_path('zcta_county_2020')
    z = pd.read_csv(p, sep='|', dtype=str)                               # pipe-delimited text file
    z = z.dropna(subset=['GEOID_ZCTA5_20', 'GEOID_COUNTY_20'])
    z['AREALAND_PART'] = pd.to_numeric(z['AREALAND_PART'])
    # a ZIP can span several counties: sort by land area and keep the first (largest) row per ZIP
    z = z.sort_values('AREALAND_PART', ascending=False).drop_duplicates('GEOID_ZCTA5_20')
    zip_df = pd.DataFrame({'Zip': z['GEOID_ZCTA5_20'], 'PrimaryCountyFIPS': z['GEOID_COUNTY_20'],
                           'StateCode': [STATES.get(f[:2], (None,))[0] for f in z['GEOID_COUNTY_20']]})
    zip_df = zip_df.dropna(subset=['StateCode'])                         # drop territories not in STATES
    zcid = write_parquet(zip_df, 'zcta_county_2020', 'cleansed', pid)
    for f, n in zip(z['GEOID_COUNTY_20'], z['NAMELSAD_COUNTY_20']):
        if f[:2] in STATES:
            counties.setdefault(f, (n.replace(' County', ''), STATES[f[:2]][0]))

    # --- WHO obesity (country-level, kept in cleansed zone only; not a county fact) ---------------
    p, pid = raw_path('who_obesity')
    who = pd.json_normalize(json.loads(p.read_text(encoding='utf8'))['value'])   # OData JSON -> table
    keep = [c for c in ('SpatialDim', 'TimeDim', 'Dim1', 'NumericValue', 'Low', 'High') if c in who.columns]
    write_parquet(who[keep], 'who_obesity', 'cleansed', pid)

    # --- Curated zone: business-ready tables for the ODS ------------------------------------------
    cur = LAKE / 'curated'
    cur.mkdir(exist_ok=True)
    county_df = pd.DataFrame([(f, n, s) for f, (n, s) in counties.items() if isinstance(n, str) and isinstance(s, str)], columns=['CountyFIPS', 'CountyName', 'StateCode'])
    obs = pd.DataFrame(facts, columns=['IndicatorID', 'CountyFIPS', 'DataYear', 'Value', 'LowCI', 'HighCI', 'DatasetID'])
    # referential integrity before loading: every fact must point to a known county, one row per key
    obs = obs[obs['CountyFIPS'].isin(county_df['CountyFIPS'])].drop_duplicates(['IndicatorID', 'CountyFIPS', 'DataYear'])
    zip_df = zip_df[zip_df['PrimaryCountyFIPS'].isin(county_df['CountyFIPS'])]
    for name, frame in (('county', county_df), ('zipcode', zip_df), ('indicator_observation', obs)):
        out = cur / f'{name}.parquet'
        frame.to_parquet(out, index=False)
        log_dataset(name, 'curated', out, records=len(frame), quality='Passed', fmt='Parquet', name=f'Curated {name}')
    print(f'curated: {len(county_df)} counties, {len(zip_df)} ZIPs, {len(obs)} indicator observations')

# ---------------------------------------------------------------- step 3: unstructured sample documents
def documents():
    """Synthetic internal documents (no real PHI) to demonstrate the Document link.

    The insurer's real claim files are not available, so three fictional documents are drawn as
    PDF / PNG pages. Their text is stored as 'ExtractedMetadata' to stand in for OCR output.
    manifest.json describes each file and is read by load() to fill the Document table.
    """
    import matplotlib
    matplotlib.use('Agg')                               # render to files, no window
    import matplotlib.pyplot as plt
    out = LAKE / 'documents' / 'claims' / '2026' / '11'  # documents are filed by year / month
    out.mkdir(parents=True, exist_ok=True)
    samples = [   # (file name, Document.DocumentType, page text)
        ('CLM-2026-0001_claim_form.pdf', 'ClaimForm', 'CLAIM FORM (synthetic)\nClaim: CLM-2026-0001\nInsured: Keith Sample\nDiagnosis: Type 2 diabetes (E11)\nAmount claimed: $4,250.00'),
        ('CLM-2026-0001_medical_record.png', 'MedicalRecord', 'MEDICAL RECORD SCAN (synthetic)\nPatient: Keith Sample\nHbA1c 8.1 %  BMI 31.2\nSmoker: former'),
        ('UW-2026-0042_questionnaire.pdf', 'UnderwritingQuestionnaire', 'UNDERWRITING QUESTIONNAIRE (synthetic)\nApplicant: Daddy Warbucks\nTobacco use: never\nExercise: 3x per week'),
    ]
    meta = []
    for fname, dtype, text in samples:
        fig = plt.figure(figsize=(6, 3.5))
        fig.text(0.05, 0.9, text, va='top', family='monospace', fontsize=10)
        fig.savefig(out / fname)                        # format follows the extension (.pdf / .png)
        plt.close(fig)
        meta.append({'file': str((out / fname).relative_to(LAKE)).replace('\\', '/'), 'DocumentType': dtype,
                     'MimeType': 'application/pdf' if fname.endswith('.pdf') else 'image/png',
                     'SHA256': sha256(out / fname), 'SizeBytes': (out / fname).stat().st_size,
                     'ExtractedMetadata': {'ocr_text': text.replace('\n', ' | '), 'synthetic': True}})
        log_dataset('internal_documents', 'raw', out / fname, kind='Unstructured', fmt=fname.split('.')[-1].upper(), name='Internal document ' + fname)
    (LAKE / 'documents' / 'manifest.json').write_text(json.dumps(meta, indent=1), encoding='utf8')
    print(f'{len(meta)} sample documents written')

# ---------------------------------------------------------------- step 4: load into ODS demo (SQLite)
def sqlite_ddl():
    """The PostgreSQL DDL adapted for SQLite (SQLite has no JSONB type; TEXT holds the JSON)."""
    return SCHEMA.read_text(encoding='utf8').replace('JSONB', 'TEXT')

def load():
    """Build ods_demo.sqlite from 01_logical_schema.sql, load the lake into it, run the hybrid query,
    and export the reference / curated tables as CSV for PostgreSQL (schema/03_load_curated.sql).

    SQLite stands in for PostgreSQL on the local machine so the schema can be tested without a server.
    Foreign keys are switched on, so every row must satisfy the same constraints as in PostgreSQL.
    """
    db = LAKE.parent / 'ods_demo.sqlite'
    if db.exists():
        db.unlink()                                     # always rebuild from scratch
    con = sqlite3.connect(db)
    con.execute('PRAGMA foreign_keys = ON')             # SQLite checks foreign keys only when asked
    con.executescript(sqlite_ddl())
    cur = LAKE / 'curated'

    # --- reference data (normalization step N1): states, counties, ZIP codes ----------------------
    con.executemany('INSERT INTO StateRef VALUES (?,?,?)', [(a, n, f) for f, (a, n) in STATES.items()])
    county = pd.read_parquet(cur / 'county.parquet')
    county = county[county['StateCode'].isin([a for a, _ in STATES.values()])]
    con.executemany('INSERT INTO County VALUES (?,?,?)', county.itertuples(index=False))
    zips = pd.read_parquet(cur / 'zipcode.parquet')
    con.executemany('INSERT INTO ZipCode (Zip, City, StateCode, PrimaryCountyFIPS) VALUES (?,NULL,?,?)',
                    zips[['Zip', 'StateCode', 'PrimaryCountyFIPS']].itertuples(index=False))

    # --- lake catalog (hybrid extension H1): sources and the lineage log ---------------------------
    con.executemany('INSERT INTO DataSource VALUES (?,?,?,?,?,?)',
                    [(s['SourceID'], s['SourceName'], s['Publisher'], s['HomepageURL'], s['LicenseTerms'], s['RefreshFrequency']) for s in CAT['sources']])
    recs = [json.loads(l) for l in LOG.read_text(encoding='utf8').splitlines()]
    # A step re-run on the same day writes the same file again and logs it again. Keep only the
    # newest record of each file: the freshly written data (e.g. IndicatorObservation.DatasetID)
    # points to the newest DatasetID, and a parent is always logged before its children.
    newest = {r['StorageURI']: r['DatasetID'] for r in recs}   # later records overwrite earlier ones
    for r in recs:            # Dataset rows in id order so ParentDatasetID always exists
        if newest[r['StorageURI']] != r['DatasetID']:  # an older record of a re-written file
            continue
        con.execute('INSERT INTO Dataset VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (r['DatasetID'], r['SourceID'], r['DatasetName'], r['DataKind'], r['FileFormat'], r['LakeZone'],
                     'lake/' + r['StorageURI'], r['GeoGrain'], r['TimeGrain'], r['IngestedAt'], r['RecordCount'],
                     r['SHA256'], r['ParentDatasetID'], r['QualityStatus']))

    # --- reference model of the assignment diagram (H2) and the curated facts ----------------------
    con.executemany('INSERT INTO RiskFactor VALUES (?,?,?)', CAT['risk_factors'])
    con.executemany('INSERT INTO ChronicDisease VALUES (?,?,?)', CAT['diseases'])
    obs = pd.read_parquet(cur / 'indicator_observation.parquet')
    first_ds = obs.groupby('IndicatorID')['DatasetID'].first().to_dict()   # dataset that defines each indicator
    con.executemany('INSERT INTO HealthIndicator VALUES (?,?,?,?,?,?)',
                    [(i, n, u, rf, d, int(first_ds[i])) for i, n, u, rf, d in CAT['indicators'] if i in first_ds])
    obs = obs[obs['IndicatorID'].isin(first_ds)]
    con.executemany('INSERT INTO IndicatorObservation VALUES (?,?,?,?,?,?,?)',
                    [(a, b, int(c), float(d), None if pd.isna(e) else float(e), None if pd.isna(f) else float(f), int(g))
                     for a, b, c, d, e, f, g in obs.itertuples(index=False)])

    # --- sample transactional rows + unstructured documents linked to them (H3) -------------------
    # Fictional people; both live in a ZIP code of Muscogee County, GA (Columbus, company code COL).
    manifest = json.loads((LAKE / 'documents' / 'manifest.json').read_text(encoding='utf8'))
    zip_ga = con.execute("SELECT Zip FROM ZipCode WHERE PrimaryCountyFIPS='13215' LIMIT 1").fetchone()[0]   # Muscogee County, GA (Columbus)
    con.executescript(f"""
      INSERT INTO Party (PartyID,PartyType,LastName,FirstName,DOB,Gender,SSN_TIN,TINType,Zip) VALUES
        (1,'Person','Sample','Keith','1985-04-02','M','000-00-0001','SSN','{zip_ga}'),
        (2,'Person','Warbucks','Daddy','1950-01-01','M','000-00-0002','SSN','{zip_ga}');
      INSERT INTO Product VALUES (1,'AH','Plan',NULL,'AH-CRIT-01','Critical illness plan',1200,'2026-01-01');
      INSERT INTO BillingAccount VALUES (1,'Keith Sample','1 Main St','{zip_ga}',NULL,1,'Active');
      INSERT INTO Contract (ContractID,ContractNumber,CompanyCode,ProductID,BillingAccountID,Status,IssueDate)
        VALUES (1,'C-0001','COL',1,1,'InForce','2026-01-15');
      INSERT INTO ContractBenefit VALUES (1,1,1,50000,'2026-01-15',NULL);
      INSERT INTO ContractParty VALUES (1,1,NULL,1,'Owner',NULL,'2026-01-15',NULL);
      INSERT INTO Claim (ClaimID,ClaimNumber,BenefitID,ClaimantPartyID,InsuredPartyID,DiseaseCode,ClaimDate,ClaimedAmount,Status)
        VALUES (1,'CLM-2026-0001',1,1,1,'DIAB','2026-11-02',4250,'Open');
    """)
    for k, m in enumerate(manifest, start=1):
        # claim documents (CLM-...) belong to claim 1; the underwriting questionnaire to party 2
        link = (1, None, None) if m['file'].split('/')[-1].startswith('CLM') else (None, None, 2)   # (ClaimID, ContractID, PartyID)
        con.execute('INSERT INTO Document VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (k, m['DocumentType'], 'lake/' + m['file'], m['MimeType'], m['SHA256'], m['SizeBytes'],
                     TODAY, 'PHI', '2036-12-31', json.dumps(m['ExtractedMetadata']), *link))
    con.commit()
    counts = {t: con.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] for t in
              ('StateRef', 'County', 'ZipCode', 'DataSource', 'Dataset', 'HealthIndicator', 'IndicatorObservation', 'Document')}
    print('ODS loaded:', counts)

    # --- the hybrid query (report Table 4) ---------------------------------------------------------
    # Every stored document with the structured records it belongs to (claim, party) and the
    # party's county, which comes from the lake's Census ZIP-to-county file.
    # It shows how the schema links the three kinds of data; it does not compute any health measure.
    q = """
      SELECT d.DocumentID, d.DocumentType, COALESCE(c.ClaimNumber, '-') AS ClaimNumber,
             p.FirstName || ' ' || p.LastName AS Party,
             co.CountyName || ', ' || co.StateCode AS County,
             d.StorageURI, d.MimeType, d.Sensitivity, substr(d.SHA256, 1, 12) AS SHA256Prefix
      FROM Document d
      LEFT JOIN Claim c ON c.ClaimID = d.ClaimID
      JOIN Party p      ON p.PartyID = COALESCE(c.InsuredPartyID, d.PartyID)
      JOIN ZipCode z    ON z.Zip = p.Zip
      JOIN County co    ON co.CountyFIPS = z.PrimaryCountyFIPS
      ORDER BY d.DocumentID"""
    res = pd.read_sql(q, con)
    print(res.to_string(index=False))
    res.to_csv(LAKE.parent / 'hybrid_query_result.csv', index=False)

    # --- CSV extracts in load order for PostgreSQL \copy (schema/03_load_curated.sql) -------------
    # Only public reference and curated data are exported; the sample people and documents stay in the demo.
    pg = LAKE / 'curated' / 'pg'
    pg.mkdir(exist_ok=True)
    for t in ('StateRef', 'County', 'ZipCode', 'DataSource', 'Dataset', 'RiskFactor', 'ChronicDisease',
              'HealthIndicator', 'IndicatorObservation'):
        import csv   # csv module keeps integers with NULLs as integers (pandas would write 3.0)
        cur_ = con.execute(f'SELECT * FROM {t}')
        with open(pg / f'{t.lower()}.csv', 'w', newline='', encoding='utf8') as fh:
            w = csv.writer(fh)
            w.writerow([c[0] for c in cur_.description])                 # header = column names
            w.writerows(['' if v is None else v for v in row] for row in cur_)   # NULL -> empty field
    con.close()

# ---------------------------------------------------------------- command line
if __name__ == '__main__':
    step = sys.argv[1] if len(sys.argv) > 1 else 'all'
    if step in ('ingest', 'all'): ingest(sys.argv[2:] or None)    # optional dataset keys after "ingest"
    if step in ('transform', 'all'): transform()
    if step in ('documents', 'all'): documents()
    if step in ('load', 'all'): load()
