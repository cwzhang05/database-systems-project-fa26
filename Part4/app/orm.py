"""Object-relational mapping (SQLAlchemy 2.0) of the tables used by the application.

The first group maps tables of the Part I/II logical schema, the second group the ml schema of
Part III, the third group the tables of schema/08_workflow.sql.  Only the columns the
application needs are mapped.  Relationships are declared with lazy='raise': a query must say
which related rows it loads, so a hidden query per row (the N+1 problem) raises an error
instead of slowing the page down.
"""
import datetime as dt
from decimal import Decimal
from typing import Optional

from sqlalchemy import JSON, BigInteger, ForeignKey, Numeric, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

Json = JSON().with_variant(JSONB(), 'postgresql')
ML = {'schema': 'ml'}                      # translated to "no schema" on SQLite (see db.py)


def key(*args, **kw):
    return mapped_column(BigInteger, *args, primary_key=True, **kw)


def rel(**kw):
    return relationship(lazy='raise', **kw)


class Base(DeclarativeBase):
    pass


# ------------------------------------------------------------------ Part I / II: operational data
class ZipCode(Base):
    __tablename__ = 'zipcode'
    zip: Mapped[str] = mapped_column(String(5), primary_key=True)
    statecode: Mapped[str]
    primarycountyfips: Mapped[str]


class County(Base):
    __tablename__ = 'county'
    countyfips: Mapped[str] = mapped_column(String(5), primary_key=True)
    countyname: Mapped[str]
    statecode: Mapped[str]


class Party(Base):
    __tablename__ = 'party'
    partyid: Mapped[int] = key()
    partytype: Mapped[str]
    lastname: Mapped[Optional[str]]
    firstname: Mapped[Optional[str]]
    dob: Mapped[Optional[dt.date]]
    gender: Mapped[Optional[str]]
    ssn_tin: Mapped[str]
    tintype: Mapped[str]
    zip: Mapped[Optional[str]]


class License(Base):
    __tablename__ = 'license'
    licenseid: Mapped[int] = key()
    partyid: Mapped[int] = mapped_column(ForeignKey('party.partyid'))
    licensestate: Mapped[str]
    licensenumber: Mapped[str]
    lineofbusiness: Mapped[str]


class WritingNumber(Base):
    __tablename__ = 'writingnumber'
    writingnumberid: Mapped[int] = key()
    licenseid: Mapped[int] = mapped_column(ForeignKey('license.licenseid'))
    companycode: Mapped[str]
    writingnumber: Mapped[str]
    status: Mapped[Optional[str]]


class AgentContract(Base):
    __tablename__ = 'agentcontract'
    agentcontractid: Mapped[int] = key()
    sitcode: Mapped[str]
    writingnumberid: Mapped[int] = mapped_column(ForeignKey('writingnumber.writingnumberid'))
    contracttype: Mapped[str]
    level: Mapped[str]
    commissionrate: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 4))
    startdate: Mapped[dt.date]


class Product(Base):
    __tablename__ = 'product'
    productid: Mapped[int] = key()
    lineofbusiness: Mapped[str]
    producttype: Mapped[str]
    baseproductid: Mapped[Optional[int]] = mapped_column(ForeignKey('product.productid'))
    plancode: Mapped[str]
    productname: Mapped[Optional[str]]
    baseannualrate: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 2))
    effectivedate: Mapped[Optional[dt.date]]
    riders: Mapped[list['Product']] = rel(order_by='Product.plancode')
    rates: Mapped[list['ProductRate']] = rel(back_populates='product', order_by='ProductRate.rateid.desc()')


class BillingAccount(Base):
    __tablename__ = 'billingaccount'
    billingaccountid: Mapped[int] = key()
    billingname: Mapped[str]
    billingaddress: Mapped[str]
    zip: Mapped[str]
    onlinebillingflag: Mapped[bool]
    activitystatus: Mapped[Optional[str]]
    invoices: Mapped[list['Invoice']] = rel(back_populates='account', order_by='Invoice.invoiceid')


class Contract(Base):
    __tablename__ = 'contract'
    contractid: Mapped[int] = key()
    contractnumber: Mapped[str]
    companycode: Mapped[str]
    productid: Mapped[int] = mapped_column(ForeignKey('product.productid'))
    billingaccountid: Mapped[int] = mapped_column(ForeignKey('billingaccount.billingaccountid'))
    status: Mapped[str]
    statusdate: Mapped[Optional[dt.date]]
    quotedate: Mapped[Optional[dt.date]]
    issuedate: Mapped[Optional[dt.date]]
    paymentmode: Mapped[Optional[str]]
    product: Mapped[Product] = rel()
    billing: Mapped[BillingAccount] = rel()
    application: Mapped['QuoteApplication'] = rel(back_populates='contract')
    benefits: Mapped[list['ContractBenefit']] = rel(back_populates='contract', order_by='ContractBenefit.benefitid')
    parties: Mapped[list['ContractParty']] = rel(back_populates='contract')
    documents: Mapped[list['Document']] = rel(back_populates='contract', order_by='Document.documentid.desc()')
    scores: Mapped[list['UnderwritingScore']] = rel(back_populates='contract', order_by='UnderwritingScore.scoreid.desc()')
    decision: Mapped[Optional['UnderwritingDecision']] = rel(back_populates='contract')
    outcome: Mapped[Optional['PolicyOutcome']] = rel(back_populates='contract')
    events: Mapped[list['WorkflowEvent']] = rel(back_populates='contract', order_by='WorkflowEvent.eventid.desc()')


class ContractBenefit(Base):
    __tablename__ = 'contractbenefit'
    benefitid: Mapped[int] = key()
    contractid: Mapped[int] = mapped_column(ForeignKey('contract.contractid'))
    productid: Mapped[int] = mapped_column(ForeignKey('product.productid'))
    coverageamount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    effectivedate: Mapped[dt.date]
    contract: Mapped[Contract] = rel(back_populates='benefits')
    product: Mapped[Product] = rel()
    line: Mapped['QuoteLine'] = rel(back_populates='benefit')
    premium: Mapped[Optional['ContractPremium']] = rel(back_populates='benefit')


class ContractPremium(Base):
    __tablename__ = 'contractpremium'
    premiumid: Mapped[int] = key()
    benefitid: Mapped[int] = mapped_column(ForeignKey('contractbenefit.benefitid'))
    sellingagentcontractid: Mapped[int] = mapped_column(ForeignKey('agentcontract.agentcontractid'))
    annualizedpremium: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    commissionrate: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 4))
    appsigndate: Mapped[dt.date]
    processdate: Mapped[Optional[dt.date]]
    benefit: Mapped[ContractBenefit] = rel(back_populates='premium')


class ContractParty(Base):
    __tablename__ = 'contractparty'
    contractpartyid: Mapped[int] = key()
    contractid: Mapped[int] = mapped_column(ForeignKey('contract.contractid'))
    partyid: Mapped[int] = mapped_column(ForeignKey('party.partyid'))
    role: Mapped[str]
    startdate: Mapped[Optional[dt.date]]
    contract: Mapped[Contract] = rel(back_populates='parties')
    party: Mapped[Party] = rel()


class Invoice(Base):
    __tablename__ = 'invoice'
    invoiceid: Mapped[int] = key()
    invoicenumber: Mapped[str]
    billingaccountid: Mapped[int] = mapped_column(ForeignKey('billingaccount.billingaccountid'))
    periodstart: Mapped[dt.date]
    periodend: Mapped[dt.date]
    rundate: Mapped[Optional[dt.date]]
    duedate: Mapped[Optional[dt.date]]
    totalamount: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 2))
    paiddate: Mapped[Optional[dt.date]]
    paidamount: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 2))
    paymentmethod: Mapped[Optional[str]]
    status: Mapped[Optional[str]]
    account: Mapped[BillingAccount] = rel(back_populates='invoices')


class Document(Base):
    __tablename__ = 'document'
    documentid: Mapped[int] = key()
    documenttype: Mapped[str]
    storageuri: Mapped[str]
    mimetype: Mapped[str]
    sha256: Mapped[str]
    sizebytes: Mapped[Optional[int]] = mapped_column(BigInteger)
    capturedat: Mapped[dt.datetime]
    sensitivity: Mapped[str]
    retentionuntil: Mapped[Optional[dt.date]]
    extractedmetadata: Mapped[Optional[dict]] = mapped_column(Json)
    contractid: Mapped[Optional[int]] = mapped_column(ForeignKey('contract.contractid'))
    contract: Mapped[Optional[Contract]] = rel(back_populates='documents')


class Claim(Base):
    """Partitioned by year in PostgreSQL, therefore the composite primary key."""
    __tablename__ = 'claim'
    claimid: Mapped[int] = key(autoincrement=True)
    claimdate: Mapped[dt.date] = mapped_column(primary_key=True)
    claimnumber: Mapped[str]
    benefitid: Mapped[int] = mapped_column(ForeignKey('contractbenefit.benefitid'))
    claimantpartyid: Mapped[int] = mapped_column(ForeignKey('party.partyid'))
    insuredpartyid: Mapped[int] = mapped_column(ForeignKey('party.partyid'))
    status: Mapped[Optional[str]]


class CountyProfile(Base):
    """mv_county_risk_profile: the materialized pivot of IndicatorObservation (Part III)."""
    __tablename__ = 'mv_county_risk_profile'
    countyfips: Mapped[str] = mapped_column(String(5), primary_key=True)
    countyname: Mapped[str]
    statecode: Mapped[str]
    diabetes_pct: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 4))
    obesity_pct: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 4))
    smoking_pct: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 4))
    predicted_diabetes: Mapped[Optional[Decimal]] = mapped_column(Numeric(6, 2))
    segment_label: Mapped[Optional[str]]
    risk_tier: Mapped[Optional[str]]


# ------------------------------------------------------------------ Part III: ml schema
class ModelRegistry(Base):
    __tablename__ = 'model_registry'
    __table_args__ = ML
    modelversion: Mapped[str] = mapped_column(String(40), primary_key=True)
    modelname: Mapped[str]
    algorithm: Mapped[str]
    datasource: Mapped[str]
    trainedon: Mapped[dt.date]
    trainrows: Mapped[int]
    metricname: Mapped[Optional[str]]
    metricvalue: Mapped[Optional[Decimal]] = mapped_column(Numeric(8, 4))
    artefacturi: Mapped[Optional[str]]
    approvedby: Mapped[Optional[str]]


class CountyRiskScore(Base):
    __tablename__ = 'county_risk_score'
    __table_args__ = ML
    countyfips: Mapped[str] = mapped_column(String(5), primary_key=True)
    modelversion: Mapped[str] = mapped_column(String(40), primary_key=True)
    predicted_diabetes: Mapped[Decimal] = mapped_column(Numeric(6, 2))
    risk_tier: Mapped[str]


# ------------------------------------------------------------------ workflow and model tables (script 08)
class QuoteApplication(Base):
    __tablename__ = 'quoteapplication'
    contractid: Mapped[int] = mapped_column(ForeignKey('contract.contractid'), primary_key=True, autoincrement=False)
    insuredage: Mapped[int]
    countyfips: Mapped[str] = mapped_column(ForeignKey('county.countyfips'))
    accounttype: Mapped[str]
    currentdocumentid: Mapped[Optional[int]] = mapped_column(ForeignKey('document.documentid'))
    currentscore: Mapped[Optional[Decimal]] = mapped_column(Numeric(7, 6))
    currentmodel: Mapped[Optional[str]]
    reviewflag: Mapped[Optional[bool]]
    contract: Mapped[Contract] = rel(back_populates='application')
    document: Mapped[Optional[Document]] = rel()
    county: Mapped[County] = rel()


class QuoteLine(Base):
    __tablename__ = 'quoteline'
    benefitid: Mapped[int] = mapped_column(ForeignKey('contractbenefit.benefitid'), primary_key=True, autoincrement=False)
    quotedrate: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    indicativepremium: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    benefit: Mapped[ContractBenefit] = rel(back_populates='line')


class UnderwritingDecision(Base):
    __tablename__ = 'underwritingdecision'
    contractid: Mapped[int] = mapped_column(ForeignKey('contract.contractid'), primary_key=True, autoincrement=False)
    decision: Mapped[str]
    ratingclass: Mapped[Optional[str]]
    ratingfactor: Mapped[Optional[Decimal]] = mapped_column(Numeric(4, 2))
    reason: Mapped[str]
    scoreid: Mapped[Optional[int]] = mapped_column(BigInteger)
    decidedby: Mapped[str]
    decidedat: Mapped[dt.datetime]
    contract: Mapped[Contract] = rel(back_populates='decision')


class ProductRate(Base):
    __tablename__ = 'productrate'
    rateid: Mapped[int] = key()
    productid: Mapped[int] = mapped_column(ForeignKey('product.productid'))
    baseannualrate: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    effectivedate: Mapped[dt.date]
    reason: Mapped[str]
    changedby: Mapped[str]
    product: Mapped[Product] = rel(back_populates='rates')


class PolicyOutcome(Base):
    __tablename__ = 'policyoutcome'
    contractid: Mapped[int] = mapped_column(ForeignKey('contract.contractid'), primary_key=True, autoincrement=False)
    claimoccurred: Mapped[bool]
    observedon: Mapped[dt.date]
    contract: Mapped[Contract] = rel(back_populates='outcome')


class WorkflowEvent(Base):
    __tablename__ = 'workflowevent'
    eventid: Mapped[int] = key()
    contractid: Mapped[Optional[int]] = mapped_column(ForeignKey('contract.contractid'))
    event: Mapped[str]
    actor: Mapped[str]
    detail: Mapped[str]
    occurredat: Mapped[dt.datetime]
    contract: Mapped[Optional[Contract]] = rel(back_populates='events')


class UnderwritingModel(Base):
    """Parameters and state of a version of the text model; one version is ACTIVE."""
    __tablename__ = 'underwriting_model'
    __table_args__ = ML
    modelversion: Mapped[str] = mapped_column(ForeignKey('ml.model_registry.modelversion'), primary_key=True)
    parentversion: Mapped[Optional[str]]
    state: Mapped[str]
    reviewcutoff: Mapped[Decimal] = mapped_column(Numeric(7, 6))
    parameters: Mapped[dict] = mapped_column(Json, deferred=True)       # large; loaded only for scoring
    metrics: Mapped[dict] = mapped_column(Json)
    createdat: Mapped[dt.datetime]
    registry: Mapped[ModelRegistry] = rel()


class UnderwritingScore(Base):
    __tablename__ = 'underwriting_score'
    __table_args__ = ML
    scoreid: Mapped[int] = key()
    contractid: Mapped[int] = mapped_column(ForeignKey('contract.contractid'))
    documentid: Mapped[int] = mapped_column(ForeignKey('document.documentid'))
    modelversion: Mapped[str] = mapped_column(ForeignKey('ml.underwriting_model.modelversion'))
    riskscore: Mapped[Decimal] = mapped_column(Numeric(7, 6))
    reviewflag: Mapped[bool]
    scoredat: Mapped[dt.datetime]
    contract: Mapped[Contract] = rel(back_populates='scores')


class TrainingRun(Base):
    __tablename__ = 'training_run'
    __table_args__ = ML
    runid: Mapped[int] = key()
    sourcehash: Mapped[str]
    corpushash: Mapped[str]
    outcomes: Mapped[int]
    result: Mapped[str]
    modelversion: Mapped[Optional[str]]
    detail: Mapped[str] = mapped_column(Text)
    finishedat: Mapped[dt.datetime]
