"""Deploys the Part IV objects to the cloud database and checks them there.

Started by deploy_part4.ps1 with P4_DATABASE_URL (without password) and PGPASSWORD.
    1. connect; load Parts II and III first if the database is empty
    2. schema/08 and 09, demo catalog, baseline model
    3. one transaction per role: allowed and forbidden statements
    4. work list with 50 rows: statements sent and response time over the network
Output: evidence/cloud_verification.json
"""
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault('P4_RUNTIME', str(ROOT / 'runtime_cloud'))
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'tools')]
from sqlalchemy import event, func, select, text  # noqa: E402
from sqlalchemy.exc import ProgrammingError  # noqa: E402

import db  # noqa: E402
import measure_queries  # noqa: E402
import pipeline  # noqa: E402
import services  # noqa: E402
import simulate  # noqa: E402
from orm import Contract, UnderwritingModel  # noqa: E402


def main():
    url = os.environ['P4_DATABASE_URL']
    out = {'date': time.strftime('%Y-%m-%d %H:%M')}
    with db.engine().connect() as con:
        out['host'], out['version'] = db.engine().url.host, con.exec_driver_sql('SHOW server_version').scalar()
        ready = [con.exec_driver_sql(f"SELECT to_regclass('{t}')").scalar() for t in ('public.contract', 'ml.county_risk_score')]
    print(f"connected to {out['host']}, PostgreSQL {out['version']}", flush=True)
    for present, script in zip(ready, ('Part2/cloud/load_postgres.py', 'Part3/cloud/deploy_part3.py')):
        if not present:
            print(f'the objects of {script.split("/")[0]} are missing: running {script}', flush=True)
            subprocess.run([sys.executable, str(ROOT.parent / script), url], check=True)
    t = time.perf_counter()
    db.migrate()
    pipeline.register_baseline()
    out['deploy_seconds'] = round(time.perf_counter() - t, 1)
    print(f"schema 08 and 09, catalog and baseline model deployed in {out['deploy_seconds']} s", flush=True)

    out['roles'] = []
    for role, sql, allowed in (('app_policy', 'SELECT count(*) FROM quoteapplication', True), ('app_policy', 'UPDATE product SET baseannualrate = 1', False),
                               ('app_policy', "UPDATE ml.underwriting_model SET state = 'RETIRED'", False), ('app_catalog', 'SELECT count(*) FROM product', True),
                               ('app_catalog', 'SELECT count(*) FROM party', False), ('data_engineer', "UPDATE contract SET status = 'InForce'", False)):
        try:
            with db.transaction(role) as s:
                s.execute(text(sql))
                s.rollback()
            result = True
        except ProgrammingError:
            result = False
        assert result == allowed, (role, sql)
        out['roles'].append({'role': role, 'statement': sql, 'allowed': result})
    print('database roles: 6 of 6 checks as designed', flush=True)

    with db.transaction(write=False) as s:
        missing = 50 - s.scalar(select(func.count()).select_from(Contract).where(Contract.status == 'Quoted', Contract.contractnumber.like('Q%')))
    import random
    rng, plans = random.Random(3), services.plans()
    for i in range(max(missing, 0)):
        form, words, _ = simulate.applicant(rng, plans)
        services.create_quote(form, words.encode(), 'questionnaire.txt', actor='simulation')
    statements = []
    event.listen(db.engine(), 'before_cursor_execute', lambda *a: statements.append(a[2]))
    out['worklist'] = {}
    for name, f in (('lazy', measure_queries.worklist_lazy), ('final', lambda s: s.scalars(services.work_list_query()).all())):
        times = []
        for i in range(7):
            with db.transaction(write=False) as s:
                s.execute(text('SELECT 1'))
                statements.clear()
                t = time.perf_counter()
                rows = f(s)
                times.append((time.perf_counter() - t) * 1000)
        out['worklist'][name] = {'rows': len(rows), 'statements': len(statements), 'ms': round(statistics.median(times[2:]), 1)}
        print(f"work list, {name}: {out['worklist'][name]}", flush=True)
    with db.transaction(write=False) as s:
        t = []
        for _ in range(10):
            a = time.perf_counter(); s.execute(text('SELECT 1')); t.append((time.perf_counter() - a) * 1000)
        out['round_trip_ms'] = round(statistics.median(t), 1)
        out['model'] = [[m.modelversion, m.state, m.metrics['auc']] for m in s.scalars(select(UnderwritingModel))]
    # close the 50 simulated quotes so that they do not fill the work list of the demonstration
    with db.transaction(services.POLICY, write=False) as s:
        ids = s.scalars(select(Contract.contractid).join(Contract.billing).where(Contract.status == 'Quoted', Contract.contractnumber.like('Q%'))).all()
    for cid in ids:
        services.decline(cid, 'Simulated quote of the cloud verification', actor='simulation')
    (ROOT / 'evidence' / 'cloud_verification.json').write_text(json.dumps(out, indent=1), encoding='utf-8')
    print('saved evidence/cloud_verification.json', flush=True)


if __name__ == '__main__':
    main()
