"""
train_county_model.py
---------------------
County chronic-disease model, trained on the REAL merged data set of Part II
(curated lake zone; the same rows as table IndicatorObservation in the database).

Data    lake_data/indicatorobservation.csv   57,218 county x indicator x year values
        lake_data/county.csv                 3,230 counties
        lake_data/healthindicator.csv        20 indicators (CDC PLACES, CHR, EPA AQS)
        (copied unchanged from Part II datalake/curated/pg)

Question
    Which county-level risk factors explain the prevalence of chronic disease, and
    which counties carry a higher expected burden?  Insurance use: county risk tier
    shown to the underwriter and used in the rate review (report Section 5.2).

Steps (report Section 5.2)
    1. pivot the lake to one row per county, latest value of each indicator
    2. data-science optimization: standardize, PCA on the 13 risk-factor/context
       indicators -> explained variance, loadings, and the KEY indicators
       (one representative per component, Jolliffe's B4 rule)
    3. supervised: target = diagnosed diabetes % (PLACES_DIABETES).  Models compared
       with 5-fold GroupKFold BY STATE (no county of a test state is seen in
       training -> no spatial leakage): linear regression (all indicators),
       linear regression on the PCA-selected key indicators, PCA regression,
       random forest
    4. permutation importance of the best model
    5. unsupervised: K-means on the leading principal components (k by silhouette)
       -> county segments; risk tier = tercile of the out-of-fold prediction
    6. write lake_results/, lake_figures/, models/; schema/05_ml_results.sql loads
       county_risk_score.csv and pca_loadings.csv into the ml schema.

Run     python train_county_model.py            (about 30 s)
"""
import json
from pathlib import Path

import joblib
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.decomposition import PCA
from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score, silhouette_score
from sklearn.model_selection import GroupKFold, cross_val_predict
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

HERE = Path(__file__).resolve().parent
DATA = HERE / 'lake_data'
RES, FIG, MOD = HERE / 'lake_results', HERE / 'lake_figures', HERE / 'models'
for d in (RES, FIG, MOD):
    d.mkdir(exist_ok=True)

SEED = 42
MODEL_VERSION = 'county-diab-v1.0'
SEGMENT_VERSION = 'county-segment-v1.0'
TARGET = 'PLACES_DIABETES'
# risk factors and context only: other disease outcomes (CHD, stroke, COPD, cancer,
# asthma) are NOT used as predictors, they are co-outcomes of the same population
FEATURES = ['PLACES_CSMOKING', 'PLACES_BINGE', 'PLACES_LPA', 'PLACES_FOODINSECU',
            'PLACES_MHLTH', 'PLACES_DEPRESSION', 'PLACES_SLEEP', 'PLACES_OBESITY',
            'PLACES_BPHIGH', 'PLACES_HIGHCHOL', 'CHR_PCT_65PLUS', 'CHR_MEDIAN_INCOME',
            'CHR_PCT_RURAL']
# EPA_MEDIAN_AQI is excluded: the EPA monitors cover only 964 of the 2,956 counties
# (70 % missing). Imputing it creates an artificial constant that PCA then reports
# as a separate component, so it is kept in the lake but not used by the model.
EXCLUDED = {'EPA_MEDIAN_AQI': 'monitor coverage 964 of 2,956 counties (70 % missing)'}
VAR_TARGET = 0.85            # PCA: keep the components that explain 85 % of variance

plt.rcParams.update({'font.family': 'Times New Roman', 'font.size': 10, 'figure.dpi': 150})


# ---------------------------------------------------------------- 1. data
def load():
    obs = pd.read_csv(DATA / 'indicatorobservation.csv', dtype={'CountyFIPS': str})
    county = pd.read_csv(DATA / 'county.csv', dtype={'CountyFIPS': str})
    ind = pd.read_csv(DATA / 'healthindicator.csv')
    # latest year per indicator and county (each indicator has one release year here)
    obs = obs.sort_values('DataYear').drop_duplicates(['IndicatorID', 'CountyFIPS'], keep='last')
    wide = obs.pivot(index='CountyFIPS', columns='IndicatorID', values='Value')
    wide = county.set_index('CountyFIPS').join(wide, how='inner')
    wide['CHR_MEDIAN_INCOME'] = np.log(wide['CHR_MEDIAN_INCOME'])   # income is log-normal
    wide = wide[wide[TARGET].notna()].copy()                         # counties with a target value
    names = ind.set_index('IndicatorID')['IndicatorName'].to_dict()
    return wide, names


def regression_scores(name, model, X, y, groups):
    pred = cross_val_predict(model, X, y, groups=groups, cv=GroupKFold(n_splits=5))
    return {'model': name,
            'r2': round(r2_score(y, pred), 4),
            'rmse': round(float(np.sqrt(mean_squared_error(y, pred))), 4),
            'mae': round(mean_absolute_error(y, pred), 4)}, pred


def main():
    df, names = load()
    X, y, groups = df[FEATURES], df[TARGET].values, df['StateCode'].values
    missing = X.isna().mean().round(4).to_dict()
    print(f'{len(df)} counties, {len(FEATURES)} features; missing share: '
          f'{ {k: v for k, v in missing.items() if v > 0} }')

    # ------------------------------------------------------------ 2. PCA
    prep = make_pipeline(SimpleImputer(strategy='median'), StandardScaler())
    Z = prep.fit_transform(X)
    pca_full = PCA(random_state=SEED).fit(Z)
    evr = pca_full.explained_variance_ratio_
    k = int(np.searchsorted(np.cumsum(evr), VAR_TARGET) + 1)
    loadings = pd.DataFrame(pca_full.components_[:k].T, index=FEATURES,
                            columns=[f'PC{i+1}' for i in range(k)])
    # key indicators (Jolliffe's method B4): for each kept component, in order, the
    # indicator with the largest absolute loading that is not chosen yet. Each key
    # indicator is the best single representative of one independent direction.
    key = []
    for c in loadings.columns:
        f = loadings[c].abs().drop(key).idxmax()
        key.append(f)
    # communality = share of an indicator's variance reproduced by the kept components
    key_score = (loadings ** 2 * pca_full.explained_variance_[:k]).sum(axis=1).sort_values(ascending=False)
    print(f'PCA: {k} components explain {np.cumsum(evr)[k-1]:.1%}; key indicators: {key}')

    pd.DataFrame({'component': np.arange(1, len(evr) + 1), 'explained_variance': evr.round(4),
                  'cumulative': np.cumsum(evr).round(4)}).to_csv(RES / 'pca_explained.csv', index=False)
    long = loadings.reset_index().melt(id_vars='index', var_name='component', value_name='loading')
    long = long.rename(columns={'index': 'indicatorid'})
    long['component'] = long['component'].str[2:].astype(int)
    long['explained_variance'] = long['component'].map(lambda c: round(float(evr[c - 1]), 4))
    long['loading'] = long['loading'].round(4)
    long[['component', 'indicatorid', 'loading', 'explained_variance']].to_csv(
        RES / 'pca_loadings.csv', index=False)
    pd.DataFrame({'indicatorid': key_score.index, 'indicator': [names[f] for f in key_score.index],
                  'communality': key_score.values.round(4),
                  'key_for_component': [f'PC{key.index(f) + 1}' if f in key else '' for f in key_score.index]}).to_csv(RES / 'pca_key_indicators.csv', index=False)

    # ------------------------------------------------------------ 3. regression
    imp_scale = lambda: [SimpleImputer(strategy='median'), StandardScaler()]
    candidates = {
        'Linear regression (13 indicators)': make_pipeline(*imp_scale(), LinearRegression()),
        f'Linear regression ({k} key indicators)': make_pipeline(*imp_scale(), LinearRegression()),
        f'PCA regression ({k} components)': make_pipeline(*imp_scale(), PCA(n_components=k, random_state=SEED), LinearRegression()),
        'Random forest (13 indicators)': make_pipeline(SimpleImputer(strategy='median'),
                                                       RandomForestRegressor(n_estimators=300, min_samples_leaf=5,
                                                                             n_jobs=-1, random_state=SEED)),
    }
    rows, preds = [], {}
    for name, model in candidates.items():
        cols = key if 'key indicators' in name else FEATURES
        r, p = regression_scores(name, model, X[cols], y, groups)
        rows.append(r)
        preds[name] = p
    comp = pd.DataFrame(rows)
    comp.to_csv(RES / 'model_comparison.csv', index=False)
    print(comp.to_string(index=False))

    diab = comp.sort_values('r2', ascending=False)
    best_name = diab.iloc[0]['model']
    best = candidates[best_name]
    best_cols = key if 'key indicators' in best_name else FEATURES
    oof = preds[best_name]
    best.fit(X[best_cols], y)

    # ------------------------------------------------------------ 4. importance
    pi = permutation_importance(best, X[best_cols], y, n_repeats=10, random_state=SEED, scoring='r2')
    imp = pd.DataFrame({'indicatorid': best_cols, 'indicator': [names[f] for f in best_cols],
                        'importance_r2_drop': pi.importances_mean.round(4),
                        'std': pi.importances_std.round(4)}).sort_values('importance_r2_drop', ascending=False)
    imp.to_csv(RES / 'permutation_importance.csv', index=False)

    # ------------------------------------------------------------ 5. segments
    pcs = PCA(n_components=k, random_state=SEED).fit_transform(Z)
    sil = {}
    for c in range(3, 7):
        sil[c] = silhouette_score(pcs, KMeans(c, n_init=20, random_state=SEED).fit_predict(pcs))
    n_seg = max(sil, key=sil.get)
    km = KMeans(n_seg, n_init=20, random_state=SEED).fit(pcs)
    df['segment'] = km.labels_
    df['predicted'] = oof
    prof = df.groupby('segment').agg(counties=(TARGET, 'size'), diabetes_pct=(TARGET, 'mean'),
                                     obesity_pct=('PLACES_OBESITY', 'mean'),
                                     smoking_pct=('PLACES_CSMOKING', 'mean'), inactivity_pct=('PLACES_LPA', 'mean'),
                                     age65_pct=('CHR_PCT_65PLUS', 'mean'),
                                     median_income=('CHR_MEDIAN_INCOME', lambda s: float(np.exp(s).median())),
                                     rural_pct=('CHR_PCT_RURAL', 'mean')).round(2)
    # label segments by their diabetes burden (lowest -> highest)
    order = prof['diabetes_pct'].rank().astype(int)
    labels = {}
    for s in prof.index:
        r = prof.loc[s]
        burden = ['Lowest', 'Low', 'Elevated', 'High', 'Highest', 'Very high'][order[s] - 1] if n_seg > 3 \
            else ['Low', 'Medium', 'High'][order[s] - 1]
        kind = 'rural' if r.rural_pct > 60 else ('urban' if r.rural_pct < 25 else 'mixed')
        labels[s] = f'{burden} burden, {kind}'
    prof.insert(0, 'segment_label', [labels[s] for s in prof.index])
    prof.to_csv(RES / 'segment_profile.csv')
    print(prof.to_string())

    # risk tier = tercile of the out-of-fold predicted diabetes prevalence
    q1, q2 = np.quantile(oof, [1 / 3, 2 / 3])
    tier = np.where(oof >= q2, 'High', np.where(oof >= q1, 'Medium', 'Low'))
    out = pd.DataFrame({'countyfips': df.index, 'modelversion': MODEL_VERSION,
                        'observed_diabetes': df[TARGET].round(2).values,
                        'predicted_diabetes': np.round(oof, 2),
                        'segment': df['segment'].values,
                        'segment_label': df['segment'].map(labels).values,
                        'risk_tier': tier})
    out.to_csv(RES / 'county_risk_score.csv', index=False)

    best_row = diab.iloc[0]
    key_row = diab[diab.model.str.contains('key indicators')].iloc[0]
    metrics = {
        'data': {'source': 'Part II curated lake (CDC PLACES 2023, CHR 2024 release, EPA AQS 2023)',
                 'counties': int(len(df)), 'states': int(df['StateCode'].nunique()),
                 'features': FEATURES, 'excluded': EXCLUDED, 'missing_share': missing},
        'validation': '5-fold GroupKFold by state (out-of-fold predictions)',
        'pca': {'components_kept': k, 'variance_explained': round(float(np.cumsum(evr)[k - 1]), 4),
                'explained_variance_ratio': evr[:k].round(4).tolist(), 'key_indicators': key},
        'best_model': {'name': best_name, 'r2': best_row.r2, 'rmse': best_row.rmse, 'mae': best_row.mae},
        'key_indicator_model': {'name': key_row.model, 'r2': key_row.r2, 'rmse': key_row.rmse},
        'tier_shares': out.risk_tier.value_counts().to_dict(),
        'segments': {'k': n_seg, 'silhouette': {str(c): round(v, 4) for c, v in sil.items()}},
        'risk_tier_cutoffs_pct': [round(float(q1), 2), round(float(q2), 2)],
        'model_versions': [MODEL_VERSION, SEGMENT_VERSION],
    }
    (RES / 'metrics.json').write_text(json.dumps(metrics, indent=2))
    joblib.dump({'prep': prep, 'model': best, 'features': best_cols, 'key': key,
                 'pca_k': k, 'kmeans': km, 'version': MODEL_VERSION}, MOD / 'county_model.pkl')

    # ------------------------------------------------------------ 6. figures
    short = {f: f.split('_', 1)[1].replace('MEDIAN_', '').replace('PCT_', '').title() for f in FEATURES}
    fig, ax = plt.subplots(figsize=(6, 3.2))
    ax.bar(range(1, len(evr) + 1), evr, color='#4C72B0', label='component')
    ax.plot(range(1, len(evr) + 1), np.cumsum(evr), 'o-', color='#C44E52', label='cumulative')
    ax.axhline(VAR_TARGET, ls='--', color='grey', lw=0.8)
    ax.axvline(k + 0.5, ls=':', color='grey', lw=0.8)
    ax.set_xlabel('Principal component'); ax.set_ylabel('Explained variance ratio')
    ax.set_title(f'PCA scree plot: {k} components reach {np.cumsum(evr)[k-1]:.0%}')
    ax.legend(frameon=False); fig.tight_layout(); fig.savefig(FIG / 'pca_scree.png'); plt.close(fig)

    fig, ax = plt.subplots(figsize=(6, 4.2))
    im = ax.imshow(loadings.values, cmap='RdBu_r', vmin=-0.7, vmax=0.7, aspect='auto')
    ax.set_yticks(range(len(FEATURES)), [short[f] for f in FEATURES])
    ax.set_xticks(range(k), loadings.columns)
    for i in range(len(FEATURES)):
        for j in range(k):
            ax.text(j, i, f'{loadings.values[i, j]:.2f}', ha='center', va='center', fontsize=7)
    fig.colorbar(im, ax=ax, shrink=0.8); ax.set_title('PCA loadings (standardized indicators)')
    fig.tight_layout(); fig.savefig(FIG / 'pca_loadings.png'); plt.close(fig)

    fig, ax = plt.subplots(figsize=(6, 4))
    for s in sorted(df['segment'].unique()):
        m = df['segment'].values == s
        ax.scatter(pcs[m, 0], pcs[m, 1], s=5, alpha=0.6, label=labels[s])
    ax.set_xlabel('PC1'); ax.set_ylabel('PC2'); ax.set_title(f'County segments (K-means, k={n_seg}) on PCA space')
    ax.legend(frameon=False, fontsize=7, markerscale=3); fig.tight_layout()
    fig.savefig(FIG / 'pca_segments.png'); plt.close(fig)

    fig, ax = plt.subplots(figsize=(4.2, 4))
    ax.scatter(y, oof, s=4, alpha=0.4)
    lim = [min(y.min(), oof.min()), max(y.max(), oof.max())]
    ax.plot(lim, lim, 'k--', lw=0.8)
    ax.set_xlabel('Observed diabetes prevalence (%)'); ax.set_ylabel('Predicted (out-of-fold, %)')
    ax.set_title(f'{best_name}\nR² = {best_row.r2:.3f} (held-out states)', fontsize=9)
    fig.tight_layout(); fig.savefig(FIG / 'pred_vs_actual.png'); plt.close(fig)

    fig, ax = plt.subplots(figsize=(6, 3.6))
    top = imp.iloc[::-1]
    ax.barh([short.get(f, f) for f in top.indicatorid], top.importance_r2_drop, xerr=top['std'], color='#55A868')
    ax.set_xlabel('Drop in R² when the indicator is shuffled'); ax.set_title('Permutation importance')
    fig.tight_layout(); fig.savefig(FIG / 'permutation_importance.png'); plt.close(fig)
    print('done ->', RES)


if __name__ == '__main__':
    main()
