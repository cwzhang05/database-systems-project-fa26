"""How often does a candidate pass the gate?  Ten independent batches of 24 simulated outcomes are
each added to the Part III training data and compared with the baseline.  Nothing is activated.
Writes evidence/gate_stability.json"""
import json
import os
import random
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
os.environ['P4_RUNTIME'] = tempfile.mkdtemp(prefix='p4_gate_')
os.environ.pop('P4_DATABASE_URL', None)
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'tools')]
import db  # noqa: E402
import model  # noqa: E402
import pipeline  # noqa: E402
import services  # noqa: E402
import simulate  # noqa: E402

db.migrate()
pipeline.register_baseline()
with db.transaction(write=False) as s:
    counties, base = pipeline.county_inputs(s), services.active_model(s)
(train, y), (test, y_test) = pipeline.load_split(counties)
_, reference = model.evaluate(test, y_test, base.parameters)
out = []
for seed in range(1, 11):
    ids = simulate.issue_labelled(24, seed)
    with db.transaction(write=False) as s:
        cases = services.features(s, ids)
        label = {c: int(v) for c, _, v in pipeline.outcome_labels(s)}
    params = model.fit(train + [r for _, _, r in cases], np.concatenate([y, [label[c] for c, _, _ in cases]]).astype(int))
    _, m = model.evaluate(test, y_test, params)
    ok = m['auc'] >= reference['auc'] - pipeline.AUC_TOLERANCE and m['gender_ratio'] >= pipeline.MIN_GENDER_RATIO
    out.append({'batch': seed, 'auc': m['auc'], 'gender_ratio': m['gender_ratio'], 'passed': bool(ok)})
result = {'baseline': {k: reference[k] for k in ('auc', 'gender_ratio', 'review_rate_gender', 'review_rate_age')}, 'batches': out,
          'passed': sum(x['passed'] for x in out)}
(ROOT / 'evidence' / 'gate_stability.json').write_text(json.dumps(result, indent=1), encoding='utf-8')
print(json.dumps(result))
