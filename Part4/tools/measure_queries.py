"""Measures the queries of the application on a generated volume (default 20,000 contracts).

    python Part4/tools/measure_queries.py           SQLite, in a temporary folder
    P4_DATABASE_URL=...  the same command   PostgreSQL; use a disposable copy, 20,000 contracts are inserted

Each query is run through the ORM, as in the application: median of 15 runs after 2 warm-up runs,
with the number of SQL statements sent.  Writes evidence/measurements_<database>.json.
"""
import datetime as dt
import json
import os
import random
import statistics
import sys
import tempfile
import time
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __name__ == '__main__':
    os.environ['P4_RUNTIME'] = tempfile.mkdtemp(prefix='p4_measure_')
sys.path.insert(0, str(ROOT / 'app'))
from sqlalchemy import case, event, func, insert, select, text  # noqa: E402
from sqlalchemy.orm import aliased, lazyload  # noqa: E402

import db  # noqa: E402
import orm  # noqa: E402
import pipeline  # noqa: E402
import services  # noqa: E402
from orm import Contract, QuoteApplication, UnderwritingScore  # noqa: E402

N, OPEN_SHARE, BASE = int(sys.argv[1]) if sys.argv[1:2] and sys.argv[1].isdigit() else 20000, 0.10, 1_000_000
statements = []


def generate():
    rng, today, now = random.Random(7), dt.date.today(), db.utcnow()
    with db.transaction() as s:
        plan = s.scalar(select(orm.Product).where(orm.Product.plancode == 'CI-100'))
        zips = s.execute(select(orm.ZipCode.zip, orm.ZipCode.primarycountyfips).limit(5000)).all()
        rows = {t: [] for t in (orm.Party, orm.BillingAccount, Contract, orm.ContractParty, orm.ContractBenefit, orm.QuoteLine,
                                orm.Document, QuoteApplication, UnderwritingScore, orm.WorkflowEvent)}
        for i in range(BASE, BASE + N):
            z, county = rng.choice(zips)
            is_open = rng.random() < OPEN_SHARE
            day = today - dt.timedelta(days=rng.randint(0, 60) if is_open else rng.randint(61, 1200))
            rows[orm.Party].append(dict(partyid=i, partytype='Person', lastname='Sample', firstname='M', gender=rng.choice('FM'),
                                        dob=dt.date(1970, 1, 1), ssn_tin=f'M-{i}', tintype='SSN', zip=z))
            rows[orm.BillingAccount].append(dict(billingaccountid=i, billingname='M', billingaddress='-', zip=z, onlinebillingflag=True))
            rows[Contract].append(dict(contractid=i, contractnumber=f'M{i}', companycode='COL', productid=plan.productid, billingaccountid=i,
                                       status='Quoted' if is_open else 'InForce', statusdate=day, quotedate=day, paymentmode='Annual'))
            rows[orm.ContractParty].append(dict(contractpartyid=i, contractid=i, partyid=i, role='Insured', startdate=day))
            rows[orm.ContractBenefit].append(dict(benefitid=i, contractid=i, productid=plan.productid, coverageamount=Decimal(50000), effectivedate=day))
            rows[orm.QuoteLine].append(dict(benefitid=i, quotedrate=Decimal(20), indicativepremium=Decimal(1000)))
            rows[orm.Document].append(dict(documentid=i, documenttype='UnderwritingQuestionnaire', storageuri=f'documents/M{i}/x.txt', mimetype='text/plain',
                                           sha256=f'{i:064x}', capturedat=now, sensitivity='PHI', contractid=i, extractedmetadata={'page_count': 1, 'ocr_confidence': 0.99}))
            p = Decimal(str(round(rng.betavariate(1.5, 8), 6)))
            rows[QuoteApplication].append(dict(contractid=i, insuredage=45, countyfips=county, accounttype='Individual', currentdocumentid=i,
                                               currentscore=p, currentmodel='uw-risk-v1.0', reviewflag=p > Decimal('0.3')))
            for k in range(rng.randint(1, 3)):
                rows[orm.WorkflowEvent].append(dict(eventid=BASE + len(rows[orm.WorkflowEvent]), contractid=i, event='SCORED', actor='m', detail='-', occurredat=now))
        s.flush()
        # score history: five versions of the model have scored every contract
        for v in range(1, 5):
            s.add(orm.ModelRegistry(modelversion=f'm-{v}', modelname='m', algorithm='m', datasource='synthetic', trainedon=today, trainrows=1))
            s.flush()
            s.add(orm.UnderwritingModel(modelversion=f'm-{v}', state='RETIRED', reviewcutoff=Decimal('0.3'), parameters={}, metrics={}, createdat=now))
        s.flush()
        for v, version in enumerate(['m-1', 'm-2', 'm-3', 'm-4', 'uw-risk-v1.0']):
            rows[UnderwritingScore] += [dict(scoreid=BASE + v * N + a['contractid'] - BASE, contractid=a['contractid'], documentid=a['contractid'], modelversion=version,
                                             riskscore=a['currentscore'], reviewflag=a['reviewflag'], scoredat=now) for a in rows[QuoteApplication]]
        for table, data in rows.items():
            for k in range(0, len(data), 5000):
                s.execute(insert(table), data[k:k + 5000])
    with db.engine().connect().execution_options(isolation_level='AUTOCOMMIT') as con:
        con.execute(text('ANALYZE'))
    return {t.__tablename__: len(d) for t, d in rows.items()}


def measure(f, runs=15):
    times, first = [], None
    for i in range(runs + 2):
        with db.transaction(write=False) as s:
            statements.clear()
            t = time.perf_counter()
            r = f(s)
            ms = (time.perf_counter() - t) * 1000
            if i == 0:
                first = (len(statements), r)
            if i >= 2:
                times.append(ms)
    return {'ms': round(statistics.median(times), 2), 'statements': first[0]}, first[1]


# ------------------------------------------------------------------ query 1: work list
def worklist_lazy(s):
    """What an ORM does by default: one query for the rows, then two for every row shown."""
    q = (select(Contract).join(Contract.application).where(Contract.status == 'Quoted').order_by(Contract.quotedate).limit(50)
         .options(lazyload(Contract.product), lazyload(Contract.scores)))
    return [(c.contractnumber, c.product.productname, c.scores[0].riskscore) for c in s.scalars(q)]


def worklist_history_query():
    """Normalized: the newest score of every open quote is searched in the score history."""
    newest = (select(UnderwritingScore.scoreid).where(UnderwritingScore.contractid == Contract.contractid)
              .order_by(UnderwritingScore.scoreid.desc()).limit(1).correlate(Contract).scalar_subquery())
    x = aliased(UnderwritingScore)
    return (select(Contract.contractid, Contract.contractnumber, Contract.quotedate, orm.Product.productname, x.riskscore, x.reviewflag)
            .join(orm.Product, orm.Product.productid == Contract.productid).join(x, x.scoreid == newest).where(Contract.status == 'Quoted')
            .order_by(x.reviewflag.desc(), Contract.quotedate, Contract.contractid).limit(50))


# ------------------------------------------------------------------ query 2: contract page, query 3: county profile
def detail_lazy(s, cid):
    b, p = orm.ContractBenefit, orm.ContractParty
    c = s.get(Contract, cid, options=[
        lazyload('*'), lazyload(Contract.billing).lazyload(orm.BillingAccount.invoices), lazyload(Contract.parties).lazyload(p.party),
        *(lazyload(Contract.benefits).lazyload(x) for x in (b.product, b.line, b.premium))])
    return len([c.product, c.application, c.decision, c.outcome, c.billing.invoices, [(b.product, b.line, b.premium) for b in c.benefits],
                [p.party for p in c.parties], c.documents, c.scores, c.events, s.get(orm.CountyProfile, c.application.countyfips)])


OBS = text("""SELECT max(CASE WHEN indicatorid = 'PLACES_DIABETES' THEN value END), max(CASE WHEN indicatorid = 'PLACES_OBESITY' THEN value END),
              max(CASE WHEN indicatorid = 'PLACES_CSMOKING' THEN value END) FROM indicatorobservation WHERE countyfips = :c""")


def explain(s, stmt):
    sql = stmt.compile(db.engine(), compile_kwargs={'literal_binds': True}).string
    prefix = 'EXPLAIN (ANALYZE, BUFFERS, COSTS OFF, TIMING OFF) ' if db.is_postgres() else 'EXPLAIN QUERY PLAN '
    rows = s.connection().exec_driver_sql((prefix + sql).replace('%', '%%') if db.is_postgres() else prefix + sql.replace('ml.', '')).all()
    return [r[-1] for r in rows]


def main():
    db.migrate()
    pipeline.register_baseline()
    t = time.perf_counter()
    volume = generate()
    out = {'database': db.engine().dialect.name, 'contracts': N, 'rows': volume, 'load_seconds': round(time.perf_counter() - t, 1)}
    with db.engine().connect() as con:
        out['version'] = con.exec_driver_sql('SHOW server_version' if db.is_postgres() else 'SELECT sqlite_version()').scalar()
    out['open_quotes'] = 0
    event.listen(db.engine(), 'before_cursor_execute', lambda *a: a[2].startswith('SET LOCAL') or statements.append(a[2]))
    with db.transaction(write=False) as s:
        out['open_quotes'] = s.scalar(select(func.count()).select_from(Contract).where(Contract.status == 'Quoted'))
        cid = s.scalar(select(func.min(Contract.contractid)).where(Contract.contractid >= BASE, Contract.status == 'Quoted'))
        fips = s.get(QuoteApplication, cid).countyfips

    r = out['queries'] = {}
    r['worklist_lazy'], _ = measure(worklist_lazy)
    r['worklist_history'], a = measure(lambda s: s.execute(worklist_history_query()).all())
    r['worklist_final'], b = measure(lambda s: s.scalars(services.work_list_query()).all())
    assert [x.contractid for x in a] == [x.contractid for x in b], 'the two work lists differ'
    r['detail_lazy'], _ = measure(lambda s: detail_lazy(s, cid))
    r['detail_final'], _ = measure(lambda s: services.detail(cid))
    r['county_base'], v1 = measure(lambda s: s.execute(OBS, {'c': fips}).one())
    r['county_view'], v2 = measure(lambda s: s.get(orm.CountyProfile, fips))
    assert [round(float(x), 3) for x in v1] == [round(float(x), 3) for x in (v2.diabetes_pct, v2.obesity_pct, v2.smoking_pct)]

    with db.transaction(write=False) as s:
        out['plan_history'], out['plan_final'] = explain(s, worklist_history_query()), explain(s, services.work_list_query())
    # effect of the partial index on open quotes: the same query without it (rolled back)
    with db.engine().connect() as con:
        tx = con.begin()
        con.exec_driver_sql('DROP INDEX ix_contract_quoted')
        q, times = services.work_list_query(), []
        for i in range(17):
            t = time.perf_counter()
            con.execute(q).all()
            times.append((time.perf_counter() - t) * 1000)
        tx.rollback()
        times2 = []
        for i in range(17):
            t = time.perf_counter()
            con.execute(q).all()
            times2.append((time.perf_counter() - t) * 1000)
        r['index_without'], r['index_with'] = ({'ms': round(statistics.median(x[2:]), 2), 'statements': 1} for x in (times, times2))
    path = ROOT / 'evidence' / f"measurements_{out['database']}.json"
    path.write_text(json.dumps(out, indent=1, default=str), encoding='utf-8')
    print(json.dumps({k: v for k, v in out.items() if k not in ('plan_history', 'plan_final')}, default=str))
    print('\n'.join(out['plan_history'] + ['---'] + out['plan_final']))


if __name__ == '__main__':
    main()
