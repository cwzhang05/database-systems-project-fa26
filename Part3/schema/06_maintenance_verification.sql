-- =============================================================================
--  CSCI-GA.2433-001  Database Systems - Project Part III
--  06_maintenance_verification.sql : maintenance job + evidence queries
--
--  Run by cloud/deploy_part3.py statement by statement in autocommit mode
--  (CLUSTER and VACUUM cannot run inside a transaction block).  The output of
--  every statement is written to cloud/part3_verification.txt; the labels E1-E15
--  are the evidence items of report Section 3.10.
--  Part A is also the periodic maintenance job: run it after every lake reload.
-- =============================================================================

-- ---------------------------------------------------------------- A. maintenance
-- A1 statistics for the optimizer (row counts, distinct values, value distributions)
ANALYZE indicatorobservation;
ANALYZE claim;

-- E1 physical order BEFORE clustering: correlation between the physical row order
--    and the order of IndicatorID (1 = perfectly ordered, 0 = random)
SELECT tablename AS partition, attname, round(correlation::numeric, 3) AS correlation
FROM pg_stats
WHERE schemaname = 'public' AND tablename LIKE 'observation_y%' AND attname = 'indicatorid'
ORDER BY tablename;

-- A2 clustering: rewrite every observation partition in the order of the covering index
CLUSTER indicatorobservation USING ix_obs_indicator_year_county;

-- A3 visibility map + fresh statistics after the rewrite (needed for index-only scans)
VACUUM (ANALYZE) indicatorobservation;

-- A4 selective materialization: recompute the stored result
REFRESH MATERIALIZED VIEW mv_county_risk_profile;
ANALYZE mv_county_risk_profile;

-- ---------------------------------------------------------------- B. evidence
-- E2 physical order AFTER clustering, and the clustered flag of each partition index
SELECT s.tablename AS partition, round(s.correlation::numeric, 3) AS correlation_indicatorid,
       i.indisclustered AS clustered
FROM pg_stats s
JOIN pg_class t ON t.relname = s.tablename
JOIN pg_index i ON i.indrelid = t.oid
JOIN pg_class ix ON ix.oid = i.indexrelid AND ix.relname LIKE '%indicatorid_datayear_countyfips%'
WHERE s.schemaname = 'public' AND s.tablename LIKE 'observation_y%' AND s.attname = 'indicatorid'
ORDER BY s.tablename;

-- E3 partitions: rows, 8 KB blocks, rows per block (= measured blocking factor), fill factor
SELECT p.relname AS parent, c.relname AS partition,
       pg_get_expr(c.relpartbound, c.oid) AS bound,
       c.reltuples::bigint AS rows, c.relpages AS blocks,
       CASE WHEN c.relpages > 0 THEN round((c.reltuples / c.relpages)::numeric, 1) END AS rows_per_block,
       coalesce(array_to_string(c.reloptions, ','), '') AS options
FROM pg_inherits h
JOIN pg_class c ON c.oid = h.inhrelid
JOIN pg_class p ON p.oid = h.inhparent
WHERE p.relname IN ('claim', 'indicatorobservation')
ORDER BY p.relname, c.relname;

-- E4 average stored row width of an observation (sum of the average column widths, bytes)
SELECT tablename, sum(avg_width) AS avg_data_bytes
FROM pg_stats
WHERE schemaname = 'public' AND tablename = 'observation_y2023'
GROUP BY tablename;

-- E5 dashboard / model-feature query: partition pruning + index-only access
EXPLAIN (ANALYZE, BUFFERS, COSTS ON, TIMING OFF, SUMMARY ON)
SELECT countyfips, value FROM indicatorobservation
WHERE indicatorid = 'PLACES_DIABETES' AND datayear = 2023;

-- E6 single-county lookup (secondary multicolumn index, leftmost prefix CountyFIPS)
EXPLAIN (ANALYZE, COSTS ON, TIMING OFF, SUMMARY ON)
SELECT indicatorid, datayear, value FROM indicatorobservation WHERE countyfips = '36061';

-- E7 join of County and IndicatorObservation for one state (join algorithm chosen by the optimizer)
EXPLAIN (ANALYZE, COSTS ON, TIMING OFF, SUMMARY ON)
SELECT c.countyname, o.indicatorid, o.value
FROM county c JOIN indicatorobservation o ON o.countyfips = c.countyfips
WHERE c.statecode = 'NY' AND o.datayear = 2023;

-- E8-E10: the business tables hold no rows in the course deployment, so the optimizer
-- correctly prefers a full scan.  Sequential scans are disabled for these three plans
-- only, to show that the designed access paths exist and are usable.
SET enable_seqscan = off;

-- E8 claims of one benefit in one quarter: only the 2026 partition is scanned
EXPLAIN
SELECT claimnumber, claimdate, claimedamount, status FROM claim
WHERE benefitid = 1001 AND claimdate BETWEEN DATE '2026-01-01' AND DATE '2026-03-31';

-- E9 underwriting work list: quotes waiting for a decision, oldest first
EXPLAIN
SELECT contractid, quotedate, productid FROM contract
WHERE status = 'Quoted' ORDER BY quotedate LIMIT 50;

-- E10 duplicate-upload check on the content hash (hash index)
EXPLAIN
SELECT documentid FROM document
WHERE sha256 = '9f2c4e3a1b7d8c6e5f4a3b2c1d0e9f8a7b6c5d4e3f2a1b0c9d8e7f6a5b4c3d2e';

RESET enable_seqscan;

-- E11 indexes of the tables in the physical design: access method and size
--     (for a partitioned table: the sum over its partitions)
SELECT t.relname AS table_name, i.relname AS index_name, am.amname AS method,
       pg_size_pretty(CASE WHEN i.relkind = 'I'
                           THEN (SELECT sum(pg_relation_size(relid)) FROM pg_partition_tree(i.oid))
                           ELSE pg_relation_size(i.oid) END) AS size
FROM pg_index x
JOIN pg_class i ON i.oid = x.indexrelid
JOIN pg_class t ON t.oid = x.indrelid
JOIN pg_am am ON am.oid = i.relam
JOIN pg_namespace n ON n.oid = t.relnamespace
WHERE n.nspname IN ('public', 'ml')
  AND t.relname IN ('claim', 'indicatorobservation', 'contract', 'document',
                    'mv_county_risk_profile', 'county_risk_score', 'pca_loading', 'model_registry')
ORDER BY t.relname, i.relname;

-- E12 foreign keys without an index whose leading column is the FK column (expected: 0 rows)
SELECT c.conrelid::regclass AS table_name, c.conname
FROM pg_constraint c
WHERE c.contype = 'f'
  AND c.connamespace IN ('public'::regnamespace, 'ml'::regnamespace)
  AND NOT EXISTS (SELECT 1 FROM pg_index i
                  WHERE i.indrelid = c.conrelid AND i.indkey[0] = c.conkey[1])
  AND NOT EXISTS (SELECT 1 FROM pg_inherits h WHERE h.inhrelid = c.conrelid)
ORDER BY 1, 2;

-- E13 model results in the database
SELECT modelversion, datasource, metricname, metricvalue, datasetid FROM ml.model_registry ORDER BY 1;

SELECT risk_tier, count(*) AS counties, round(avg(observed_diabetes), 2) AS avg_observed,
       round(avg(predicted_diabetes), 2) AS avg_predicted
FROM ml.county_risk_score WHERE modelversion = 'county-diab-cloud-v1.0'
GROUP BY risk_tier ORDER BY avg_predicted;

SELECT statecode, count(*) AS counties,
       round(100.0 * count(*) FILTER (WHERE risk_tier = 'High') / count(*), 0) AS high_tier_pct
FROM mv_county_risk_profile WHERE risk_tier IS NOT NULL
GROUP BY statecode HAVING count(*) >= 20
ORDER BY high_tier_pct DESC, statecode LIMIT 6;

SELECT (SELECT count(*) FROM mv_county_risk_profile) AS mv_rows,
       (SELECT count(*) FROM ml.county_risk_score WHERE modelversion = 'county-diab-cloud-v1.0') AS county_scores,
       (SELECT count(*) FROM ml.pca_loading WHERE modelversion = 'county-diab-cloud-v1.0') AS pca_loadings;

-- E14 cloud analytics (07): the model trained in the database compared with the
--     same model trained locally with scikit-learn (ml/train_county_model.py)
SELECT f.fold, count(*) AS counties, count(DISTINCT f.statecode) AS states
FROM ml.county_feature f GROUP BY f.fold ORDER BY f.fold;

SELECT round(corr(l.predicted_diabetes, c.predicted_diabetes)::numeric, 4) AS corr_predictions,
       round(avg(abs(l.predicted_diabetes - c.predicted_diabetes)), 3) AS mean_abs_difference,
       round(100.0 * avg((l.risk_tier = c.risk_tier)::int), 1) AS same_tier_pct
FROM ml.county_risk_score l
JOIN ml.county_risk_score c ON c.countyfips = l.countyfips
WHERE l.modelversion = 'county-diab-v1.0' AND c.modelversion = 'county-diab-cloud-v1.0';

SELECT l.component, l.explained_variance AS local_variance, c.explained_variance AS cloud_variance,
       max(abs(l.loading - c.loading)) AS max_loading_difference
FROM ml.pca_loading l
JOIN ml.pca_loading c ON c.component = l.component AND c.indicatorid = l.indicatorid
WHERE l.modelversion = 'county-diab-v1.0' AND c.modelversion = 'county-diab-cloud-v1.0'
GROUP BY l.component, l.explained_variance, c.explained_variance ORDER BY l.component;

-- E15 in-database statistics: correlation of each model input with diabetes prevalence
SELECT d.indicatorid, round(corr(f.x[d.position], f.y)::numeric, 3) AS corr_with_diabetes,
       count(f.x[d.position]) AS counties
FROM ml.county_feature f CROSS JOIN ml.feature_def d
GROUP BY d.position, d.indicatorid ORDER BY abs(corr(f.x[d.position], f.y)) DESC;
