-- =============================================================================
--  CSCI-GA.2433-001  Database Systems - Project Part III
--  07_cloud_analytics.sql : the county model (Model A) is prepared, trained,
--                           validated and applied INSIDE the cloud database
--                           (report Sections 5.5 and 7.1)
--
--  Run by cloud/deploy_part3.py in ONE transaction after 05 and before 06.
--  The same model can also be trained on a local computer with
--  ml/train_county_model.py (scikit-learn); that script is kept for model
--  exploration and as an offline alternative.  This file repeats the chosen
--  model where the data is stored, so no lake data leaves the database.
--
--    1. extract + filter : one row per county, the 13 indicators of Section 5.2.1
--    2. folds            : 5 groups of states (same greedy rule as GroupKFold)
--    3. train            : median imputation, standardization, PCA (power
--                          iteration), linear regression on 5 components
--    4. validate         : each fold is predicted by a model trained without its states
--    5. apply + store    : predictions, risk tiers, parameters, model registry
--  The file can be run again: the ml schema is rebuilt by 04 on every deployment.
-- =============================================================================

-- -----------------------------------------------------------------------------
-- Tables of the in-database analytics
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ml.feature_def (            -- model inputs, in a fixed order
    position     smallint     PRIMARY KEY,
    indicatorid  varchar(30)  NOT NULL UNIQUE REFERENCES healthindicator (indicatorid),
    use_log      boolean      NOT NULL DEFAULT false    -- income is log-normal: use ln(value)
);

CREATE TABLE IF NOT EXISTS ml.county_feature (         -- analysis data set (step 1)
    countyfips   char(5)      PRIMARY KEY REFERENCES county (countyfips),
    statecode    char(2)      NOT NULL,
    fold         smallint,                              -- validation group of the state (step 2)
    y            float8       NOT NULL,                 -- diagnosed diabetes %, the target
    x            float8[]     NOT NULL                  -- 13 indicators, NULL = missing
);

CREATE TABLE IF NOT EXISTS ml.model_parameter (        -- fitted parameters of a model version
    modelversion varchar(40)  NOT NULL REFERENCES ml.model_registry (modelversion),
    paramname    varchar(20)  NOT NULL,                 -- median, mean, sd, coefficient
    position     smallint     NOT NULL,                 -- feature, or component (0 = intercept)
    value        float8       NOT NULL,
    PRIMARY KEY (modelversion, paramname, position)
);

DELETE FROM ml.feature_def;
INSERT INTO ml.feature_def (position, indicatorid, use_log) VALUES
    (1, 'PLACES_CSMOKING', false),   (2, 'PLACES_BINGE', false),     (3, 'PLACES_LPA', false),
    (4, 'PLACES_FOODINSECU', false), (5, 'PLACES_MHLTH', false),     (6, 'PLACES_DEPRESSION', false),
    (7, 'PLACES_SLEEP', false),      (8, 'PLACES_OBESITY', false),   (9, 'PLACES_BPHIGH', false),
    (10, 'PLACES_HIGHCHOL', false),  (11, 'CHR_PCT_65PLUS', false),  (12, 'CHR_MEDIAN_INCOME', true),
    (13, 'CHR_PCT_RURAL', false);

-- -----------------------------------------------------------------------------
-- Step 1  extract + filter: latest value of each indicator per county, pivoted
--         into an array; only counties that have a diabetes value are kept
-- -----------------------------------------------------------------------------
TRUNCATE ml.county_feature;
INSERT INTO ml.county_feature (countyfips, statecode, y, x)
WITH latest AS (
    SELECT DISTINCT ON (o.indicatorid, o.countyfips) o.indicatorid, o.countyfips, o.value
    FROM indicatorobservation o
    WHERE o.indicatorid IN (SELECT indicatorid FROM ml.feature_def)
       OR o.indicatorid = 'PLACES_DIABETES'
    ORDER BY o.indicatorid, o.countyfips, o.datayear DESC
), cell AS (                                           -- county x feature, missing -> NULL
    SELECT c.countyfips, c.statecode, f.position,
           CASE WHEN f.use_log THEN ln(l.value) ELSE l.value END::float8 AS v
    FROM county c
    CROSS JOIN ml.feature_def f
    LEFT JOIN latest l ON l.countyfips = c.countyfips AND l.indicatorid = f.indicatorid
)
SELECT cell.countyfips, cell.statecode, t.value::float8, array_agg(cell.v ORDER BY cell.position)
FROM cell
JOIN latest t ON t.countyfips = cell.countyfips AND t.indicatorid = 'PLACES_DIABETES'
GROUP BY cell.countyfips, cell.statecode, t.value;

-- -----------------------------------------------------------------------------
-- Step 2  validation folds: states are taken from the largest to the smallest and
--         each goes to the fold with the fewest counties so far, so all counties
--         of a state are in the same fold (no county of a test state is seen in training)
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION ml.assign_folds(p_folds int DEFAULT 5) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    fold_size int[] := array_fill(0, ARRAY[p_folds]);
    s record;
    best int;
BEGIN
    FOR s IN SELECT statecode, count(*) AS n FROM ml.county_feature
             GROUP BY statecode ORDER BY count(*) DESC, statecode LOOP
        best := 1;
        FOR f IN 2..p_folds LOOP
            IF fold_size[f] < fold_size[best] THEN best := f; END IF;
        END LOOP;
        fold_size[best] := fold_size[best] + s.n;
        UPDATE ml.county_feature SET fold = best WHERE statecode = s.statecode;
    END LOOP;
END $$;

-- -----------------------------------------------------------------------------
-- Step 3  training on all counties except one fold (p_test_fold NULL = all counties)
--   med, mu, sd : median for imputation, mean and population standard deviation
--   w           : loadings, p x k matrix stored row by row (w[(j-1)*k + c])
--   ev          : explained variance ratio of each component (eigenvalue / p)
--   b0, b       : regression intercept and coefficients on the k components
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION ml.fit_pca_regression(
    p_test_fold int, p_k int,
    OUT med float8[], OUT mu float8[], OUT sd float8[],
    OUT w float8[], OUT ev float8[], OUT b0 float8, OUT b float8[])
LANGUAGE plpgsql AS $$
DECLARE
    p int := (SELECT count(*) FROM ml.feature_def);
    c float8[];                 -- correlation matrix p x p, row by row
    v float8[];  v2 float8[];
    lam float8;  delta float8;  big int;
BEGIN
    -- median of each indicator (missing values ignored)
    SELECT array_agg(m ORDER BY j) INTO med FROM (
        SELECT j, percentile_cont(0.5) WITHIN GROUP (ORDER BY x[j]) AS m
        FROM ml.county_feature, generate_series(1, p) AS j
        WHERE fold IS DISTINCT FROM p_test_fold GROUP BY j) s;

    -- mean and standard deviation after imputation
    SELECT array_agg(a ORDER BY j), array_agg(s ORDER BY j) INTO mu, sd FROM (
        SELECT j, avg(coalesce(x[j], med[j])) AS a, stddev_pop(coalesce(x[j], med[j])) AS s
        FROM ml.county_feature, generate_series(1, p) AS j
        WHERE fold IS DISTINCT FROM p_test_fold GROUP BY j) s;

    -- correlation matrix of the standardized indicators: c(j,l) = average of z_j * z_l
    SELECT array_agg(r ORDER BY j, l) INTO c FROM (
        SELECT j, l, avg(((coalesce(x[j], med[j]) - mu[j]) / sd[j]) *
                         ((coalesce(x[l], med[l]) - mu[l]) / sd[l])) AS r
        FROM ml.county_feature, generate_series(1, p) AS j, generate_series(1, p) AS l
        WHERE fold IS DISTINCT FROM p_test_fold GROUP BY j, l) s;

    -- PCA: the first k eigenvectors by power iteration; after each component its
    -- part is removed from the matrix (deflation) so the next one can be found
    w := array_fill(0::float8, ARRAY[p * p_k]);
    ev := '{}';
    FOR comp IN 1..p_k LOOP
        v := ARRAY(SELECT 1.0 + j::float8 / p FROM generate_series(1, p) AS j);
        FOR it IN 1..5000 LOOP
            v2 := array_fill(0::float8, ARRAY[p]);
            FOR j IN 1..p LOOP
                FOR l IN 1..p LOOP
                    v2[j] := v2[j] + c[(j - 1) * p + l] * v[l];
                END LOOP;
            END LOOP;
            lam := sqrt((SELECT sum(e * e) FROM unnest(v2) AS e));
            delta := 0;
            FOR j IN 1..p LOOP
                v2[j] := v2[j] / lam;
                delta := greatest(delta, abs(v2[j] - v[j]));
            END LOOP;
            v := v2;
            EXIT WHEN delta < 1e-12;
        END LOOP;
        big := 1;                                  -- sign: largest loading positive
        FOR j IN 2..p LOOP
            IF abs(v[j]) > abs(v[big]) THEN big := j; END IF;
        END LOOP;
        IF v[big] < 0 THEN
            FOR j IN 1..p LOOP v[j] := -v[j]; END LOOP;
        END IF;
        FOR j IN 1..p LOOP
            w[(j - 1) * p_k + comp] := v[j];
        END LOOP;
        ev := ev || (lam / p);                    -- the trace of a correlation matrix is p
        FOR j IN 1..p LOOP
            FOR l IN 1..p LOOP
                c[(j - 1) * p + l] := c[(j - 1) * p + l] - lam * v[j] * v[l];
            END LOOP;
        END LOOP;
    END LOOP;

    -- regression on the component scores.  The scores are uncorrelated, so each
    -- least-squares coefficient equals the simple slope regr_slope(y, score);
    -- the scores have mean 0, so the intercept is the mean of y.
    SELECT avg(y) INTO b0 FROM ml.county_feature WHERE fold IS DISTINCT FROM p_test_fold;
    SELECT array_agg(slope ORDER BY comp) INTO b FROM (
        SELECT comp, regr_slope(y, t) AS slope FROM (
            SELECT f.countyfips, f.y, comp,
                   sum((coalesce(f.x[j], med[j]) - mu[j]) / sd[j] * w[(j - 1) * p_k + comp]) AS t
            FROM ml.county_feature f, generate_series(1, p) AS j, generate_series(1, p_k) AS comp
            WHERE f.fold IS DISTINCT FROM p_test_fold
            GROUP BY f.countyfips, f.y, comp) s
        GROUP BY comp) s2;
END $$;

-- prediction for one county with the parameters of a fitted model
CREATE OR REPLACE FUNCTION ml.predict_pca_regression(
    x float8[], med float8[], mu float8[], sd float8[], w float8[], b0 float8, b float8[])
RETURNS float8 LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE
    p int := array_length(x, 1);
    k int := array_length(b, 1);
    yhat float8 := b0;
    t float8;
BEGIN
    FOR comp IN 1..k LOOP
        t := 0;
        FOR j IN 1..p LOOP
            t := t + (coalesce(x[j], med[j]) - mu[j]) / sd[j] * w[(j - 1) * k + comp];
        END LOOP;
        yhat := yhat + b[comp] * t;
    END LOOP;
    RETURN yhat;
END $$;

-- -----------------------------------------------------------------------------
-- Steps 4 and 5  validate, train the final model, score, tier and register
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION ml.run_county_analytics(
    p_version varchar, p_k int DEFAULT 5, p_folds int DEFAULT 5)
RETURNS void LANGUAGE plpgsql AS $$
DECLARE
    m record;
    r2 float8;
    q1 float8;
    q2 float8;
BEGIN
    PERFORM ml.assign_folds(p_folds);
    CREATE TEMP TABLE oof (countyfips char(5) PRIMARY KEY, predicted float8) ON COMMIT DROP;

    -- out-of-fold predictions: fold f is predicted by a model trained on the other folds
    FOR f IN 1..p_folds LOOP
        SELECT * INTO m FROM ml.fit_pca_regression(f, p_k);
        INSERT INTO oof
        SELECT countyfips, ml.predict_pca_regression(x, m.med, m.mu, m.sd, m.w, m.b0, m.b)
        FROM ml.county_feature WHERE fold = f;
    END LOOP;
    SELECT 1 - sum((f.y - o.predicted) ^ 2) / sum((f.y - a.ybar) ^ 2) INTO r2
    FROM oof o JOIN ml.county_feature f USING (countyfips)
    CROSS JOIN (SELECT avg(y) AS ybar FROM ml.county_feature) a;

    -- final model on all counties: kept for scoring new data
    SELECT * INTO m FROM ml.fit_pca_regression(NULL, p_k);

    INSERT INTO ml.model_registry
        (modelversion, modelname, algorithm, datasource, trainedon, trainrows,
         metricname, metricvalue, datasetid, artefacturi, approvedby)
    SELECT p_version, 'County diabetes prevalence (in-database)',
           'PCA (' || p_k || ' components) + linear regression, PL/pgSQL', 'lake', current_date,
           (SELECT count(*) FROM ml.county_feature), 'R2 (held-out states)', round(r2::numeric, 4),
           (SELECT max(datasetid) FROM dataset
            WHERE storageuri LIKE '%curated/indicator_observation.parquet'),
           'ml.model_parameter', 'Underwriting lead';

    INSERT INTO ml.model_parameter (modelversion, paramname, position, value)
    SELECT p_version, 'median', j, m.med[j] FROM generate_series(1, array_length(m.med, 1)) AS j
    UNION ALL SELECT p_version, 'mean', j, m.mu[j] FROM generate_series(1, array_length(m.mu, 1)) AS j
    UNION ALL SELECT p_version, 'sd',   j, m.sd[j] FROM generate_series(1, array_length(m.sd, 1)) AS j
    UNION ALL SELECT p_version, 'coefficient', 0, m.b0
    UNION ALL SELECT p_version, 'coefficient', c, m.b[c] FROM generate_series(1, p_k) AS c;

    INSERT INTO ml.pca_loading (modelversion, component, indicatorid, loading, explained_variance)
    SELECT p_version, c, f.indicatorid, round(m.w[(f.position - 1) * p_k + c]::numeric, 4),
           round(m.ev[c]::numeric, 4)
    FROM ml.feature_def f, generate_series(1, p_k) AS c;

    -- risk tier = tercile of the out-of-fold prediction (as in the local script);
    -- the county segments come from the K-means analysis of the local script
    SELECT percentile_cont(1.0 / 3) WITHIN GROUP (ORDER BY predicted),
           percentile_cont(2.0 / 3) WITHIN GROUP (ORDER BY predicted) INTO q1, q2 FROM oof;
    INSERT INTO ml.county_risk_score
        (countyfips, modelversion, observed_diabetes, predicted_diabetes, segment, segment_label, risk_tier)
    SELECT o.countyfips, p_version, round(f.y::numeric, 2), round(o.predicted::numeric, 2),
           s.segment, s.segment_label,
           CASE WHEN o.predicted >= q2 THEN 'High' WHEN o.predicted >= q1 THEN 'Medium' ELSE 'Low' END
    FROM oof o
    JOIN ml.county_feature f USING (countyfips)
    LEFT JOIN ml.county_risk_score s
           ON s.countyfips = o.countyfips AND s.modelversion = 'county-diab-v1.0';
END $$;

-- run the analytics; the scores of this version are the newest, so the
-- materialized view mv_county_risk_profile shows them after REFRESH (06)
SELECT ml.run_county_analytics('county-diab-cloud-v1.0');
