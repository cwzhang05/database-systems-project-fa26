-- =============================================================================
--  CSCI-GA.2433-001  Database Systems - Project Part IV
--  08_workflow.sql : tables of the quote-to-policy application and of the
--                    data-driven underwriting module.
--
--  Purely additive: no table of Parts I-III is changed.  The file is written in
--  the SQL subset shared by PostgreSQL and SQLite; app/db.py replaces
--     {ml}    by  ml.    (PostgreSQL)  or nothing (SQLite has no schemas)
--     {json}  by  JSONB  (PostgreSQL)  or TEXT
--  PostgreSQL-only objects (sequences, roles, partial indexes) are in script 09.
--  The file can be run again.
-- =============================================================================

-- 1. Workflow -----------------------------------------------------------------
-- One row per contract that entered through the application.  The last three
-- columns repeat the newest row of underwriting_score (denormalization): the
-- work list reads them without searching the score history of every quote.
CREATE TABLE IF NOT EXISTS quoteapplication (
    contractid         BIGINT       PRIMARY KEY REFERENCES contract (contractid),
    insuredage         INTEGER      NOT NULL CHECK (insuredage BETWEEN 18 AND 79),   -- age at the quote date
    countyfips         CHAR(5)      NOT NULL REFERENCES county (countyfips),
    accounttype        VARCHAR(10)  NOT NULL CHECK (accounttype IN ('Individual', 'Group')),
    currentdocumentid  BIGINT       REFERENCES document (documentid),
    currentscore       NUMERIC(7,6) CHECK (currentscore BETWEEN 0 AND 1),
    currentmodel       VARCHAR(40),
    reviewflag         BOOLEAN
);

-- Rate at the moment of the quote: a later change of the catalog does not alter it.
CREATE TABLE IF NOT EXISTS quoteline (
    benefitid          BIGINT        PRIMARY KEY REFERENCES contractbenefit (benefitid),
    quotedrate         NUMERIC(12,2) NOT NULL CHECK (quotedrate > 0),                 -- per 1,000 of coverage
    indicativepremium  NUMERIC(12,2) NOT NULL CHECK (indicativepremium >= 0)          -- standard class
);

-- The decision is always taken by a person and always has a reason.
CREATE TABLE IF NOT EXISTS underwritingdecision (
    contractid    BIGINT       PRIMARY KEY REFERENCES contract (contractid),
    decision      VARCHAR(10)  NOT NULL CHECK (decision IN ('Approved', 'Declined')),
    ratingclass   VARCHAR(20)  CHECK (ratingclass IN ('Preferred', 'Standard', 'Substandard 1', 'Substandard 2', 'Substandard 3')),
    ratingfactor  NUMERIC(4,2) CHECK (ratingfactor BETWEEN 0.50 AND 3.00),
    reason        VARCHAR(500) NOT NULL,
    scoreid       BIGINT,                                    -- score that was on the screen
    decidedby     VARCHAR(60)  NOT NULL,
    decidedat     TIMESTAMP    NOT NULL,
    CHECK ((decision = 'Approved') = (ratingclass IS NOT NULL AND ratingfactor IS NOT NULL))
);

CREATE TABLE IF NOT EXISTS productrate (                     -- history of the catalog rates
    rateid          BIGINT        PRIMARY KEY,
    productid       BIGINT        NOT NULL REFERENCES product (productid),
    baseannualrate  NUMERIC(12,2) NOT NULL CHECK (baseannualrate > 0),
    effectivedate   DATE          NOT NULL,
    reason          VARCHAR(300)  NOT NULL,
    changedby       VARCHAR(60)   NOT NULL
);

CREATE TABLE IF NOT EXISTS policyoutcome (                   -- label for the training of the model
    contractid     BIGINT   PRIMARY KEY REFERENCES contract (contractid),
    claimoccurred  BOOLEAN  NOT NULL,                        -- a claim within 12 months of issue
    observedon     DATE     NOT NULL
);

CREATE TABLE IF NOT EXISTS workflowevent (                   -- audit trail, append only
    eventid     BIGINT       PRIMARY KEY,
    contractid  BIGINT       REFERENCES contract (contractid),
    event       VARCHAR(30)  NOT NULL,
    actor       VARCHAR(60)  NOT NULL,
    detail      VARCHAR(600) NOT NULL,
    occurredat  TIMESTAMP    NOT NULL
);

-- 2. Data-driven module -------------------------------------------------------
CREATE TABLE IF NOT EXISTS {ml}underwriting_model (          -- extends ml.model_registry
    modelversion   VARCHAR(40)  PRIMARY KEY REFERENCES {ml}model_registry (modelversion),
    parentversion  VARCHAR(40),
    state          VARCHAR(10)  NOT NULL CHECK (state IN ('ACTIVE', 'RETIRED', 'REJECTED')),
    reviewcutoff   NUMERIC(7,6) NOT NULL,
    parameters     {json}       NOT NULL,                    -- fitted transformation and coefficients
    metrics        {json}       NOT NULL,
    createdat      TIMESTAMP    NOT NULL
);

CREATE TABLE IF NOT EXISTS {ml}underwriting_score (          -- history, never updated
    scoreid       BIGINT       PRIMARY KEY,
    contractid    BIGINT       NOT NULL REFERENCES contract (contractid),
    documentid    BIGINT       NOT NULL REFERENCES document (documentid),
    modelversion  VARCHAR(40)  NOT NULL REFERENCES {ml}underwriting_model (modelversion),
    riskscore     NUMERIC(7,6) NOT NULL CHECK (riskscore BETWEEN 0 AND 1),
    reviewflag    BOOLEAN      NOT NULL,
    scoredat      TIMESTAMP    NOT NULL,
    UNIQUE (contractid, documentid, modelversion)            -- one score per input and model
);

CREATE TABLE IF NOT EXISTS {ml}training_run (                -- every decision of the source monitor
    runid         BIGINT       PRIMARY KEY,
    sourcehash    CHAR(64)     NOT NULL,                     -- corpus files + labelled contracts
    corpushash    CHAR(64)     NOT NULL,                     -- corpus files only
    outcomes      INTEGER      NOT NULL,                     -- labelled contracts at that time
    result        VARCHAR(20)  NOT NULL CHECK (result IN ('BASELINE', 'ACTIVATED', 'REJECTED', 'INVALID_INPUT')),
    modelversion  VARCHAR(40),
    detail        TEXT         NOT NULL,
    finishedat    TIMESTAMP    NOT NULL
);

-- 3. Indexes: foreign keys and access paths that are not yet covered ----------
CREATE INDEX IF NOT EXISTS ix_quoteapplication_county    ON quoteapplication (countyfips);
CREATE INDEX IF NOT EXISTS ix_quoteapplication_document  ON quoteapplication (currentdocumentid);
CREATE INDEX IF NOT EXISTS ix_productrate_product        ON productrate (productid, rateid);
CREATE INDEX IF NOT EXISTS ix_workflowevent_contract     ON workflowevent (contractid, eventid);
CREATE INDEX IF NOT EXISTS ix_underwriting_score_contract ON {ml}underwriting_score (contractid, scoreid);
CREATE INDEX IF NOT EXISTS ix_underwriting_score_document ON {ml}underwriting_score (documentid);
CREATE INDEX IF NOT EXISTS ix_underwriting_score_model   ON {ml}underwriting_score (modelversion);
CREATE INDEX IF NOT EXISTS ix_training_run_source        ON {ml}training_run (sourcehash);
CREATE UNIQUE INDEX IF NOT EXISTS ux_underwriting_model_active ON {ml}underwriting_model (state) WHERE state = 'ACTIVE';
