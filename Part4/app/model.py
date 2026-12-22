"""Underwriting text model of Part III: features, training, evaluation and scoring.

The definition is the model selected in Part III (logistic regression on structured data and
TF-IDF of the document text, same parameters, same 70/30 split).  A fitted model is exported to a
JSON document that is stored in ml.underwriting_model; scoring needs only NumPy and that row, so no
pickle file has to be shipped or trusted.
"""
import csv
import hashlib
import math
import re
from collections import Counter

import numpy as np

import config

BASELINE = 'uw-risk-v1.0'
SEED, REVIEW_SHARE = 42, 0.10
NUMERIC = ['InsuredAge', 'BenefitCount', 'CoverageAmount', 'AnnualPremium', 'CountyPredictedDiabetes']
CATEGORICAL = ['Gender', 'LineOfBusiness', 'AccountType', 'PaymentMode', 'CountyRiskTier']
DOCUMENT = ['PageCount', 'OCRConfidence']
CORPUS = ('contract_sample.csv', 'document_ocr.csv')
AGE_BANDS = [(18, 34), (35, 49), (50, 64), (65, 120)]


# ------------------------------------------------------------------ training corpus
def read_csv(path):
    with open(path, encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def corpus_hash(folder=None):
    h = hashlib.sha256()
    for name in CORPUS:
        h.update((folder or config.TRAINING).joinpath(name).read_bytes())
    return h.hexdigest()


def load_corpus(counties, folder=None):
    """Join and validate the labelled files; any defect raises ValueError and stops the training."""
    folder = folder or config.TRAINING
    contracts, docs = (read_csv(folder / name) for name in CORPUS)
    by_contract = {}
    for d in docs:
        if d['ContractID'] in by_contract:
            raise ValueError(f"two documents for {d['ContractID']}")
        if not d['ExtractedText'].strip():
            raise ValueError(f"empty text for {d['ContractID']}")
        if int(d['PageCount']) < 1 or not 0 <= float(d['OCRConfidence']) <= 1:
            raise ValueError(f"invalid page count or confidence for {d['ContractID']}")
        by_contract[d['ContractID']] = d
    ids = [c['ContractID'] for c in contracts]
    if len(set(ids)) != len(ids) or set(ids) != set(by_contract):
        raise ValueError('contracts and documents do not match one to one')
    if any(c['ClaimOccurred'] not in ('0', '1') for c in contracts):
        raise ValueError('a label is not 0 or 1')
    rows = [with_county({**c, **by_contract[c['ContractID']]}, counties) for c in contracts]
    return rows, np.array([int(c['ClaimOccurred']) for c in contracts])


def with_county(row, counties):
    c = counties.get(row['CountyFIPS'])
    row['CountyPredictedDiabetes'], row['CountyRiskTier'] = c if c else (None, 'Unknown')
    return row


# ------------------------------------------------------------------ scoring (NumPy only)
def tokens(text):
    return re.findall(r'(?u)\b\w\w+\b', text.lower())


def matrix(rows, m):
    """Feature matrix with the fitted transformation of model document m."""
    def num(names, mean, scale):
        raw = [[m['county_default'] if r[k] is None else float(r[k]) for k in names] for r in rows]
        return (np.array(raw, dtype=float) - np.array(mean)) / np.array(scale)
    cats = np.array([[float(str(r[k]) == v) for k, vals in zip(CATEGORICAL, m['categories']) for v in vals] for r in rows])
    text = np.zeros((len(rows), len(m['vocabulary'])))
    for i, r in enumerate(rows):
        for word, k in Counter(tokens(r['ExtractedText'])).items():
            j = m['vocabulary'].get(word)
            if j is not None:
                text[i, j] = (1 + math.log(k)) * m['idf'][j]
        norm = np.linalg.norm(text[i])
        if norm:
            text[i] /= norm
    return np.hstack([num(NUMERIC, m['numeric_mean'], m['numeric_scale']), cats, text,
                      num(DOCUMENT, m['document_mean'], m['document_scale'])])


def predict(rows, m):
    z = matrix(rows, m) @ np.array(m['weights']) + m['intercept']
    return 1 / (1 + np.exp(-z))


# ------------------------------------------------------------------ training (scikit-learn)
def split(y):
    """The fixed split of Part III: the 30 % test rows are never used to fit any version."""
    from sklearn.model_selection import train_test_split
    return train_test_split(np.arange(len(y)), test_size=0.30, stratify=y, random_state=SEED)


def fit(rows, y):
    """Fit the whole pipeline, including the vocabulary, so new words can enter the model."""
    from scipy.sparse import csr_matrix, hstack
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import OneHotEncoder, StandardScaler
    default = float(np.median([r['CountyPredictedDiabetes'] for r in rows if r['CountyPredictedDiabetes'] is not None]))
    num = np.array([[default if r[k] is None else float(r[k]) for k in NUMERIC] for r in rows], dtype=float)
    doc = np.array([[float(r[k]) for k in DOCUMENT] for r in rows], dtype=float)
    s_num, s_doc = StandardScaler().fit(num), StandardScaler().fit(doc)
    enc = OneHotEncoder(handle_unknown='ignore').fit([[str(r[k]) for k in CATEGORICAL] for r in rows])
    tfidf = TfidfVectorizer(stop_words='english', min_df=5, max_features=300, sublinear_tf=True)
    text = tfidf.fit_transform([r['ExtractedText'] for r in rows])
    x = hstack([csr_matrix(s_num.transform(num)), enc.transform([[str(r[k]) for k in CATEGORICAL] for r in rows]),
                text, csr_matrix(s_doc.transform(doc))]).tocsr()
    clf = LogisticRegression(max_iter=2000, C=1.0).fit(x, y)
    return {'numeric_mean': s_num.mean_.tolist(), 'numeric_scale': s_num.scale_.tolist(),
            'document_mean': s_doc.mean_.tolist(), 'document_scale': s_doc.scale_.tolist(),
            'categories': [c.tolist() for c in enc.categories_],
            'vocabulary': {w: int(j) for w, j in tfidf.vocabulary_.items()}, 'idf': tfidf.idf_.tolist(),
            'weights': clf.coef_[0].tolist(), 'intercept': float(clf.intercept_[0]), 'county_default': default}


# ------------------------------------------------------------------ evaluation
def evaluate(rows, y, m):
    """Quality and fairness on the fixed test rows; the review queue is the top 10 % of scores."""
    from sklearn.metrics import roc_auc_score
    p = predict(rows, m)
    cut = float(np.quantile(p, 1 - REVIEW_SHARE))
    flag = p >= cut
    rate = lambda mask: round(float(flag[mask].mean()), 4)
    gender = np.array([r['Gender'] for r in rows])
    age = np.array([float(r['InsuredAge']) for r in rows])
    by_gender = {g: rate(gender == g) for g in ('F', 'M')}
    by_age = {f'{a}-{b}' if b < 100 else f'{a}+': rate((age >= a) & (age <= b)) for a, b in AGE_BANDS}
    return cut, {'auc': round(float(roc_auc_score(y, p)), 4), 'precision_top10': round(float(y[flag].mean()), 4),
                 'recall_top10': round(float(y[flag].sum() / y.sum()), 4), 'review_rate_gender': by_gender,
                 'gender_ratio': round(min(by_gender.values()) / max(by_gender.values()), 3),
                 'review_rate_age': by_age, 'test_rows': len(rows)}
