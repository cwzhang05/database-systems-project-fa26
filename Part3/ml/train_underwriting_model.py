"""
train_underwriting_model.py
---------------------------
Underwriting risk model that combines STRUCTURED data (contract and party
attributes, county risk from the county model) with UNSTRUCTURED data (OCR text
of the underwriting questionnaire or medical record).  Report Section 5.3.

Data    data/contract_sample.csv, data/document_ocr.csv   (make_sample_data.py, synthetic)
        lake_results/county_risk_score.csv                (train_county_model.py, real lake)
Target  ClaimOccurred: a claim within 12 months of issue (1) or not (0)

Steps
    1. features
         structured: age, benefit count, coverage, premium, gender, line of business,
                     account type, payment mode, predicted county diabetes % and tier
         text:       TF-IDF of the OCR text (single words, English stop words removed),
                     page count and OCR confidence
    2. stratified split 70 % training / 30 % test (random_state 42)
    3. models: logistic regression on structured data only, logistic regression on
       structured + text, random forest on structured + text
    4. metrics on the test set: ROC-AUC, precision and recall in the top 10 % of scores
    5. most informative text terms (logistic regression coefficients)
    6. fairness check of the selected model: review rate and true-positive rate by
       age band and gender when the top 10 % of scores is sent to review
    7. outputs: results/, figures/, models/

Run     python train_underwriting_model.py        (about 20 s)
"""
import json
from pathlib import Path

import joblib
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score, roc_curve
from sklearn.model_selection import train_test_split
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

HERE = Path(__file__).resolve().parent
DATA, RES, FIG, MOD = HERE / 'data', HERE / 'results', HERE / 'figures', HERE / 'models'
for d in (RES, FIG, MOD):
    d.mkdir(exist_ok=True)

SEED = 42
REVIEW_SHARE = 0.10                     # the review queue holds 10 % of the new business
MODEL_VERSION = 'uw-risk-v1.0'
NUMERIC = ['InsuredAge', 'BenefitCount', 'CoverageAmount', 'AnnualPremium', 'CountyPredictedDiabetes']
CATEGORICAL = ['Gender', 'LineOfBusiness', 'AccountType', 'PaymentMode', 'CountyRiskTier']
DOC_NUMERIC = ['PageCount', 'OCRConfidence']

plt.rcParams.update({'font.family': 'Times New Roman', 'font.size': 10, 'figure.dpi': 150})


def load():
    c = pd.read_csv(DATA / 'contract_sample.csv', dtype={'CountyFIPS': str})
    d = pd.read_csv(DATA / 'document_ocr.csv')
    r = pd.read_csv(HERE / 'lake_results' / 'county_risk_score.csv', dtype={'countyfips': str})
    r = r.rename(columns={'countyfips': 'CountyFIPS', 'predicted_diabetes': 'CountyPredictedDiabetes',
                          'risk_tier': 'CountyRiskTier'})[['CountyFIPS', 'CountyPredictedDiabetes', 'CountyRiskTier']]
    df = c.merge(d, on='ContractID').merge(r, on='CountyFIPS', how='left')
    df['CountyPredictedDiabetes'] = df['CountyPredictedDiabetes'].fillna(df['CountyPredictedDiabetes'].median())
    df['CountyRiskTier'] = df['CountyRiskTier'].fillna('Unknown')
    return df


def structured_block():
    return ('structured', make_pipeline(StandardScaler()), NUMERIC), \
           ('categories', OneHotEncoder(handle_unknown='ignore'), CATEGORICAL)


def text_block():
    return ('text', TfidfVectorizer(stop_words='english', min_df=5, max_features=300, sublinear_tf=True),
            'ExtractedText'), ('document', StandardScaler(), DOC_NUMERIC)


def top_share_metrics(y, p, share=REVIEW_SHARE):
    cut = np.quantile(p, 1 - share)
    flag = p >= cut
    return flag, round(float(y[flag].mean()), 4), round(float(y[flag].sum() / y.sum()), 4)


def main():
    df = load()
    y = df['ClaimOccurred'].values
    tr, te = train_test_split(np.arange(len(df)), test_size=0.30, stratify=y, random_state=SEED)
    base_rate = float(y[te].mean())

    models = {
        'Logistic regression - structured only': make_pipeline(
            ColumnTransformer(list(structured_block())), LogisticRegression(max_iter=2000, C=1.0)),
        'Logistic regression - structured + text': make_pipeline(
            ColumnTransformer(list(structured_block()) + list(text_block())), LogisticRegression(max_iter=2000, C=1.0)),
        'Random forest - structured + text': make_pipeline(
            ColumnTransformer(list(structured_block()) + list(text_block())),
            RandomForestClassifier(n_estimators=400, min_samples_leaf=10, n_jobs=-1, random_state=SEED)),
    }
    rows, scores = [], {}
    for name, m in models.items():
        m.fit(df.iloc[tr], y[tr])
        p = m.predict_proba(df.iloc[te])[:, 1]
        scores[name] = p
        _, prec, rec = top_share_metrics(y[te], p)
        rows.append({'model': name, 'roc_auc': round(roc_auc_score(y[te], p), 4),
                     'precision_top10': prec, 'recall_top10': rec,
                     'lift_top10': round(prec / base_rate, 2)})
    comp = pd.DataFrame(rows)
    comp.to_csv(RES / 'model_comparison.csv', index=False)
    print(comp.to_string(index=False))
    best_name = comp.sort_values('roc_auc', ascending=False).iloc[0]['model']
    best = models[best_name]

    # ---- informative OCR terms (logistic regression, structured + text)
    lr = models['Logistic regression - structured + text']
    ct, clf = lr.steps[0][1], lr.steps[1][1]
    names = ct.get_feature_names_out()
    coef = pd.Series(clf.coef_[0], index=names)
    terms = coef[coef.index.str.startswith('text__')].rename(lambda s: s[6:])
    sel = pd.concat([terms.nlargest(8), terms.nsmallest(5)])
    text = df['ExtractedText'].str.lower()
    term_rows = []
    for t, w in sel.items():
        has = text.str.contains(rf'\b{t}\b', regex=True).values
        term_rows.append({'term': t, 'coefficient': round(float(w), 3), 'documents': int(has.sum()),
                          'claim_rate_with': round(float(y[has].mean()), 3),
                          'claim_rate_without': round(float(y[~has].mean()), 3)})
    pd.DataFrame(term_rows).to_csv(RES / 'text_terms.csv', index=False)

    # ---- fairness check of the selected model (review = top 10 % of scores)
    p = scores[best_name]
    flag, _, _ = top_share_metrics(y[te], p)
    t = df.iloc[te].copy()
    t['flag'], t['y'] = flag, y[te]
    t['AgeBand'] = pd.cut(t['InsuredAge'], [17, 34, 49, 64, 120], labels=['18-34', '35-49', '50-64', '65+'])
    fair = []
    for attr in ('AgeBand', 'Gender'):
        g = t.groupby(attr, observed=True)
        part = pd.DataFrame({'attribute': attr, 'group': g.size().index.astype(str), 'contracts': g.size().values,
                             'claim_rate': g['y'].mean().round(3).values,
                             'review_rate': g['flag'].mean().round(3).values,
                             'tpr': g.apply(lambda x: x.loc[x.y == 1, 'flag'].mean(), include_groups=False).round(3).values})
        part['disparate_impact'] = round(part['review_rate'].min() / part['review_rate'].max(), 3)
        fair.append(part)
    fair = pd.concat(fair)
    fair.to_csv(RES / 'fairness.csv', index=False)
    print(fair.to_string(index=False))

    # ---- scores of all contracts with the selected model (stored in the lake, bucket ml)
    best.fit(df.iloc[tr], y[tr])
    all_p = best.predict_proba(df)[:, 1]
    cut = np.quantile(all_p[te], 1 - REVIEW_SHARE)
    pd.DataFrame({'contractid': df['ContractID'], 'modelversion': MODEL_VERSION,
                  'risk_score': all_p.round(4), 'review_flag': (all_p >= cut).astype(int)}) \
        .to_csv(RES / 'contract_scores.csv', index=False)
    joblib.dump({'model': best, 'version': MODEL_VERSION, 'review_cutoff': float(cut)}, MOD / 'underwriting_model.pkl')

    metrics = {'data': {'contracts': int(len(df)), 'train': int(len(tr)), 'test': int(len(te)),
                        'base_rate_test': round(base_rate, 4), 'source': 'synthetic (make_sample_data.py)'},
               'selected_model': best_name, 'model_version': MODEL_VERSION,
               'review_share': REVIEW_SHARE, 'review_cutoff': round(float(cut), 4),
               'comparison': rows,
               'text_features': int(len(terms))}
    (RES / 'metrics.json').write_text(json.dumps(metrics, indent=2))

    # ---- figures
    fig, ax = plt.subplots(figsize=(4.6, 4.2))
    for name, pp in scores.items():
        fpr, tpr, _ = roc_curve(y[te], pp)
        ax.plot(fpr, tpr, label=f'{name} (AUC {roc_auc_score(y[te], pp):.3f})')
    ax.plot([0, 1], [0, 1], 'k--', lw=0.8)
    ax.set_xlabel('False positive rate'); ax.set_ylabel('True positive rate')
    ax.set_title('ROC curves on the test set')
    ax.legend(frameon=False, fontsize=7, loc='lower right'); fig.tight_layout()
    fig.savefig(FIG / 'roc_curves.png'); plt.close(fig)

    tt = pd.DataFrame(term_rows).sort_values('coefficient')
    fig, ax = plt.subplots(figsize=(5.6, 3.8))
    ax.barh(tt['term'], tt['coefficient'], color=np.where(tt['coefficient'] > 0, '#C44E52', '#4C72B0'))
    ax.axvline(0, color='k', lw=0.6)
    ax.set_xlabel('Logistic regression coefficient (TF-IDF term)')
    ax.set_title('OCR terms that raise (red) or lower (blue) the claim risk')
    fig.tight_layout(); fig.savefig(FIG / 'text_terms.png'); plt.close(fig)
    print('selected:', best_name, '->', RES)


if __name__ == '__main__':
    main()
