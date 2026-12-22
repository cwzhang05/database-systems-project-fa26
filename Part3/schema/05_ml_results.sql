-- =============================================================================
--  CSCI-GA.2433-001  Database Systems - Project Part III
--  05_ml_results.sql : registers the models and loads the county model output
--                      into the ml schema (report Section 5.5)
--
--  Run by cloud/deploy_part3.py in ONE transaction after 04.  The \copy lines are
--  read from the local ml/ folder and streamed to the server (COPY FROM STDIN).
--  The file can be run again: it clears the ml tables first.
--  Only results computed from the REAL lake data are stored in the database.
--  The underwriting model (synthetic training data) is registered for lineage,
--  but its scores stay in the submission files (ml/results/contract_scores.csv).
-- =============================================================================
DELETE FROM ml.pca_loading;
DELETE FROM ml.county_risk_score;
DELETE FROM ml.model_registry;

-- training data set of the county models = the curated indicator file of the lake
INSERT INTO ml.model_registry
    (modelversion, modelname, algorithm, datasource, trainedon, trainrows,
     metricname, metricvalue, datasetid, artefacturi, approvedby)
SELECT v.modelversion, v.modelname, v.algorithm, v.datasource, current_date, v.trainrows,
       v.metricname, v.metricvalue,
       CASE WHEN v.datasource = 'lake' THEN
            (SELECT max(datasetid) FROM dataset
             WHERE storageuri LIKE '%curated/indicator_observation.parquet') END,
       v.artefacturi, v.approvedby
FROM (VALUES
    ('county-diab-v1.0', 'County diabetes prevalence', 'PCA (5 components) + linear regression',
     'lake', 2956, 'R2 (held-out states)', 0.8650, 'ml/models/county_model.pkl', 'Underwriting lead'),
    ('county-segment-v1.0', 'County segmentation', 'K-means (k = 4) on 5 principal components',
     'lake', 2956, 'silhouette', 0.2338, 'ml/models/county_model.pkl', 'Underwriting lead'),
    ('uw-risk-v1.0', 'Underwriting claim risk (demonstration)', 'Logistic regression, structured + OCR text (TF-IDF)',
     'synthetic', 8400, 'ROC-AUC (test)', 0.7686, 'ml/models/underwriting_model.pkl', NULL)
) AS v(modelversion, modelname, algorithm, datasource, trainrows, metricname, metricvalue,
       artefacturi, approvedby);

-- county risk scores (2,956 counties with a diabetes value in the lake)
\copy ml.county_risk_score (countyfips, modelversion, observed_diabetes, predicted_diabetes, segment, segment_label, risk_tier) FROM 'ml/lake_results/county_risk_score.csv' WITH (FORMAT csv, HEADER true)

-- PCA loadings (5 components x 13 indicators)
CREATE TEMP TABLE stage_loading (component smallint, indicatorid varchar(30),
                                 loading numeric(6,4), explained_variance numeric(6,4)) ON COMMIT DROP;
\copy stage_loading FROM 'ml/lake_results/pca_loadings.csv' WITH (FORMAT csv, HEADER true)
INSERT INTO ml.pca_loading (modelversion, component, indicatorid, loading, explained_variance)
SELECT 'county-diab-v1.0', component, indicatorid, loading, explained_variance FROM stage_loading;
