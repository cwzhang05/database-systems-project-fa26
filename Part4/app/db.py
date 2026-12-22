"""Database connectivity: engine, transactions, database roles, migration and demo catalog.

The same ORM code runs on two databases:
    SQLite      a copy of the Part II operational database; no installation needed
    PostgreSQL  the Part III database (Supabase): partitions, materialized view, roles
"""
import csv
import datetime as dt
import shutil
import warnings
from contextlib import contextmanager
from decimal import Decimal

from sqlalchemy import create_engine, event, exc, func, insert, inspect, select, text
from sqlalchemy.orm import Session

import config
import orm

warnings.filterwarnings('ignore', message='.*does \\*not\\* support Decimal objects natively.*', category=exc.SAWarning)

COUNTY_MODEL = 'county-diab-v1.0'          # county model whose output is an input of the text model
_engine = None


def utcnow():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None, microsecond=0)


def engine():
    global _engine
    if _engine is None:
        url = config.database_url()
        if url.startswith('sqlite'):
            config.RUNTIME.mkdir(parents=True, exist_ok=True)
            e = create_engine(url, connect_args={'timeout': 30})
            _sqlite_transactions(e)
            _engine = e.execution_options(schema_translate_map={'ml': None})
        else:
            _engine = create_engine(url, pool_size=5, max_overflow=5, pool_pre_ping=True)
    return _engine


def dispose():
    global _engine
    if _engine is not None:
        _engine.dispose()
    _engine = None


def is_postgres():
    return engine().dialect.name == 'postgresql'


def _sqlite_transactions(e):
    """Let SQLAlchemy control BEGIN: write transactions take the lock at once (BEGIN IMMEDIATE)."""
    @event.listens_for(e, 'connect')
    def connect(con, _):
        con.isolation_level = None
        con.execute('PRAGMA foreign_keys = ON')
        con.execute('PRAGMA journal_mode = WAL')

    @event.listens_for(e, 'begin')
    def begin(con):
        con.exec_driver_sql('BEGIN IMMEDIATE' if con.get_execution_options().get('p4_write') else 'BEGIN')


@contextmanager
def transaction(role=None, write=True):
    """One unit of work = one database transaction; an exception rolls everything back.

    On PostgreSQL the transaction runs with the privileges of `role` (SET LOCAL ROLE), so a
    page of the application can never do more than its role is granted in script 09."""
    with Session(engine(), expire_on_commit=False) as s, s.begin():
        s.connection(execution_options={'p4_write': write})
        if role and is_postgres():
            s.execute(text(f'SET LOCAL ROLE {role}'))
        yield s


@event.listens_for(Session, 'before_flush')
def assign_sqlite_keys(session, *_):
    """SQLite has no sequences: the next key is max + 1, safe because the write lock is held."""
    if session.get_bind().dialect.name != 'sqlite':
        return
    counters = session.info.setdefault('keys', {})
    for obj in session.new:
        mapper = inspect(obj).mapper
        col = mapper.primary_key[0]
        attr = mapper.get_property_by_column(col).key
        if getattr(obj, attr) is None and not col.foreign_keys:
            if mapper not in counters:
                with session.no_autoflush:
                    counters[mapper] = session.scalar(select(func.coalesce(func.max(col), 0)))
            counters[mapper] += 1
            setattr(obj, attr, counters[mapper])


# ------------------------------------------------------------------ migration
def migrate():
    """Create or update the Part IV objects; safe to run at every start."""
    for d in (config.DOCUMENTS, config.INBOX, config.TRAINING):
        d.mkdir(parents=True, exist_ok=True)
    pg = is_postgres()
    if not pg and not (config.RUNTIME / 'ods.sqlite').exists():
        shutil.copyfile(config.SEED_ODS, config.RUNTIME / 'ods.sqlite')
    script = (config.ROOT / 'schema' / '08_workflow.sql').read_text(encoding='utf-8')
    script = script.replace('{ml}', 'ml.' if pg else '').replace('{json}', 'JSONB' if pg else 'TEXT')
    if pg:
        script += (config.ROOT / 'schema' / '09_workflow_postgres.sql').read_text(encoding='utf-8')
        with engine().begin() as con:
            con.exec_driver_sql("SELECT pg_advisory_xact_lock(243304)")      # one migration at a time
            con.connection.driver_connection.execute(script)                 # several statements, no parameters
    else:
        raw = engine().raw_connection()
        try:
            _sqlite_part3_objects(raw)
            raw.executescript(script)
            raw.commit()
        finally:
            raw.close()
    seed_catalog()


def _sqlite_part3_objects(raw):
    """The Part II SQLite file has no Part III objects: create the ones the application reads."""
    have = {r[0] for r in raw.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if 'model_registry' not in have:
        raw.execute("""CREATE TABLE model_registry (
            modelversion VARCHAR(40) PRIMARY KEY, modelname VARCHAR(100) NOT NULL, algorithm VARCHAR(100) NOT NULL,
            datasource VARCHAR(10) NOT NULL, trainedon DATE NOT NULL, trainrows INTEGER NOT NULL,
            metricname VARCHAR(30), metricvalue NUMERIC(8,4), datasetid BIGINT, artefacturi VARCHAR(300),
            approvedby VARCHAR(60))""")
        raw.execute("INSERT INTO model_registry VALUES (?, 'County diabetes prevalence', 'PCA (5 components) + linear regression', "
                    "'lake', '2026-12-03', 2956, 'R2 (held-out states)', 0.8650, NULL, 'ml/models/county_model.pkl', NULL)", (COUNTY_MODEL,))
    if 'county_risk_score' not in have:
        raw.execute("""CREATE TABLE county_risk_score (
            countyfips CHAR(5) NOT NULL REFERENCES county (countyfips), modelversion VARCHAR(40) NOT NULL,
            observed_diabetes NUMERIC(6,2), predicted_diabetes NUMERIC(6,2), segment SMALLINT,
            segment_label VARCHAR(40), risk_tier VARCHAR(6) NOT NULL, PRIMARY KEY (countyfips, modelversion))""")
        with open(config.PART3_ML / 'lake_results' / 'county_risk_score.csv', encoding='utf-8-sig', newline='') as f:
            rows = [(r['countyfips'], r['modelversion'], r['observed_diabetes'], r['predicted_diabetes'],
                     r['segment'], r['segment_label'], r['risk_tier']) for r in csv.DictReader(f)]
        raw.executemany('INSERT INTO county_risk_score VALUES (?,?,?,?,?,?,?)', rows)
    if 'mv_county_risk_profile' not in have:
        # SQLite has no materialized views: the same pivot is stored as a table
        raw.execute("""CREATE TABLE mv_county_risk_profile AS
            SELECT c.countyfips, c.countyname, c.statecode, i.diabetes_pct, i.obesity_pct, i.smoking_pct,
                   r.predicted_diabetes, r.segment_label, r.risk_tier
            FROM county c
            LEFT JOIN (SELECT countyfips,
                              max(CASE WHEN indicatorid = 'PLACES_DIABETES' THEN value END) AS diabetes_pct,
                              max(CASE WHEN indicatorid = 'PLACES_OBESITY'  THEN value END) AS obesity_pct,
                              max(CASE WHEN indicatorid = 'PLACES_CSMOKING' THEN value END) AS smoking_pct
                       FROM indicatorobservation GROUP BY countyfips) i ON i.countyfips = c.countyfips
            LEFT JOIN county_risk_score r ON r.countyfips = c.countyfips""")
        raw.execute('CREATE UNIQUE INDEX ux_mv_county_risk_profile ON mv_county_risk_profile (countyfips)')
    raw.execute("CREATE INDEX IF NOT EXISTS ix_contract_quoted ON contract (quotedate, contractid) WHERE status = 'Quoted'")
    for t, c in (('contract', 'billingaccountid'), ('contractbenefit', 'contractid'), ('contractpremium', 'benefitid'),
                 ('contractparty', 'contractid'), ('document', 'contractid'), ('document', 'sha256'),
                 ('invoice', 'billingaccountid'), ('zipcode', 'primarycountyfips')):
        raw.execute(f'CREATE INDEX IF NOT EXISTS ix_{t}_{c} ON {t} ({c})')


# ------------------------------------------------------------------ demo catalog and agents
CATALOG = [   # plan code, name, line of business, base annual rate per 1,000 of coverage, riders
    ('CI-100', 'Critical Illness Cover', 'AH', '20.00', [('CI-100-WP', 'Waiver of Premium Rider', '1.50'),
                                                         ('CI-100-HI', 'Hospital Income Rider', '4.00')]),
    ('TL-20', 'Term Life 20', 'Life', '12.00', [('TL-20-AD', 'Accidental Death Rider', '2.00')]),
]
AGENTS = {'AH': 'SIT-AH-001', 'Life': 'SIT-LIFE-001', 'Flex': 'SIT-FLEX-001'}


def seed_catalog():
    """Products and one synthetic agent per line of business (needed for ContractPremium)."""
    today = dt.date.today()
    with transaction() as s:
        def product(code, name, lob, rate, base=None):
            p = s.scalar(select(orm.Product).where(orm.Product.plancode == code))
            if p is None:
                p = orm.Product(lineofbusiness=lob, producttype='Rider' if base else 'Plan', plancode=code, productname=name,
                                baseproductid=base, baseannualrate=Decimal(rate), effectivedate=today)
                s.add(p)
                s.flush()
                s.add(orm.ProductRate(productid=p.productid, baseannualrate=Decimal(rate), effectivedate=today,
                                      reason='Initial rate', changedby='system'))
            return p.productid
        for code, name, lob, rate, riders in CATALOG:
            base = product(code, name, lob, rate)
            for rcode, rname, rrate in riders:
                product(rcode, rname, lob, rrate, base)
        z = s.scalar(select(orm.ZipCode).order_by(orm.ZipCode.zip).limit(1))
        for lob, sit in AGENTS.items():
            if s.scalar(select(orm.AgentContract.agentcontractid).where(orm.AgentContract.sitcode == sit)):
                continue
            p = orm.Party(partytype='Person', lastname='Agent', firstname=lob, ssn_tin=f'SYN-{sit}', tintype='SSN', zip=z.zip)
            s.add(p); s.flush()
            lic = orm.License(partyid=p.partyid, licensestate=z.statecode, licensenumber=sit, lineofbusiness=lob)
            s.add(lic); s.flush()
            w = orm.WritingNumber(licenseid=lic.licenseid, companycode='COL', writingnumber=sit, status='Active')
            s.add(w); s.flush()
            s.add(orm.AgentContract(sitcode=sit, writingnumberid=w.writingnumberid, contracttype='Primary', level='Agent',
                                    commissionrate=Decimal('0.05'), startdate=today))
