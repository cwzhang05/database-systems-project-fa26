-- =============================================================================
--  CSCI-GA.2433-001  Database Systems - Project Part III
--  04_physical_design.sql : physical database design (PostgreSQL 15+, deployed
--                           on Supabase PostgreSQL 17)
--  Team: Chuwen Zhang (cz3781), Huiying Li (hl7001)
--
--  Runs after the Part II scripts (part2_schema/01-03) and in ONE transaction
--  (cloud/deploy_part3.py), so it is applied completely or not at all.
--  It can be run again: every step checks whether it has already been done.
--  Section numbers in the comments refer to Chapter 3 of the report.
--
--   1. horizontal partitioning     Claim (RANGE by year), IndicatorObservation (LIST by year)
--   2. storage parameters          fill factor per partition
--   3. index design                secondary, multicolumn, covering, partial, hash
--   4. ML result tables            model registry, county risk scores, PCA loadings
--   5. selective materialization   mv_county_risk_profile
--   6. access privileges
--  Clustering (CLUSTER) and statistics (ANALYZE) need their own transactions and
--  are in 06_maintenance_verification.sql.
-- =============================================================================
SET client_min_messages = warning;

CREATE SCHEMA IF NOT EXISTS ml;     -- analytical results are kept apart from the business tables

-- -----------------------------------------------------------------------------
-- 1. Horizontal partitioning (Section 3.5)
-- -----------------------------------------------------------------------------
-- 1.1 Claim: RANGE on ClaimDate, one partition per calendar year + DEFAULT.
--     Claims are the fastest-growing business table, every adjudication and
--     reporting query restricts a period, and retention is defined in years.
--     PostgreSQL requires the partition key in every unique constraint, so the
--     primary key becomes (ClaimID, ClaimDate) and the declarative foreign key
--     Document.ClaimID -> Claim is replaced by a trigger (1.2).
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_partitioned_table WHERE partrelid = 'public.claim'::regclass) THEN
        DROP VIEW IF EXISTS v_claim_document;                    -- Part II view, recreated below
        ALTER TABLE document DROP CONSTRAINT IF EXISTS document_claimid_fkey;
        ALTER TABLE claim RENAME TO claim_old;
        ALTER INDEX IF EXISTS claim_pkey RENAME TO claim_old_pkey;
        ALTER INDEX IF EXISTS claim_claimnumber_key RENAME TO claim_old_claimnumber_key;

        CREATE TABLE claim (
            claimid          bigint        NOT NULL,
            claimnumber      varchar(30)   NOT NULL,
            benefitid        bigint        NOT NULL REFERENCES contractbenefit (benefitid),
            claimantpartyid  bigint        NOT NULL REFERENCES party (partyid),
            insuredpartyid   bigint        NOT NULL REFERENCES party (partyid),
            diseasecode      varchar(10)   REFERENCES chronicdisease (diseasecode),
            claimdate        date          NOT NULL,
            claimedamount    numeric(14,2),
            status           varchar(20),
            settlementdate   date,
            settledamount    numeric(14,2),
            CONSTRAINT claim_pkey PRIMARY KEY (claimid, claimdate),
            CONSTRAINT claim_claimnumber_key UNIQUE (claimnumber, claimdate)
        ) PARTITION BY RANGE (claimdate);

        CREATE TABLE claim_y2024 PARTITION OF claim FOR VALUES FROM ('2024-01-01') TO ('2025-01-01');
        CREATE TABLE claim_y2025 PARTITION OF claim FOR VALUES FROM ('2025-01-01') TO ('2026-01-01');
        CREATE TABLE claim_y2026 PARTITION OF claim FOR VALUES FROM ('2026-01-01') TO ('2027-01-01');
        CREATE TABLE claim_y2027 PARTITION OF claim FOR VALUES FROM ('2027-01-01') TO ('2028-01-01');
        CREATE TABLE claim_default PARTITION OF claim DEFAULT;   -- dates outside the defined years

        INSERT INTO claim SELECT claimid, claimnumber, benefitid, claimantpartyid, insuredpartyid,
                                 diseasecode, claimdate, claimedamount, status, settlementdate,
                                 settledamount
                          FROM claim_old;
        DROP TABLE claim_old;
    END IF;
END $$;

-- 1.2 Referential integrity Document -> Claim, now checked by triggers.
CREATE OR REPLACE FUNCTION trg_document_claim_exists() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.claimid IS NOT NULL AND NOT EXISTS (SELECT 1 FROM claim WHERE claimid = NEW.claimid) THEN
        RAISE EXCEPTION 'Document % refers to unknown claim %', NEW.documentid, NEW.claimid
              USING ERRCODE = 'foreign_key_violation';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS document_claim_ref ON document;
CREATE TRIGGER document_claim_ref BEFORE INSERT OR UPDATE OF claimid ON document
    FOR EACH ROW EXECUTE FUNCTION trg_document_claim_exists();

CREATE OR REPLACE FUNCTION trg_claim_keep_documents() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM document WHERE claimid = OLD.claimid) THEN
        RAISE EXCEPTION 'Claim % still has documents', OLD.claimid
              USING ERRCODE = 'foreign_key_violation';
    END IF;
    RETURN OLD;
END $$;
DROP TRIGGER IF EXISTS claim_keep_documents ON claim;
CREATE TRIGGER claim_keep_documents BEFORE DELETE ON claim
    FOR EACH ROW EXECUTE FUNCTION trg_claim_keep_documents();

CREATE OR REPLACE VIEW v_claim_document AS          -- Part II hybrid view on the new table
SELECT c.claimid, c.claimnumber, c.claimdate, d.documentid, d.documenttype,
       d.storageuri, d.mimetype, d.sha256, d.sensitivity, d.retentionuntil
FROM claim c JOIN document d ON d.claimid = c.claimid;

-- 1.3 IndicatorObservation: LIST on DataYear.
--     The lake publishes one release per data year and the analyses read one
--     year at a time; a release is reloaded with TRUNCATE + COPY of one partition.
--     The partitions are the years present in the curated zone.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_partitioned_table
                   WHERE partrelid = 'public.indicatorobservation'::regclass) THEN
        ALTER TABLE indicatorobservation RENAME TO indicatorobservation_old;
        ALTER INDEX IF EXISTS indicatorobservation_pkey RENAME TO indicatorobservation_old_pkey;
        DROP INDEX IF EXISTS ix_obs_county_year;
        DROP INDEX IF EXISTS ix_indicatorobservation_datasetid;

        CREATE TABLE indicatorobservation (
            indicatorid  varchar(30)   NOT NULL REFERENCES healthindicator (indicatorid),
            countyfips   char(5)       NOT NULL REFERENCES county (countyfips),
            datayear     smallint      NOT NULL,
            value        numeric(12,4) NOT NULL,
            lowci        numeric(12,4),
            highci       numeric(12,4),
            datasetid    bigint        NOT NULL REFERENCES dataset (datasetid),
            CONSTRAINT indicatorobservation_pkey PRIMARY KEY (indicatorid, countyfips, datayear)
        ) PARTITION BY LIST (datayear);

        CREATE TABLE observation_y2022 PARTITION OF indicatorobservation FOR VALUES IN (2022);
        CREATE TABLE observation_y2023 PARTITION OF indicatorobservation FOR VALUES IN (2023);
        CREATE TABLE observation_y2024 PARTITION OF indicatorobservation FOR VALUES IN (2024);
        CREATE TABLE observation_other PARTITION OF indicatorobservation DEFAULT;

        INSERT INTO indicatorobservation
        SELECT indicatorid, countyfips, datayear, value, lowci, highci, datasetid
        FROM indicatorobservation_old;
        DROP TABLE indicatorobservation_old;
    END IF;
END $$;

-- -----------------------------------------------------------------------------
-- 2. Storage parameters (Section 3.3).  PostgreSQL keeps them per partition.
--    Claim: open claims are updated (status, settlement) -> fill factor 90 keeps
--    10 % of each page free so that an updated row stays on its page.
--    IndicatorObservation: loaded once per release, then read only -> 100.
-- -----------------------------------------------------------------------------
DO $$
DECLARE r record;
BEGIN
    FOR r IN SELECT inhrelid::regclass AS part FROM pg_inherits
             WHERE inhparent = 'public.claim'::regclass LOOP
        EXECUTE format('ALTER TABLE %s SET (fillfactor = 90)', r.part);
    END LOOP;
    FOR r IN SELECT inhrelid::regclass AS part FROM pg_inherits
             WHERE inhparent = 'public.indicatorobservation'::regclass LOOP
        EXECUTE format('ALTER TABLE %s SET (fillfactor = 100)', r.part);
    END LOOP;
END $$;

-- -----------------------------------------------------------------------------
-- 3. Index design (Section 3.4).  An index on a partitioned table is created on
--    every partition, including partitions attached later.
-- -----------------------------------------------------------------------------
-- 3.1 Claim: secondary indexes on the foreign keys (as in Part II) ...
CREATE INDEX IF NOT EXISTS ix_claim_claimantpartyid ON claim (claimantpartyid);
CREATE INDEX IF NOT EXISTS ix_claim_insuredpartyid  ON claim (insuredpartyid);
CREATE INDEX IF NOT EXISTS ix_claim_diseasecode     ON claim (diseasecode);
CREATE INDEX IF NOT EXISTS ix_claim_claimid         ON claim (claimid);      -- used by trigger 1.2
--     ... and one multicolumn index for adjudication: the claims of one benefit
--     in a period.  BenefitID is the leftmost column, so the index also serves
--     the BenefitID foreign key (leftmost-prefix rule).
CREATE INDEX IF NOT EXISTS ix_claim_benefit_date    ON claim (benefitid, claimdate);

-- 3.2 IndicatorObservation: Part II indexes recreated on the partitioned table ...
CREATE INDEX IF NOT EXISTS ix_obs_county_year ON indicatorobservation (countyfips, datayear);
CREATE INDEX IF NOT EXISTS ix_indicatorobservation_datasetid ON indicatorobservation (datasetid);
--     ... and the covering index of the dashboard and model-feature query (one
--     indicator, one year, all counties).  INCLUDE (value) makes it an
--     index-only access path; it is also the CLUSTER order (06).
CREATE INDEX IF NOT EXISTS ix_obs_indicator_year_county
    ON indicatorobservation (indicatorid, datayear, countyfips) INCLUDE (value);

-- 3.3 Contract: the underwriting work list (quotes waiting for a decision,
--     oldest first).  Partial index: only rows with status 'Quoted' are indexed.
--     Replaces the Part II index ix_contract_open_quotes with a covering version.
DROP INDEX IF EXISTS ix_contract_open_quotes;
CREATE INDEX IF NOT EXISTS ix_contract_quoted
    ON contract (quotedate, contractid) INCLUDE (productid, accountid)
    WHERE status = 'Quoted';

-- 3.4 Document: duplicate-upload check by content hash.  The lookup is always an
--     equality on a 64-character key, so a hash index is used instead of a
--     B+-tree; fill factor 80 = loading factor of the hash buckets.
CREATE INDEX IF NOT EXISTS ix_document_sha256_hash ON document USING hash (sha256)
    WITH (fillfactor = 80);

-- -----------------------------------------------------------------------------
-- 4. ML result tables (Sections 5.5 and 6.2).  Models never write into the
--    business tables: results are stored with the model version that produced them.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ml.model_registry (
    modelversion  varchar(40)  PRIMARY KEY,
    modelname     varchar(100) NOT NULL,
    algorithm     varchar(100) NOT NULL,
    datasource    varchar(10)  NOT NULL CHECK (datasource IN ('lake', 'synthetic')),
    trainedon     date         NOT NULL,
    trainrows     integer      NOT NULL,
    metricname    varchar(30),
    metricvalue   numeric(8,4),
    datasetid     bigint       REFERENCES dataset (datasetid),   -- lineage: training data set
    artefacturi   varchar(300),                                 -- model file, or ml.model_parameter for the in-database model
    approvedby    varchar(60)                                   -- named person accountable for use
);
CREATE INDEX IF NOT EXISTS ix_model_registry_datasetid ON ml.model_registry (datasetid);

CREATE TABLE IF NOT EXISTS ml.county_risk_score (
    countyfips          char(5)      NOT NULL REFERENCES county (countyfips),
    modelversion        varchar(40)  NOT NULL REFERENCES ml.model_registry (modelversion),
    observed_diabetes   numeric(6,2),
    predicted_diabetes  numeric(6,2),
    segment             smallint,
    segment_label       varchar(40),
    risk_tier           varchar(6)   NOT NULL CHECK (risk_tier IN ('Low', 'Medium', 'High')),
    scoredat            timestamp    NOT NULL DEFAULT now(),
    PRIMARY KEY (countyfips, modelversion)
);
CREATE INDEX IF NOT EXISTS ix_county_risk_score_model ON ml.county_risk_score (modelversion);

CREATE TABLE IF NOT EXISTS ml.pca_loading (
    modelversion        varchar(40)  NOT NULL REFERENCES ml.model_registry (modelversion),
    component           smallint     NOT NULL,
    indicatorid         varchar(30)  NOT NULL REFERENCES healthindicator (indicatorid),
    loading             numeric(6,4) NOT NULL,
    explained_variance  numeric(6,4) NOT NULL,
    PRIMARY KEY (modelversion, component, indicatorid)
);
CREATE INDEX IF NOT EXISTS ix_pca_loading_indicatorid ON ml.pca_loading (indicatorid);

-- -----------------------------------------------------------------------------
-- 5. Selective materialization (Section 3.7)
--    mv_county_risk_profile stores the result of a pivot over the indicator
--    observations joined with County, the county model output and the in-force
--    contracts of each county.  The underwriting screen reads one row of it per
--    quote; the dashboard reads one state.  Filled by REFRESH in 06.
-- -----------------------------------------------------------------------------
DROP MATERIALIZED VIEW IF EXISTS mv_county_risk_profile;
CREATE MATERIALIZED VIEW mv_county_risk_profile AS
WITH ind AS (
    SELECT countyfips,
           max(value) FILTER (WHERE indicatorid = 'PLACES_DIABETES')   AS diabetes_pct,
           max(value) FILTER (WHERE indicatorid = 'PLACES_OBESITY')    AS obesity_pct,
           max(value) FILTER (WHERE indicatorid = 'PLACES_CSMOKING')   AS smoking_pct,
           max(value) FILTER (WHERE indicatorid = 'PLACES_BPHIGH')     AS high_bp_pct,
           max(value) FILTER (WHERE indicatorid = 'CHR_PCT_65PLUS')    AS age65_pct,
           max(value) FILTER (WHERE indicatorid = 'CHR_MEDIAN_INCOME') AS median_income
    FROM indicatorobservation
    GROUP BY countyfips
), model AS (                                -- latest county model output
    SELECT DISTINCT ON (countyfips) countyfips, predicted_diabetes, segment_label, risk_tier
    FROM ml.county_risk_score
    ORDER BY countyfips, scoredat DESC
), book AS (                                 -- in-force contracts by the owner's county
    SELECT z.primarycountyfips AS countyfips, count(DISTINCT c.contractid) AS inforce_contracts
    FROM contract c
    JOIN contractparty cp ON cp.contractid = c.contractid AND cp.role = 'Owner'
    JOIN party p          ON p.partyid = cp.partyid
    JOIN zipcode z        ON z.zip = p.zip
    WHERE c.status = 'InForce'
    GROUP BY z.primarycountyfips
)
SELECT co.countyfips, co.countyname, co.statecode,
       ind.diabetes_pct, ind.obesity_pct, ind.smoking_pct, ind.high_bp_pct,
       ind.age65_pct, ind.median_income,
       model.predicted_diabetes, model.segment_label, model.risk_tier,
       coalesce(book.inforce_contracts, 0) AS inforce_contracts
FROM county co
LEFT JOIN ind   ON ind.countyfips   = co.countyfips
LEFT JOIN model ON model.countyfips = co.countyfips
LEFT JOIN book  ON book.countyfips  = co.countyfips
WITH NO DATA;

-- unique index: lookup by county and REFRESH ... CONCURRENTLY; second index: one state
CREATE UNIQUE INDEX ux_mv_county_risk_profile ON mv_county_risk_profile (countyfips);
CREATE INDEX ix_mv_county_risk_profile_state ON mv_county_risk_profile (statecode, risk_tier);

-- -----------------------------------------------------------------------------
-- 6. Access privileges (Section 3.9): Part II roles, least privilege.
--    The partition migration created new tables, so their grants are re-applied.
-- -----------------------------------------------------------------------------
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_claims') THEN
        GRANT SELECT, INSERT, UPDATE ON claim TO app_claims;
        GRANT SELECT ON v_claim_document TO app_claims;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_policy') THEN
        GRANT SELECT ON mv_county_risk_profile TO app_policy;
        GRANT USAGE ON SCHEMA ml TO app_policy;
        GRANT SELECT ON ml.county_risk_score TO app_policy;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'analyst_ro') THEN
        GRANT SELECT ON claim, indicatorobservation, mv_county_risk_profile TO analyst_ro;
        GRANT USAGE ON SCHEMA ml TO analyst_ro;
        GRANT SELECT ON ALL TABLES IN SCHEMA ml TO analyst_ro;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'data_engineer') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON indicatorobservation TO data_engineer;
        GRANT USAGE ON SCHEMA ml TO data_engineer;
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA ml TO data_engineer;
    END IF;
END $$;
