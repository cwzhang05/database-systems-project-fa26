"""The baseline is the Part III model: same scores, same quality."""
import csv

import config
import db
import model
import orm
import pipeline
from conftest import HEALTHY, SEVERE


def test_baseline_reproduces_part3_scores():
    with db.transaction(write=False) as s:
        counties = pipeline.county_inputs(s)
        m = s.get(orm.UnderwritingModel, model.BASELINE).parameters
    rows, _ = model.load_corpus(counties, config.PART3_ML / 'data')
    with open(config.PART3_ML / 'results' / 'contract_scores.csv', newline='') as f:
        published = {r['contractid']: float(r['risk_score']) for r in csv.DictReader(f)}
    diff = [abs(p - published[r['ContractID']]) for r, p in zip(rows, model.predict(rows, m))]
    assert len(diff) == 12000 and max(diff) < 0.0002


def test_baseline_quality_matches_part3():
    with db.transaction(write=False) as s:
        metrics = s.get(orm.UnderwritingModel, model.BASELINE).metrics
    assert abs(metrics['auc'] - 0.7686) < 0.0005 and abs(metrics['gender_ratio'] - 0.811) < 0.005


def test_text_changes_the_score(quote):
    ids = [quote(t) for t in (SEVERE, HEALTHY)]
    with db.transaction(write=False) as s:
        a, b = (s.get(orm.QuoteApplication, i).currentscore for i in ids)
    assert a > 2 * b
