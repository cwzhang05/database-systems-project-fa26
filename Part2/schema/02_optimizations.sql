-- =====================================================================
-- Project Part 2: Physical / performance optimizations (PostgreSQL 16)
-- Run after 01_logical_schema.sql.
--   O2  indexes on foreign keys (PostgreSQL does not create them)
--   O3  workload-driven composite, partial and JSONB indexes
--   O4  business rules that need triggers
--   O5  views / materialized view for derived data and the document link
--   O6  access control for PHI
-- Each block below is labelled with the step ID used in report Table 7.
-- Safe to run on a fresh database; roles are created only if they do not exist yet.
-- =====================================================================

-- ---------------------------------------------------------------------
-- O2. Indexes on foreign-key columns that are not the leading column of a
--     primary key or unique constraint (generated from the catalog)
--     Why: PostgreSQL indexes primary keys automatically but not foreign keys.
--     Without these, every join from parent to child and every check when a
--     parent row is deleted would scan the whole child table.
-- ---------------------------------------------------------------------
CREATE INDEX ix_county_statecode ON County (StateCode);
CREATE INDEX ix_zipcode_primarycountyfips ON ZipCode (PrimaryCountyFIPS);
CREATE INDEX ix_zipcode_statecode ON ZipCode (StateCode);
CREATE INDEX ix_party_zip ON Party (Zip);
CREATE INDEX ix_partyrelation_relatedpartyid ON PartyRelation (RelatedPartyID);
CREATE INDEX ix_license_partyid ON License (PartyID);
CREATE INDEX ix_writingnumber_licenseid ON WritingNumber (LicenseID);
CREATE INDEX ix_salesunit_parentunitid ON SalesUnit (ParentUnitID);
CREATE INDEX ix_salesunit_statecode ON SalesUnit (StateCode);
CREATE INDEX ix_agentcontract_parentagentcontractid ON AgentContract (ParentAgentContractID);
CREATE INDEX ix_agentcontract_unitid ON AgentContract (UnitID);
CREATE INDEX ix_agentcontract_writingnumberid ON AgentContract (WritingNumberID);
CREATE INDEX ix_contest_sponsorunitid ON Contest (SponsorUnitID);
CREATE INDEX ix_account_zip ON Account (Zip);
CREATE INDEX ix_accountalias_accountid ON AccountAlias (AccountID);
CREATE INDEX ix_accountrelation_masteraccountid ON AccountRelation (MasterAccountID);
CREATE INDEX ix_accountparty_partyid ON AccountParty (PartyID);
CREATE INDEX ix_billingaccount_zip ON BillingAccount (Zip);
CREATE INDEX ix_account_billingaccount_billingaccountid ON Account_BillingAccount (BillingAccountID);
CREATE INDEX ix_accountagent_agentcontractid ON AccountAgent (AgentContractID);
CREATE INDEX ix_dataset_parentdatasetid ON Dataset (ParentDatasetID);
CREATE INDEX ix_dataset_sourceid ON Dataset (SourceID);
CREATE INDEX ix_healthindicator_datasetid ON HealthIndicator (DatasetID);
CREATE INDEX ix_healthindicator_diseasecode ON HealthIndicator (DiseaseCode);
CREATE INDEX ix_healthindicator_riskfactorcode ON HealthIndicator (RiskFactorCode);
CREATE INDEX ix_indicatorobservation_datasetid ON IndicatorObservation (DatasetID);
CREATE INDEX ix_product_baseproductid ON Product (BaseProductID);
CREATE INDEX ix_contract_billingaccountid ON Contract (BillingAccountID);
CREATE INDEX ix_contract_accountid ON Contract (AccountID);
CREATE INDEX ix_contract_productid ON Contract (ProductID);
CREATE INDEX ix_contractbenefit_productid ON ContractBenefit (ProductID);
CREATE INDEX ix_contractbenefit_contractid ON ContractBenefit (ContractID);
CREATE INDEX ix_contractpremium_benefitid ON ContractPremium (BenefitID);
CREATE INDEX ix_contractparty_benefitid_contractid ON ContractParty (BenefitID, ContractID);
CREATE INDEX ix_contractparty_partyid ON ContractParty (PartyID);
CREATE INDEX ix_invoice_billingaccountid ON Invoice (BillingAccountID);
CREATE INDEX ix_claim_diseasecode ON Claim (DiseaseCode);
CREATE INDEX ix_claim_insuredpartyid ON Claim (InsuredPartyID);
CREATE INDEX ix_claim_claimantpartyid ON Claim (ClaimantPartyID);
CREATE INDEX ix_claim_benefitid ON Claim (BenefitID);
CREATE INDEX ix_document_partyid ON Document (PartyID);
CREATE INDEX ix_document_contractid ON Document (ContractID);
CREATE INDEX ix_document_claimid ON Document (ClaimID);

-- ---------------------------------------------------------------------
-- O3. Workload-driven indexes
-- ---------------------------------------------------------------------
-- Commission and production-credit runs scan premiums by seller and sign date
CREATE INDEX ix_premium_seller_signdate ON ContractPremium (SellingAgentContractID, AppSignDate);
-- "Primary contract of an associate on a date" (production credit, case 7-8)
CREATE INDEX ix_agentcontract_primary ON AgentContract (WritingNumberID, StartDate) WHERE ContractType = 'Primary';
-- Quote screen: open quotes only (small, hot subset of Contract)
CREATE INDEX ix_contract_open_quotes ON Contract (QuoteDate) WHERE Status = 'Quoted';
-- County / year lookups on the curated facts
CREATE INDEX ix_obs_county_year ON IndicatorObservation (CountyFIPS, DataYear);
-- Search inside OCR / extracted metadata of unstructured documents
CREATE INDEX ix_document_metadata ON Document USING GIN (ExtractedMetadata jsonb_path_ops);
-- Customer search by natural identifiers (former Part 1 natural key)
CREATE INDEX ix_party_name_dob ON Party (LastName, FirstName, DOB);

-- ---------------------------------------------------------------------
-- O4. Rules that cannot be expressed as declarative constraints
-- ---------------------------------------------------------------------
-- (a) At most one active Primary agent contract (SitCode0) per associate (case 7-5).
--     The associate is reached through WritingNumber -> License -> Party.
CREATE OR REPLACE FUNCTION trg_one_primary_per_associate() RETURNS trigger AS $$
DECLARE v_party BIGINT;                                   -- the associate (Party) who owns the new contract
BEGIN
  IF NEW.ContractType <> 'Primary' THEN RETURN NEW; END IF;   -- side deals are not limited
  SELECT l.PartyID INTO v_party
  FROM WritingNumber w JOIN License l ON l.LicenseID = w.LicenseID
  WHERE w.WritingNumberID = NEW.WritingNumberID;
  IF EXISTS (
      SELECT 1 FROM AgentContract ac
      JOIN WritingNumber w ON w.WritingNumberID = ac.WritingNumberID
      JOIN License l       ON l.LicenseID = w.LicenseID
      WHERE l.PartyID = v_party AND ac.ContractType = 'Primary'
        AND ac.AgentContractID <> NEW.AgentContractID      -- ignore the row itself on UPDATE
        -- && = the two validity periods overlap (an open EndDate means 'until further notice')
        AND daterange(ac.StartDate, ac.EndDate, '[]') && daterange(NEW.StartDate, NEW.EndDate, '[]')) THEN
    RAISE EXCEPTION 'Associate % already has an active Primary contract', v_party;
  END IF;
  RETURN NEW;                                               -- accept the row
END $$ LANGUAGE plpgsql;
CREATE TRIGGER agentcontract_one_primary BEFORE INSERT OR UPDATE ON AgentContract
  FOR EACH ROW EXECUTE FUNCTION trg_one_primary_per_associate();

-- (b) Active commission-heir shares of one associate may not exceed 100 % (cases 9-10, 9-11).
CREATE OR REPLACE FUNCTION trg_heir_share_limit() RETURNS trigger AS $$
BEGIN
  -- sum of the other active heir shares of the same associate + the new share must stay <= 100
  IF NEW.RelationType = 'CommissionHeir' AND (
      SELECT COALESCE(SUM(SharePercent),0) FROM PartyRelation
      WHERE PartyID = NEW.PartyID AND RelationType = 'CommissionHeir' AND EndDate IS NULL
        AND NOT (RelatedPartyID = NEW.RelatedPartyID AND StartDate = NEW.StartDate)) + NEW.SharePercent > 100 THEN
    RAISE EXCEPTION 'Commission shares of associate % exceed 100%%', NEW.PartyID;
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER partyrelation_heir_share BEFORE INSERT OR UPDATE ON PartyRelation
  FOR EACH ROW EXECUTE FUNCTION trg_heir_share_limit();

-- ---------------------------------------------------------------------
-- O5. Derived data and the document link
-- ---------------------------------------------------------------------
-- Contract line of business (replaces the removed Contract.ContractType, step N3)
CREATE VIEW v_contract AS
SELECT c.*, p.LineOfBusiness AS ContractType
FROM Contract c JOIN Product p ON p.ProductID = c.ProductID;

-- Associate of a writing number (replaces the removed WritingNumber.PartyID, step N2)
CREATE VIEW v_writing_number AS
SELECT w.*, l.PartyID, l.LicenseState
FROM WritingNumber w JOIN License l ON l.LicenseID = w.LicenseID;

-- Invoice lines (Part 1, Section 3.6), now a view instead of a table
CREATE VIEW v_invoice_line AS
SELECT i.InvoiceID, c.ContractID, cb.BenefitID, cp.PremiumID,
       ROUND(cp.AnnualizedPremium / 12, 2) AS MonthlyAmount
FROM Invoice i
JOIN Contract c         ON c.BillingAccountID = i.BillingAccountID AND c.Status = 'InForce'
JOIN ContractBenefit cb ON cb.ContractID = c.ContractID
                       AND cb.EffectiveDate <= i.PeriodEnd
                       AND (cb.EndDate IS NULL OR cb.EndDate >= i.PeriodStart)
JOIN ContractPremium cp ON cp.BenefitID = cb.BenefitID;

-- Production credit (Part 1, Section 3.6) materialized: refreshed nightly,
-- read many times by contest scoring.
-- home:  for each premium, the sales unit of the seller's Primary contract on the sign date
-- chain: walk up SalesUnit.ParentUnitID so every higher unit also receives the credit
-- Refresh with: REFRESH MATERIALIZED VIEW mv_production_credit;
CREATE MATERIALIZED VIEW mv_production_credit AS
WITH RECURSIVE home AS (
  SELECT cp.PremiumID, cp.AnnualizedPremium, cp.AppSignDate, ac.UnitID
  FROM ContractPremium cp
  JOIN v_writing_number sell ON sell.WritingNumberID =
       (SELECT WritingNumberID FROM AgentContract WHERE AgentContractID = cp.SellingAgentContractID)
  JOIN v_writing_number wn2  ON wn2.PartyID = sell.PartyID
  JOIN AgentContract ac      ON ac.WritingNumberID = wn2.WritingNumberID
                            AND ac.ContractType = 'Primary'
                            AND cp.AppSignDate >= ac.StartDate
                            AND (ac.EndDate IS NULL OR cp.AppSignDate <= ac.EndDate)
), chain AS (
  SELECT PremiumID, AnnualizedPremium, AppSignDate, UnitID FROM home
  UNION ALL
  SELECT ch.PremiumID, ch.AnnualizedPremium, ch.AppSignDate, su.ParentUnitID
  FROM chain ch JOIN SalesUnit su ON su.UnitID = ch.UnitID
  WHERE su.ParentUnitID IS NOT NULL
)
SELECT * FROM chain;
CREATE INDEX ix_mv_credit_unit_date ON mv_production_credit (UnitID, AppSignDate);

-- Hybrid link: each claim with the unstructured documents stored in the lake
CREATE VIEW v_claim_document AS
SELECT c.ClaimID, c.ClaimNumber, c.ClaimDate, d.DocumentID, d.DocumentType,
       d.StorageURI, d.MimeType, d.SHA256, d.Sensitivity, d.RetentionUntil
FROM Claim c JOIN Document d ON d.ClaimID = c.ClaimID;

-- ---------------------------------------------------------------------
-- O6. Access control (least privilege; PHI isolated)
-- ---------------------------------------------------------------------
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_policy') THEN CREATE ROLE app_policy NOLOGIN; END IF; END $$;   -- quoting / policy administration
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_claims') THEN CREATE ROLE app_claims NOLOGIN; END IF; END $$;   -- claims processing
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'analyst_ro') THEN CREATE ROLE analyst_ro NOLOGIN; END IF; END $$;   -- actuaries / reporting
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'data_engineer') THEN CREATE ROLE data_engineer NOLOGIN; END IF; END $$;   -- lake loads into curated tables

-- policy administration writes customers, contracts and billing data
GRANT SELECT, INSERT, UPDATE ON Party, Contract, ContractBenefit, ContractPremium, ContractParty, BillingAccount TO app_policy;
GRANT SELECT ON Product, v_contract TO app_policy;
-- claims processing works with claims and their documents
GRANT SELECT, INSERT, UPDATE ON Claim, Document TO app_claims;
GRANT SELECT ON v_claim_document TO app_claims;
-- analysts read everything except protected health information
GRANT SELECT ON ALL TABLES IN SCHEMA public TO analyst_ro;
REVOKE SELECT ON Document, v_claim_document FROM analyst_ro;           -- PHI not visible to analysts
-- the lake pipeline only loads catalog and curated tables
GRANT INSERT, UPDATE, SELECT ON DataSource, Dataset, HealthIndicator, IndicatorObservation TO data_engineer;

-- Row-level security: claims staff only see documents of claims (not underwriting files)
ALTER TABLE Document ENABLE ROW LEVEL SECURITY;
CREATE POLICY claims_docs ON Document FOR SELECT TO app_claims USING (ClaimID IS NOT NULL);
