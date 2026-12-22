-- =====================================================================
-- Project Part 2: Optimized hybrid logical schema (PostgreSQL 16)
-- Starts from the Part 1 conceptual model (20 entities) and applies:
--   N1-N4  normalization steps (3NF / BCNF)
--   O1     composite FK for a Part 1 textual rule
--   H1-H3  hybrid extensions linking structured data to the data lake
-- Section markers below refer to the report (Section 3).
--
-- How to run:  psql -f schema/01_logical_schema.sql   (or python azure/load_postgres.py "<dsn>")
--              then 02_optimizations.sql, then 03_load_curated.sql
-- Conventions: surrogate keys are BIGINT (8-byte integers, room for very large tables);
--              enumerations are CHECK constraints; alternate (natural) keys are UNIQUE;
--              every relationship is a FOREIGN KEY on the child side. Tables are created
--              parent-first so that each REFERENCES clause points to an existing table.
-- =====================================================================

-- ---------------------------------------------------------------------
-- N1. Geographic reference data (removes Zip -> City, State transitive
--     dependency from Party, Account, BillingAccount; provides the
--     county key used to join external health data in the data lake)
-- ---------------------------------------------------------------------
-- StateRef: U.S. states (and DC, Puerto Rico). Loaded from the pipeline; StateFIPS is the 2-digit Census code.
CREATE TABLE StateRef (
    StateCode   CHAR(2)      PRIMARY KEY,
    StateName   VARCHAR(50)  NOT NULL,
    StateFIPS   CHAR(2)      NOT NULL UNIQUE
);

-- County: U.S. counties keyed by 5-digit FIPS. This key links customers (via ZIP) to the county-level
-- public health data in IndicatorObservation.
CREATE TABLE County (
    CountyFIPS  CHAR(5)      PRIMARY KEY,               -- state FIPS + county FIPS
    CountyName  VARCHAR(100) NOT NULL,
    StateCode   CHAR(2)      NOT NULL REFERENCES StateRef(StateCode)
);

-- ZipCode: ZIP code -> state and primary county (largest land-area share), from the Census ZCTA file.
-- Party, Account and BillingAccount keep only Address + Zip; City/State are derived from here.
CREATE TABLE ZipCode (
    Zip               CHAR(5)     PRIMARY KEY,
    City              VARCHAR(50),                         -- not in the Census ZCTA file; filled from USPS data later
    StateCode         CHAR(2)     NOT NULL REFERENCES StateRef(StateCode),
    PrimaryCountyFIPS CHAR(5)     NOT NULL REFERENCES County(CountyFIPS)
);

-- ---------------------------------------------------------------------
-- Parties
-- ---------------------------------------------------------------------
-- Party: Any person or organization the insurer deals with (insured, owner, payer, beneficiary, agent,
-- employee, trust ...). One row per real-world party; roles are stored in the relationship tables.
-- CK_Party_Name: persons need first/last name, trusts and organizations need OrgName.
CREATE TABLE Party (
    PartyID            BIGINT       PRIMARY KEY,
    PartyType          VARCHAR(20)  NOT NULL CHECK (PartyType IN ('Person','Trust','Organization')),
    LastName           VARCHAR(50),
    FirstName          VARCHAR(50),
    MiddleInitial      CHAR(1),
    Suffix             VARCHAR(10),
    DOB                DATE,
    OrgName            VARCHAR(100),
    Gender             CHAR(1),
    SSN_TIN            VARCHAR(20)  NOT NULL,                             -- SSN for persons, EIN for organizations (see TINType)
    TINType            VARCHAR(10)  NOT NULL CHECK (TINType IN ('SSN','EIN')),
    Email              VARCHAR(100),
    Phone              VARCHAR(20),
    Address            VARCHAR(100),
    Zip                CHAR(5)      REFERENCES ZipCode(Zip),          -- N1
    PreferredLanguage  VARCHAR(20),
    CONSTRAINT UK_Party_TIN UNIQUE (TINType, SSN_TIN),
    CONSTRAINT CK_Party_Name CHECK (
        (PartyType = 'Person' AND LastName IS NOT NULL AND FirstName IS NOT NULL) OR
        (PartyType <> 'Person' AND OrgName IS NOT NULL))
);

-- PartyRelation: Recursive relationship between two parties (family, recruiter, broker, commission heir).
-- CommissionHeir rows carry the share of commissions the heir receives (Part 1 cases 9-10, 9-11);
-- the 100 % limit across heirs is enforced by a trigger in 02_optimizations.sql.
CREATE TABLE PartyRelation (
    PartyID         BIGINT       NOT NULL REFERENCES Party(PartyID),
    RelatedPartyID  BIGINT       NOT NULL REFERENCES Party(PartyID),
    RelationType    VARCHAR(20)  NOT NULL CHECK (RelationType IN ('Spouse','Child','Parent','Recruiter','Broker','CommissionHeir')),
    StartDate       DATE         NOT NULL,
    EndDate         DATE,
    SharePercent    NUMERIC(5,2) CHECK (SharePercent > 0 AND SharePercent <= 100),   -- only for CommissionHeir
    PRIMARY KEY (PartyID, RelatedPartyID, RelationType, StartDate),
    CONSTRAINT CK_PR_Self  CHECK (PartyID <> RelatedPartyID),
    CONSTRAINT CK_PR_Heir  CHECK (RelationType <> 'CommissionHeir' OR SharePercent IS NOT NULL)
);

-- ---------------------------------------------------------------------
-- Sales organization
-- ---------------------------------------------------------------------
-- N2. License split out of WritingNumber: license attributes depend on
--     (LicenseState, LicenseNumber), not on WritingNumberID (3NF).
-- License: State insurance license of an agent (one per state and line of business).
CREATE TABLE License (
    LicenseID              BIGINT       PRIMARY KEY,
    PartyID                BIGINT       NOT NULL REFERENCES Party(PartyID),
    LicenseState           CHAR(2)      NOT NULL REFERENCES StateRef(StateCode),
    LicenseNumber          VARCHAR(30)  NOT NULL,
    LineOfBusiness         VARCHAR(10)  NOT NULL CHECK (LineOfBusiness IN ('Life','AH','Flex')),
    IssuingDOI             VARCHAR(100),
    IssueDate              DATE,
    ExpirationDate         DATE,
    CONSTRAINT UK_License UNIQUE (LicenseState, LicenseNumber, LineOfBusiness)
);

-- WritingNumber: Company-specific writing number of a licensed agent; an agent can hold one per company (COL / NY).
CREATE TABLE WritingNumber (
    WritingNumberID  BIGINT       PRIMARY KEY,
    LicenseID        BIGINT       NOT NULL REFERENCES License(LicenseID),   -- N2 (PartyID now derived via License)
    CompanyCode      VARCHAR(5)   NOT NULL CHECK (CompanyCode IN ('COL','NY')),
    WritingNumber    VARCHAR(20)  NOT NULL,
    IssueDate        DATE,
    Status           VARCHAR(20),
    TerminationDate  DATE,
    CONSTRAINT UK_WritingNumber UNIQUE (CompanyCode, WritingNumber)
);

-- SalesUnit: Sales organization hierarchy (territory > state operation > division > region > district),
-- stored as a self-reference (ParentUnitID).
CREATE TABLE SalesUnit (
    UnitID        BIGINT       PRIMARY KEY,
    UnitType      VARCHAR(20)  NOT NULL CHECK (UnitType IN ('Territory','StateOperation','StateOpDivision','Region','District')),
    UnitName      VARCHAR(100) NOT NULL,
    StateCode     CHAR(2)      REFERENCES StateRef(StateCode),
    ParentUnitID  BIGINT       REFERENCES SalesUnit(UnitID),
    StartDate     DATE         NOT NULL,
    EndDate       DATE,
    CONSTRAINT CK_SU_Self CHECK (ParentUnitID IS NULL OR ParentUnitID <> UnitID)
);

-- AgentContract: Agent contract (SitCode). ContractType Primary = the associate's main contract (SitCode0),
-- SideDeal = additional contracts. ParentAgentContractID gives the manager hierarchy (Level).
-- Rule 'one active Primary contract per associate' is enforced by a trigger in 02_optimizations.sql.
CREATE TABLE AgentContract (
    AgentContractID        BIGINT       PRIMARY KEY,
    SitCode                VARCHAR(20)  NOT NULL UNIQUE,
    WritingNumberID        BIGINT       NOT NULL REFERENCES WritingNumber(WritingNumberID),
    ContractType           VARCHAR(10)  NOT NULL CHECK (ContractType IN ('Primary','SideDeal')),
    Level                  VARCHAR(10)  NOT NULL CHECK (Level IN ('Agent','DSC','RSC','SSC','TD')),   -- position in the manager hierarchy
    UnitID                 BIGINT       REFERENCES SalesUnit(UnitID),
    ParentAgentContractID  BIGINT       REFERENCES AgentContract(AgentContractID),
    CommissionRate         NUMERIC(5,4),                                      -- current contractual rate (0.0500 = 5 %)
    StartDate              DATE         NOT NULL,
    EndDate                DATE,                                              -- NULL = still active
    CONSTRAINT CK_AC_Self CHECK (ParentAgentContractID IS NULL OR ParentAgentContractID <> AgentContractID)
);

-- Contest: Sales contest sponsored by a sales unit; scored from production credit (mv_production_credit).
CREATE TABLE Contest (
    ContestID      BIGINT        PRIMARY KEY,
    ContestName    VARCHAR(100)  NOT NULL,
    SponsorUnitID  BIGINT        NOT NULL REFERENCES SalesUnit(UnitID),
    ScoredLevel    VARCHAR(20),
    Criteria       VARCHAR(200),
    Threshold      NUMERIC(12,2),
    Prize          VARCHAR(100),
    PrizeAmount    NUMERIC(12,2),
    StartDate      DATE          NOT NULL,
    EndDate        DATE
);

-- ---------------------------------------------------------------------
-- Group accounts and billing
-- ---------------------------------------------------------------------
-- Account: Employer / group account. The natural key UK_Account prevents duplicate accounts.
CREATE TABLE Account (
    AccountID          BIGINT       PRIMARY KEY,
    CompanyCode        VARCHAR(5)   NOT NULL CHECK (CompanyCode IN ('COL','NY')),
    AccountName        VARCHAR(100) NOT NULL,
    Address            VARCHAR(100) NOT NULL,
    Zip                CHAR(5)      NOT NULL REFERENCES ZipCode(Zip),      -- N1
    TaxIDNumber        VARCHAR(20),
    IndustryCode       VARCHAR(10),
    NumberOfEmployees  INTEGER      CHECK (NumberOfEmployees >= 0),
    ActivityStatus     VARCHAR(20),
    PlanYearStartDate  DATE,
    PlanYearEndDate    DATE,
    CONSTRAINT UK_Account UNIQUE (CompanyCode, AccountName, Address, Zip)
);

-- AccountAlias: Account identifiers from legacy systems (GM Columbus, GM New York, Flex) mapped to the
-- single Account; ReviewStatus records the manual confirmation of each match.
CREATE TABLE AccountAlias (
    AliasSource       VARCHAR(20)  NOT NULL CHECK (AliasSource IN ('GM_COLUMBUS','GM_NEWYORK','FLEX')),
    AliasID           VARCHAR(30)  NOT NULL,
    AccountID         BIGINT       NOT NULL REFERENCES Account(AccountID),
    AliasName         VARCHAR(100),
    AliasAddress      VARCHAR(100),
    AliasCity         VARCHAR(50),        -- kept as captured: legacy values are not normalized on purpose
    AliasState        CHAR(2),
    AliasZip          VARCHAR(10),
    AliasCompanyCode  VARCHAR(5),
    LoadDate          DATE,
    ReviewStatus      VARCHAR(20)  CHECK (ReviewStatus IN ('Pending','Confirmed','Rejected')),
    ReviewDate        DATE,
    PRIMARY KEY (AliasSource, AliasID)
);

-- AccountRelation: Group-master and flex-master relationships between accounts (self-reference).
CREATE TABLE AccountRelation (
    AccountID        BIGINT       NOT NULL REFERENCES Account(AccountID),
    MasterAccountID  BIGINT       NOT NULL REFERENCES Account(AccountID),
    RelationType     VARCHAR(20)  NOT NULL CHECK (RelationType IN ('GroupMaster','FlexMaster')),
    StartDate        DATE,
    EndDate          DATE,
    PRIMARY KEY (AccountID, MasterAccountID, RelationType),
    CONSTRAINT CK_AR_Self CHECK (AccountID <> MasterAccountID)
);

-- AccountParty: Employees and administrators of a group account over time.
CREATE TABLE AccountParty (
    AccountID       BIGINT       NOT NULL REFERENCES Account(AccountID),
    PartyID         BIGINT       NOT NULL REFERENCES Party(PartyID),
    Role            VARCHAR(10)  NOT NULL CHECK (Role IN ('Employee','Admin')),
    StartDate       DATE         NOT NULL,
    EndDate         DATE,
    LineOfBusiness  VARCHAR(10)  CHECK (LineOfBusiness IN ('Life','AH','Flex')),
    EmployeeType    VARCHAR(10)  CHECK (EmployeeType IN ('Salaried','Hourly')),
    Department      VARCHAR(50),
    PRIMARY KEY (AccountID, PartyID, Role, StartDate)
);

-- BillingAccount: Where and how a bill is sent; one BillingAccount can serve several accounts and contracts.
CREATE TABLE BillingAccount (
    BillingAccountID   BIGINT       PRIMARY KEY,
    BillingName        VARCHAR(100) NOT NULL,
    BillingAddress     VARCHAR(100) NOT NULL,
    Zip                CHAR(5)      NOT NULL REFERENCES ZipCode(Zip),      -- N1
    BillingPhone       VARCHAR(20),
    OnlineBillingFlag  BOOLEAN      NOT NULL DEFAULT FALSE,                -- TRUE = bill delivered online
    ActivityStatus     VARCHAR(20)
);

-- Account_BillingAccount: Which billing account bills an account, per line of business and period (many-to-many).
CREATE TABLE Account_BillingAccount (
    AccountID         BIGINT       NOT NULL REFERENCES Account(AccountID),
    BillingAccountID  BIGINT       NOT NULL REFERENCES BillingAccount(BillingAccountID),
    LineOfBusiness    VARCHAR(10)  NOT NULL CHECK (LineOfBusiness IN ('Life','AH','Flex')),
    StartDate         DATE         NOT NULL,
    EmployeeType      VARCHAR(10)  CHECK (EmployeeType IN ('Salaried','Hourly')),
    BillingFrequency  VARCHAR(20),
    GracePeriodDays   INTEGER      CHECK (GracePeriodDays >= 0),
    EndDate           DATE,
    PRIMARY KEY (AccountID, BillingAccountID, LineOfBusiness, StartDate)
);

-- AccountAgent: Agents servicing an account over time (original servicing, servicing, assisting, broker).
CREATE TABLE AccountAgent (
    AccountID        BIGINT       NOT NULL REFERENCES Account(AccountID),
    AgentContractID  BIGINT       NOT NULL REFERENCES AgentContract(AgentContractID),
    Role             VARCHAR(20)  NOT NULL CHECK (Role IN ('OriginalServicing','Servicing','Assisting','Broker')),
    StartDate        DATE         NOT NULL,
    EndDate          DATE,
    LastServiceDate  DATE,
    PRIMARY KEY (AccountID, AgentContractID, Role, StartDate)
);

-- ---------------------------------------------------------------------
-- H1. External data catalog and lineage (metadata of the data lake)
-- ---------------------------------------------------------------------
-- DataSource: Publisher of an external or internal data source (CDC PLACES, CHR, Census, EPA, WHO, internal).
CREATE TABLE DataSource (
    SourceID          VARCHAR(30)  PRIMARY KEY,           -- e.g. CDC_PLACES
    SourceName        VARCHAR(150) NOT NULL,
    Publisher         VARCHAR(100) NOT NULL,
    HomepageURL       VARCHAR(300),
    LicenseTerms      VARCHAR(100),
    RefreshFrequency  VARCHAR(20)  CHECK (RefreshFrequency IN ('Daily','Weekly','Monthly','Quarterly','Annual','Ad hoc'))
);

-- Dataset: One row per file in the data lake (raw, cleansed or curated) with its location, hash and
-- quality status. ParentDatasetID records lineage: curated <- cleansed <- raw.
CREATE TABLE Dataset (
    DatasetID        BIGINT       PRIMARY KEY,
    SourceID         VARCHAR(30)  NOT NULL REFERENCES DataSource(SourceID),
    DatasetName      VARCHAR(150) NOT NULL,
    DataKind         VARCHAR(15)  NOT NULL CHECK (DataKind IN ('Structured','SemiStructured','Unstructured')),
    FileFormat       VARCHAR(20)  NOT NULL,                -- CSV, XPT, JSON, PDF, HTML, Parquet ...
    LakeZone         VARCHAR(10)  NOT NULL CHECK (LakeZone IN ('raw','cleansed','curated')),   -- zone of the lake
    StorageURI       VARCHAR(500) NOT NULL,                -- abfss://... or lake/raw/... path
    GeoGrain         VARCHAR(20),                          -- Nation, State, County, ZIP, Individual
    TimeGrain        VARCHAR(20),
    IngestedAt       TIMESTAMP    NOT NULL,
    RecordCount      BIGINT,
    SHA256           CHAR(64),                             -- file hash: proves the file has not changed
    ParentDatasetID  BIGINT       REFERENCES Dataset(DatasetID),   -- lineage: raw -> cleansed -> curated
    QualityStatus    VARCHAR(15)  CHECK (QualityStatus IN ('Unchecked','Passed','Warning','Failed')),   -- result of the pipeline's checks
    CONSTRAINT UK_Dataset UNIQUE (StorageURI)
);

-- ---------------------------------------------------------------------
-- H2. Chronic-disease knowledge model (factors from the Part 2 diagram)
-- ---------------------------------------------------------------------
-- ChronicDisease: The six typical chronic diseases of the assignment diagram.
CREATE TABLE ChronicDisease (
    DiseaseCode   VARCHAR(10)  PRIMARY KEY,               -- CVD, DIAB, OBES, CANC, CRD, HLIP
    DiseaseName   VARCHAR(100) NOT NULL,
    ICD10Range    VARCHAR(50)
);

-- RiskFactor: The factors of the assignment diagram with their category (Changeable, Unchangeable,
-- HardToChange = sub-group of Unchangeable, SocialEnvironmental, Other).
CREATE TABLE RiskFactor (
    RiskFactorCode  VARCHAR(20)  PRIMARY KEY,              -- SMOKING, INACTIVITY, AGE, URBANIZATION ...
    FactorName      VARCHAR(100) NOT NULL,
    FactorCategory  VARCHAR(25)  NOT NULL CHECK (FactorCategory IN ('Changeable','Unchangeable','HardToChange','SocialEnvironmental','Other'))  -- HardToChange = sub-group of Unchangeable in the assignment diagram
);

-- HealthIndicator: A measurable indicator from a public dataset and the factor or disease it measures
-- (e.g. PLACES_CSMOKING measures SMOKING, PLACES_DIABETES measures DIAB).
CREATE TABLE HealthIndicator (
    IndicatorID     VARCHAR(30)  PRIMARY KEY,              -- e.g. PLACES_CSMOKING
    IndicatorName   VARCHAR(200) NOT NULL,
    Unit            VARCHAR(30)  NOT NULL,                 -- percent, rate per 100k, AQI ...
    RiskFactorCode  VARCHAR(20)  REFERENCES RiskFactor(RiskFactorCode),   -- what the indicator measures
    DiseaseCode     VARCHAR(10)  REFERENCES ChronicDisease(DiseaseCode),  -- or which outcome it measures
    DatasetID       BIGINT       NOT NULL REFERENCES Dataset(DatasetID),
    CONSTRAINT CK_HI_Target CHECK (RiskFactorCode IS NOT NULL OR DiseaseCode IS NOT NULL)
);

-- Curated (gold-zone) county-year facts loaded from the lake
-- IndicatorObservation: Curated county-year values of the indicators (population statistics, not individual data).
-- Stored only against County, never against a Party or Claim.
CREATE TABLE IndicatorObservation (
    IndicatorID   VARCHAR(30)  NOT NULL REFERENCES HealthIndicator(IndicatorID),
    CountyFIPS    CHAR(5)      NOT NULL REFERENCES County(CountyFIPS),
    DataYear      SMALLINT     NOT NULL,
    Value         NUMERIC(12,4) NOT NULL,                                     -- value as published (percent 0-100, dollars, AQI)
    LowCI         NUMERIC(12,4),                                              -- 95 % confidence interval, when the source gives one
    HighCI        NUMERIC(12,4),
    DatasetID     BIGINT       NOT NULL REFERENCES Dataset(DatasetID),       -- lineage of each value
    PRIMARY KEY (IndicatorID, CountyFIPS, DataYear)                           -- one value per indicator, county and year
);

-- ---------------------------------------------------------------------
-- Products and contracts
-- ---------------------------------------------------------------------
-- Product: Insurance plan or rider. A rider must point to its base plan (CK_Prod_Rider).
CREATE TABLE Product (
    ProductID       BIGINT        PRIMARY KEY,
    LineOfBusiness  VARCHAR(10)   NOT NULL CHECK (LineOfBusiness IN ('Life','AH','Flex')),
    ProductType     VARCHAR(10)   NOT NULL CHECK (ProductType IN ('Plan','Rider')),
    BaseProductID   BIGINT        REFERENCES Product(ProductID),
    PlanCode        VARCHAR(20)   NOT NULL UNIQUE,
    ProductName     VARCHAR(100),
    BaseAnnualRate  NUMERIC(12,2),
    EffectiveDate   DATE,
    CONSTRAINT CK_Prod_Rider CHECK ((ProductType = 'Rider') = (BaseProductID IS NOT NULL))
);

-- Contract: Policy / quote. Status follows the quote > bound > in force > lapsed / terminated life cycle.
CREATE TABLE Contract (
    ContractID        BIGINT        PRIMARY KEY,
    ContractNumber    VARCHAR(30)   NOT NULL UNIQUE,
    CompanyCode       VARCHAR(5)    NOT NULL CHECK (CompanyCode IN ('COL','NY')),
    ProductID         BIGINT        NOT NULL REFERENCES Product(ProductID),
    AccountID         BIGINT        REFERENCES Account(AccountID),
    BillingAccountID  BIGINT        NOT NULL REFERENCES BillingAccount(BillingAccountID),
    -- N3: ContractType removed (it equals Product.LineOfBusiness of the base plan)
    Status            VARCHAR(20)   NOT NULL CHECK (Status IN ('Quoted','Bound','InForce','Lapsed','Terminated')),
    StatusDate        DATE,
    QuoteDate         DATE,
    IssueDate         DATE,
    PaymentMode       VARCHAR(20),
    CashValue         NUMERIC(14,2)
);

-- ContractBenefit: Coverage under a contract: base plan and riders, each with its own amount and dates.
CREATE TABLE ContractBenefit (
    BenefitID       BIGINT        PRIMARY KEY,
    ContractID      BIGINT        NOT NULL REFERENCES Contract(ContractID),
    ProductID       BIGINT        NOT NULL REFERENCES Product(ProductID),
    CoverageAmount  NUMERIC(14,2),
    EffectiveDate   DATE          NOT NULL,
    EndDate         DATE,
    CONSTRAINT CK_CB_Dates CHECK (EndDate IS NULL OR EndDate >= EffectiveDate),
    CONSTRAINT UK_CB_Contract UNIQUE (BenefitID, ContractID)        -- target of the composite FK below (O1)
);

-- ContractPremium: Annualized premium of a benefit and the agent contract that sold it (basis of commission
-- and production credit).
CREATE TABLE ContractPremium (
    PremiumID               BIGINT        PRIMARY KEY,
    BenefitID               BIGINT        NOT NULL REFERENCES ContractBenefit(BenefitID),
    SellingAgentContractID  BIGINT        NOT NULL REFERENCES AgentContract(AgentContractID),
    AnnualizedPremium       NUMERIC(12,2) NOT NULL CHECK (AnnualizedPremium >= 0),
    CommissionRate          NUMERIC(5,4),   -- N4: snapshot of the rate at sale time (time-variant fact, not a 3NF violation)
    AppSignDate             DATE          NOT NULL,
    ProcessDate             DATE
);

-- ContractParty: Roles of parties on a contract: Owner / Payer / Insured at contract level (BenefitID NULL),
-- Covered / Beneficiary at benefit level (BenefitID set).
CREATE TABLE ContractParty (
    ContractPartyID  BIGINT        PRIMARY KEY,
    ContractID       BIGINT        NOT NULL REFERENCES Contract(ContractID),
    BenefitID        BIGINT,
    PartyID          BIGINT        NOT NULL REFERENCES Party(PartyID),
    Role             VARCHAR(20)   NOT NULL CHECK (Role IN ('Owner','Payer','Insured','Covered','Beneficiary')),
    SharePercent     NUMERIC(5,2),
    StartDate        DATE,
    EndDate          DATE,
    CONSTRAINT UK_ContractParty UNIQUE (ContractID, BenefitID, PartyID, Role),
    -- O1: a benefit-level role must point to a benefit of the SAME contract (was a textual rule in Part 1)
    CONSTRAINT FK_CP_BenefitSameContract FOREIGN KEY (BenefitID, ContractID) REFERENCES ContractBenefit(BenefitID, ContractID),
    CONSTRAINT CK_ContractParty_Role CHECK (
        (BenefitID IS NULL     AND Role IN ('Owner','Payer','Insured')) OR
        (BenefitID IS NOT NULL AND Role IN ('Covered','Beneficiary')))
);

-- Invoice: Bill sent to a billing account for a period; invoice lines are derived (view v_invoice_line).
CREATE TABLE Invoice (
    InvoiceID         BIGINT        PRIMARY KEY,
    InvoiceNumber     VARCHAR(30)   NOT NULL UNIQUE,
    BillingAccountID  BIGINT        NOT NULL REFERENCES BillingAccount(BillingAccountID),
    PeriodStart       DATE          NOT NULL,
    PeriodEnd         DATE          NOT NULL,
    RunDate           DATE,
    DueDate           DATE,
    TotalAmount       NUMERIC(14,2),
    PaidDate          DATE,
    PaidAmount        NUMERIC(14,2),
    PaymentMethod     VARCHAR(20),
    Status            VARCHAR(20),
    CONSTRAINT CK_Inv_Period CHECK (PeriodEnd >= PeriodStart)
);

-- Claim: Claim against a benefit. DiseaseCode links internal claims to the same disease list as the
-- external data (H2).
CREATE TABLE Claim (
    ClaimID          BIGINT        PRIMARY KEY,
    ClaimNumber      VARCHAR(30)   NOT NULL UNIQUE,
    BenefitID        BIGINT        NOT NULL REFERENCES ContractBenefit(BenefitID),
    ClaimantPartyID  BIGINT        NOT NULL REFERENCES Party(PartyID),
    InsuredPartyID   BIGINT        NOT NULL REFERENCES Party(PartyID),
    DiseaseCode      VARCHAR(10)   REFERENCES ChronicDisease(DiseaseCode),   -- H2: diagnosis category stated on the claim form
    ClaimDate        DATE          NOT NULL,
    ClaimedAmount    NUMERIC(14,2),
    Status           VARCHAR(20),
    SettlementDate   DATE,
    SettledAmount    NUMERIC(14,2)
);

-- ---------------------------------------------------------------------
-- H3. Unstructured documents stored in the lake, referenced from the RDBMS
-- ---------------------------------------------------------------------
-- Document: Metadata of an unstructured file kept in the lake (claim form, medical record scan,
-- questionnaire ...). The file itself stays in the lake; StorageURI points to it and SHA256 proves it
-- has not changed. Each document belongs to a claim, a contract or a party (CK_Doc_Owner).
CREATE TABLE Document (
    DocumentID         BIGINT        PRIMARY KEY,
    DocumentType       VARCHAR(30)   NOT NULL CHECK (DocumentType IN ('ClaimForm','MedicalRecord','UnderwritingQuestionnaire','IDCard','Correspondence','Other')),
    StorageURI         VARCHAR(500)  NOT NULL UNIQUE,       -- blob path in the lake 'documents' container
    MimeType           VARCHAR(100)  NOT NULL,
    SHA256             CHAR(64)      NOT NULL,
    SizeBytes          BIGINT,
    CapturedAt         TIMESTAMP     NOT NULL,
    Sensitivity        VARCHAR(15)   NOT NULL CHECK (Sensitivity IN ('Public','Internal','Confidential','PHI')),   -- PHI = protected health information
    RetentionUntil     DATE,                                -- delete the file after this date (retention policy)
    ExtractedMetadata  JSONB,                               -- OCR text summary, entities, page count
    ClaimID            BIGINT        REFERENCES Claim(ClaimID),
    ContractID         BIGINT        REFERENCES Contract(ContractID),
    PartyID            BIGINT        REFERENCES Party(PartyID),
    CONSTRAINT CK_Doc_Owner CHECK (ClaimID IS NOT NULL OR ContractID IS NOT NULL OR PartyID IS NOT NULL)
);
