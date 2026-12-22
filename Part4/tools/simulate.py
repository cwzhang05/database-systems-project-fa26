"""Synthetic applicants for demonstrations, tests and measurements (no real person is used).

    python Part4/tools/simulate.py 25        quotes, approves, issues and labels 25 policies

The texts use the phrase bank of the Part III generator (ml/make_sample_data.py) plus three new
high-risk phrases, so a retraining has new words to learn.
"""
import datetime as dt
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import db  # noqa: E402
import pipeline  # noqa: E402
import services  # noqa: E402

LOW = ['Denies tobacco use', 'No family history of chronic disease', 'Exercises five times per week',
       'Body mass index in the normal range', 'No current medication', 'Denies alcohol use',
       'Routine physical examination unremarkable', 'No hospitalisation in the last five years']
HIGH = ['Current smoker one pack per day', 'History of type two diabetes managed with metformin',
        'Chronic obstructive pulmonary disease', 'Hospitalisation for chest pain', 'Body mass index above thirty five',
        'Irregular sleep night shift', 'Exposed to dust at the construction site', 'Father died of myocardial infarction']
NEW = ['Leukemia treated with chemotherapy', 'Dialysis twice per week', 'Insulin pump therapy started']
END = ['Questionnaire completed in English', 'Signature and date present on every page']
FIRST = ['Alex', 'Blake', 'Casey', 'Drew', 'Emery', 'Finley', 'Harper', 'Jordan', 'Kendall', 'Logan', 'Morgan', 'Quinn']
ZIPS = ['10001', '37725', '60601', '77002', '30303', '98101', '39201', '02108']


def text(rng, severe):
    bank = rng.sample(HIGH, 5) + rng.sample(NEW, 2) if severe else rng.sample(LOW, 6)
    return ' '.join(f'{p}.' for p in rng.sample(bank, len(bank)) + END + [f'{rng.randrange(10**7):07d}.'])


def applicant(rng, plans, severe=None):
    severe = rng.random() < 0.35 if severe is None else severe
    age = rng.randint(45, 74) if severe else rng.randint(22, 60)
    plan = rng.choice(plans)
    form = {'product': str(plan.productid), 'riders': [str(r.productid) for r in plan.riders if rng.random() < 0.4],
            'coverage': str(rng.randrange(10, 151) * 1000), 'payment': rng.choice(list(services.MONTHS)),
            'first': rng.choice(FIRST), 'last': 'Sample', 'gender': rng.choice('FM'), 'zip': rng.choice(ZIPS),
            'dob': (dt.date.today() - dt.timedelta(days=round(age * 365.25) + rng.randint(5, 350))).isoformat()}
    return form, text(rng, severe), severe


def issue_labelled(count, seed=1):
    """Run `count` applications through the whole workflow and record their outcome."""
    rng, plans, ids = random.Random(seed), services.plans(), []
    for i in range(count):
        form, words, severe = applicant(rng, plans, severe=i % 2 == 0)
        cid = services.create_quote(form, words.encode(), f'questionnaire_{i + 1}.txt', actor='simulation')
        services.approve(cid, 'Substandard 2' if severe else 'Standard', 'Simulated underwriting decision', actor='simulation')
        services.pay_and_issue(cid, actor='simulation')
        services.record_outcome(cid, rng.random() < (0.85 if severe else 0.05), actor='simulation')
        ids.append(cid)
    return ids


if __name__ == '__main__':
    db.migrate()
    pipeline.register_baseline()
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else random.randrange(10**6)
    done = issue_labelled(int(sys.argv[1]) if len(sys.argv) > 1 else 25, seed)
    print(f'{len(done)} policies issued and labelled; the running monitor will react within its interval')
