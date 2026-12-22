-- =============================================================================
--  09_workflow_postgres.sql : PostgreSQL-only part of the Part IV deployment
--    1. sequences for the surrogate keys (safe with concurrent sessions)
--    2. least-privilege roles of the application, row-level security on Document
--  Run by app/db.py after 08.  The file can be run again.
-- =============================================================================

-- 1. Surrogate keys.  The Part II tables have BIGINT keys without a generator;
--    each gets a sequence that starts after the largest existing key.
DO $$
DECLARE
    r record;
    v_max bigint;
BEGIN
    FOR r IN SELECT * FROM (VALUES
        ('public.party', 'partyid'), ('public.license', 'licenseid'), ('public.writingnumber', 'writingnumberid'),
        ('public.agentcontract', 'agentcontractid'), ('public.product', 'productid'),
        ('public.billingaccount', 'billingaccountid'), ('public.contract', 'contractid'),
        ('public.contractbenefit', 'benefitid'), ('public.contractpremium', 'premiumid'),
        ('public.contractparty', 'contractpartyid'), ('public.invoice', 'invoiceid'),
        ('public.document', 'documentid'), ('public.claim', 'claimid'), ('public.productrate', 'rateid'),
        ('public.workflowevent', 'eventid'), ('ml.underwriting_score', 'scoreid'), ('ml.training_run', 'runid')
    ) AS k(tab, col) LOOP
        EXECUTE format('CREATE SEQUENCE IF NOT EXISTS %s_seq', r.tab);
        EXECUTE format('ALTER TABLE %s ALTER COLUMN %I SET DEFAULT nextval(%L)', r.tab, r.col, r.tab || '_seq');
        EXECUTE format('SELECT coalesce(max(%I), 0) FROM %s', r.col, r.tab) INTO v_max;
        PERFORM setval((r.tab || '_seq')::regclass, greatest(v_max, 1), v_max > 0);
    END LOOP;
END $$;

-- 2. Roles.  app_policy and data_engineer exist since Part II; app_catalog is the
--    role of the actuary, the only one that may change the product catalog.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_catalog') THEN
        CREATE ROLE app_catalog NOLOGIN;
    END IF;
    -- the login user of the application switches to these roles with SET LOCAL ROLE
    EXECUTE format('GRANT app_policy, app_catalog, data_engineer TO %I', current_user);
END $$;

GRANT USAGE ON SCHEMA public, ml TO app_policy, app_catalog, data_engineer;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO app_policy, app_catalog, data_engineer;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA ml TO app_policy, data_engineer;

-- quoting and policy administration: business tables; may add scores, not models or outcomes
GRANT SELECT ON zipcode, county, product, productrate, agentcontract, policyoutcome, claim, mv_county_risk_profile TO app_policy;
GRANT SELECT, INSERT, UPDATE ON document, invoice, quoteapplication TO app_policy;
GRANT SELECT, INSERT ON quoteline, underwritingdecision, workflowevent TO app_policy;
GRANT SELECT ON ml.model_registry, ml.underwriting_model, ml.county_risk_score TO app_policy;
GRANT SELECT, INSERT ON ml.underwriting_score TO app_policy;

-- catalog maintenance
GRANT SELECT, INSERT, UPDATE ON product TO app_catalog;
GRANT SELECT, INSERT ON productrate, workflowevent TO app_catalog;

-- data pipeline: reads the business tables, writes models, scores, outcomes and the denormalized score
GRANT SELECT ON contract, contractbenefit, contractparty, party, product, quoteline, zipcode, county, document TO data_engineer;
GRANT SELECT, UPDATE ON quoteapplication TO data_engineer;
GRANT SELECT, INSERT ON policyoutcome, claim, workflowevent TO data_engineer;

GRANT SELECT, INSERT, UPDATE ON ml.model_registry, ml.underwriting_model TO data_engineer;
GRANT SELECT, INSERT ON ml.underwriting_score, ml.training_run TO data_engineer;
GRANT SELECT ON ml.county_risk_score TO data_engineer;

-- Row-level security of Document (enabled in Part II): underwriting files only
DROP POLICY IF EXISTS policy_docs ON document;
CREATE POLICY policy_docs ON document FOR ALL TO app_policy
    USING (contractid IS NOT NULL) WITH CHECK (contractid IS NOT NULL);
DROP POLICY IF EXISTS pipeline_docs ON document;
CREATE POLICY pipeline_docs ON document FOR SELECT TO data_engineer
    USING (contractid IS NOT NULL);

-- Supabase: the public REST API roles get no access to the new tables
DO $$
DECLARE r text;
BEGIN
    FOR r IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated') LOOP
        EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA public, ml FROM %I', r);
        EXECUTE format('REVOKE ALL ON ALL SEQUENCES IN SCHEMA public, ml FROM %I', r);
    END LOOP;
END $$;
