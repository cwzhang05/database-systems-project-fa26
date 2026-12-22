"""Workflow services: every function is one business operation and one database transaction."""
import datetime as dt
import secrets
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.orm import contains_eager, joinedload, load_only, selectinload

import db
import documents
import model
import orm
from db import transaction, utcnow
from errors import WorkflowError
from orm import Contract, Product, QuoteApplication

# rating classes of Part III (Section 4.4): the underwriter chooses, the model does not
RATING = {'Preferred': '0.90', 'Standard': '1.00', 'Substandard 1': '1.25', 'Substandard 2': '1.50', 'Substandard 3': '2.00'}
MONTHS = {'Monthly': 1, 'Quarterly': 3, 'Annual': 12}
RETENTION_MONTHS = 13                      # quotes that do not become policies (Part III, Section 4.2)
POLICY, CATALOG, PIPELINE = 'app_policy', 'app_catalog', 'data_engineer'      # database roles


def money(x):
    return Decimal(x).quantize(Decimal('0.01'), ROUND_HALF_UP)


def add_months(d, k):
    y, m = divmod(d.year * 12 + d.month - 1 + k, 12)
    for day in (d.day, 30, 29, 28):
        try:
            return dt.date(y, m + 1, day)
        except ValueError:
            pass


def age_on(dob, day):
    return day.year - dob.year - ((day.month, day.day) < (dob.month, dob.day))


def log(s, contractid, event, actor, detail):
    s.add(orm.WorkflowEvent(contractid=contractid, event=event, actor=actor, detail=detail[:600], occurredat=utcnow()))


def reason_of(text):
    text = (text or '').strip()
    if not 5 <= len(text) <= 500:
        raise WorkflowError('A reason of 5 to 500 characters is required.')
    return text


# ------------------------------------------------------------------ catalog (UC-01, UC-09)
# Only products with a rate history are offered: their rate is confirmed as "per 1,000 of coverage".
# The demo product of the Part II SQLite file has a yearly amount in the same column.
QUOTABLE = Product.rates.any()


def plans():
    """Plans with their riders: two statements, whatever the size of the catalog."""
    with transaction(POLICY, write=False) as s:
        return s.scalars(select(Product).where(Product.producttype == 'Plan', QUOTABLE)
                         .order_by(Product.plancode).options(selectinload(Product.riders))).all()


def catalog():
    with transaction(CATALOG, write=False) as s:
        return s.scalars(select(Product).where(QUOTABLE).order_by(Product.plancode)
                         .options(selectinload(Product.rates))).all()


def parse_rate(text):
    try:
        rate = money(text)
    except InvalidOperation:
        raise WorkflowError('The rate is not a number.') from None
    if not Decimal('0.10') <= rate <= Decimal('500'):
        raise WorkflowError('The rate must be between 0.10 and 500 per 1,000 of coverage.')
    return rate


def change_rate(productid, rate, reason, actor):
    rate, reason = parse_rate(rate), reason_of(reason)
    with transaction(CATALOG) as s:
        p = s.scalar(select(Product).where(Product.productid == productid, QUOTABLE).with_for_update())
        if p is None:
            raise WorkflowError('Unknown product.')
        old, p.baseannualrate, p.effectivedate = p.baseannualrate, rate, dt.date.today()
        s.add(orm.ProductRate(productid=productid, baseannualrate=rate, effectivedate=p.effectivedate, reason=reason, changedby=actor))
        log(s, None, 'RATE_CHANGED', actor, f'{p.plancode}: {old} -> {rate} per 1,000. {reason}')


def add_plan(code, name, lob, rate, actor):
    code, name, rate = code.strip().upper(), name.strip(), parse_rate(rate)
    if not (2 <= len(code) <= 20 and 3 <= len(name) <= 100 and lob in db.AGENTS):
        raise WorkflowError('Plan code, name or line of business is not valid.')
    with transaction(CATALOG) as s:
        if s.scalar(select(Product.productid).where(Product.plancode == code)):
            raise WorkflowError(f'Plan code {code} already exists.')
        p = Product(lineofbusiness=lob, producttype='Plan', plancode=code, productname=name, baseannualrate=rate, effectivedate=dt.date.today())
        s.add(p)
        s.flush()
        s.add(orm.ProductRate(productid=p.productid, baseannualrate=rate, effectivedate=p.effectivedate, reason='New plan', changedby=actor))
        log(s, None, 'PLAN_ADDED', actor, f'{code} {name}: {rate} per 1,000')
        return p.productid


# ------------------------------------------------------------------ quote (UC-01, UC-02, UC-03)
def create_quote(form, data, filename, actor='customer'):
    """Application, indicative premium, document and first score are committed together."""
    today = dt.date.today()
    try:
        dob, coverage, plan_id = dt.date.fromisoformat(form['dob']), money(form['coverage']), int(form['product'])
        rider_ids = {int(x) for x in form.get('riders', [])}
    except (KeyError, ValueError, InvalidOperation):
        raise WorkflowError('Date of birth, coverage or product is not valid.') from None
    first, last = form.get('first', '').strip(), form.get('last', '').strip()
    if not (0 < len(first) <= 50 and 0 < len(last) <= 50):
        raise WorkflowError('First and last name are required.')
    age = age_on(dob, today)
    if not 18 <= age <= 79:
        raise WorkflowError('The insured must be between 18 and 79 years old.')
    if not Decimal(5000) <= coverage <= Decimal(500000):
        raise WorkflowError('Coverage must be between 5,000 and 500,000.')
    if form.get('gender') not in ('F', 'M') or form.get('payment') not in MONTHS:
        raise WorkflowError('Gender or payment mode is not valid.')
    doc, stored = documents.Extracted(data, filename), []
    try:
        with transaction(POLICY) as s:
            z = s.get(orm.ZipCode, form.get('zip', '').strip())
            if z is None:
                raise WorkflowError('Unknown ZIP code.')
            plan = s.scalar(select(Product).where(Product.productid == plan_id, Product.producttype == 'Plan', QUOTABLE)
                            .options(selectinload(Product.riders)))
            if plan is None:
                raise WorkflowError('Unknown plan.')
            riders = [r for r in plan.riders if r.productid in rider_ids]
            if len(riders) != len(rider_ids):
                raise WorkflowError('A rider does not belong to the selected plan.')
            token = secrets.token_hex(4).upper()
            person = orm.Party(partytype='Person', lastname=last, firstname=first, dob=dob, gender=form['gender'],
                               ssn_tin=f'SYN-{token}', tintype='SSN', zip=z.zip)
            billing = orm.BillingAccount(billingname=f'{first} {last}', billingaddress='(synthetic)', zip=z.zip,
                                         onlinebillingflag=True, activitystatus='Active')
            s.add_all([person, billing])
            s.flush()
            c = Contract(contractnumber=f'Q{today:%y%m}-{token}', companycode='NY' if z.statecode == 'NY' else 'COL',
                         productid=plan.productid, billingaccountid=billing.billingaccountid, status='Quoted',
                         statusdate=today, quotedate=today, paymentmode=form['payment'])
            c.parties = [orm.ContractParty(partyid=person.partyid, role=r, startdate=today) for r in ('Owner', 'Payer', 'Insured')]
            c.benefits = [orm.ContractBenefit(productid=p.productid, coverageamount=coverage, effectivedate=today,
                                              line=orm.QuoteLine(quotedrate=p.baseannualrate,
                                                                 indicativepremium=money(p.baseannualrate * coverage / 1000)))
                          for p in [plan, *riders]]
            c.application = QuoteApplication(insuredage=age, countyfips=z.primarycountyfips, accounttype='Individual')
            s.add(c)
            s.flush()
            total = sum(b.line.indicativepremium for b in c.benefits)
            log(s, c.contractid, 'QUOTE_CREATED', actor, f'{plan.plancode} with {len(riders)} rider(s); indicative annual premium {total}')
            _attach(s, c, doc, stored, actor)
            return c.contractid
    except BaseException:
        for uri in stored:                 # the row was rolled back, so the file must not stay
            documents.delete(uri)
        raise


def upload_document(contractid, data, filename, actor='customer'):
    doc, stored = documents.Extracted(data, filename), []
    try:
        with transaction(POLICY) as s:
            c = _locked(s, contractid, 'Quoted', 'Documents can be added only while the contract is a quote.')
            _attach(s, c, doc, stored, actor)
    except BaseException:
        for uri in stored:
            documents.delete(uri)
        raise


def _attach(s, c, doc, stored, actor):
    if s.scalar(select(orm.Document.documentid).where(orm.Document.sha256 == doc.sha256, orm.Document.contractid == c.contractid)):
        raise WorkflowError('This document was already uploaded for the contract.')
    uri = documents.store(c.contractnumber, doc)
    stored.append(uri)
    d = orm.Document(documenttype='UnderwritingQuestionnaire', storageuri=uri, mimetype=doc.mime, sha256=doc.sha256,
                     sizebytes=len(doc.data), capturedat=utcnow(), sensitivity='PHI', contractid=c.contractid,
                     retentionuntil=add_months(dt.date.today(), RETENTION_MONTHS),
                     extractedmetadata={'page_count': doc.pages, 'ocr_confidence': doc.confidence,
                                        'characters': len(doc.text), 'file_name': doc.filename})
    s.add(d)
    s.flush()
    s.get(QuoteApplication, c.contractid).currentdocumentid = d.documentid
    s.flush()
    log(s, c.contractid, 'DOCUMENT_STORED', actor, f'{doc.filename}: {doc.pages} page(s), SHA-256 {doc.sha256[:12]}...')
    score_contracts(s, [c.contractid])


def _locked(s, contractid, status, message):
    """Read the contract with a row lock, so two users cannot decide the same quote."""
    c = s.scalar(select(Contract).join(Contract.application).where(Contract.contractid == contractid)
                 .with_for_update(of=Contract))
    if c is None:
        raise WorkflowError('Unknown contract.')
    if c.status != status:
        raise WorkflowError(message)
    return c


# ------------------------------------------------------------------ scoring (UC-06)
def features(s, contractids, skip_missing=False):
    """Model input of several contracts with one statement; text is read from the document zone.
    The pipeline passes skip_missing: a file that is not in this zone must not stop the whole run."""
    A, C, P, D, B, L, R, Pa, CP = (QuoteApplication, Contract, Product, orm.Document, orm.ContractBenefit, orm.QuoteLine,
                                   orm.CountyRiskScore, orm.Party, orm.ContractParty)
    sums = (select(B.contractid, func.count().label('n'), func.max(B.coverageamount).label('coverage'),
                   func.sum(L.indicativepremium).label('premium'))
            .join(L, L.benefitid == B.benefitid).where(B.contractid.in_(contractids)).group_by(B.contractid).subquery())
    q = (select(A.contractid, A.insuredage, A.accounttype, C.paymentmode, P.lineofbusiness, Pa.gender, sums.c.n, sums.c.coverage,
                sums.c.premium, R.predicted_diabetes, R.risk_tier, D)
         .join(C, C.contractid == A.contractid).join(P, P.productid == C.productid)
         .join(D, D.documentid == A.currentdocumentid).join(sums, sums.c.contractid == A.contractid)
         .join(CP, (CP.contractid == A.contractid) & (CP.role == 'Insured')).join(Pa, Pa.partyid == CP.partyid)
         .outerjoin(R, (R.countyfips == A.countyfips) & (R.modelversion == db.COUNTY_MODEL)))
    out = []
    for r in s.execute(q):
        d, meta = r.Document, r.Document.extractedmetadata
        try:
            words = documents.read_text(d)
        except FileNotFoundError:
            if skip_missing:
                continue
            raise WorkflowError(f'The file of document {d.documentid} is not in the document zone.') from None
        out.append((r.contractid, d.documentid, {
            'InsuredAge': r.insuredage, 'BenefitCount': r.n, 'CoverageAmount': float(r.coverage), 'AnnualPremium': float(r.premium),
            'CountyPredictedDiabetes': None if r.predicted_diabetes is None else float(r.predicted_diabetes),
            'CountyRiskTier': r.risk_tier or 'Unknown', 'Gender': r.gender, 'LineOfBusiness': r.lineofbusiness,
            'AccountType': r.accounttype, 'PaymentMode': r.paymentmode, 'PageCount': meta['page_count'],
            'OCRConfidence': meta['ocr_confidence'], 'ExtractedText': words}))
    return out


def active_model(s):
    m = s.scalar(select(orm.UnderwritingModel).where(orm.UnderwritingModel.state == 'ACTIVE')
                 .options(load_only(orm.UnderwritingModel.modelversion, orm.UnderwritingModel.reviewcutoff,
                                    orm.UnderwritingModel.parameters)))
    if m is None:
        raise WorkflowError('No model is active. Start the application once to register the baseline model.')
    return m


def score_contracts(s, contractids, m=None, skip_missing=False):
    """Append one score per contract and copy it to the application row (same transaction)."""
    if not contractids:
        return 0
    m = m or active_model(s)
    rows = features(s, contractids, skip_missing)
    if not rows:
        return 0
    known = {(x.contractid, x.documentid): x for x in s.scalars(select(orm.UnderwritingScore).where(
        orm.UnderwritingScore.contractid.in_(contractids), orm.UnderwritingScore.modelversion == m.modelversion))}
    apps = {a.contractid: a for a in s.scalars(select(QuoteApplication).where(QuoteApplication.contractid.in_(contractids)))}
    for (cid, did, _), p in zip(rows, model.predict([r[2] for r in rows], m.parameters)):
        score = known.get((cid, did))
        if score is None:
            risk = Decimal(str(round(float(p), 6)))
            score = orm.UnderwritingScore(contractid=cid, documentid=did, modelversion=m.modelversion, riskscore=risk,
                                          reviewflag=risk >= m.reviewcutoff, scoredat=utcnow())
            s.add(score)
            log(s, cid, 'SCORED', 'scoring service', f'{m.modelversion}: {risk:.2%}, ' + ('priority review' if score.reviewflag else 'standard review'))
        a = apps[cid]
        a.currentscore, a.currentmodel, a.reviewflag = score.riskscore, m.modelversion, score.reviewflag
    return len(rows)


# ------------------------------------------------------------------ work list and detail page (UC-05, UC-06)
def work_list_query(limit=50, offset=0):
    """Open quotes: priority reviews first, then the oldest.  One statement, only the columns shown."""
    return (select(Contract).join(Contract.application).join(Contract.product).where(Contract.status == 'Quoted')
            .order_by(QuoteApplication.reviewflag.desc(), Contract.quotedate, Contract.contractid).limit(limit).offset(offset)
            .options(load_only(Contract.contractnumber, Contract.quotedate, Contract.status),
                     contains_eager(Contract.application).load_only(QuoteApplication.currentscore, QuoteApplication.reviewflag,
                                                                    QuoteApplication.insuredage, QuoteApplication.currentmodel),
                     contains_eager(Contract.product).load_only(Product.productname, Product.plancode)))


def work_list(limit=50, offset=0):
    with transaction(POLICY, write=False) as s:
        return s.scalars(work_list_query(limit, offset)).all()


def policies(limit=50):
    """Contracts that are decided: bound, in force or terminated."""
    with transaction(POLICY, write=False) as s:
        return s.scalars(select(Contract).join(Contract.application).where(Contract.status != 'Quoted')
                         .order_by(Contract.contractid.desc()).limit(limit)
                         .options(joinedload(Contract.product), joinedload(Contract.decision), joinedload(Contract.outcome))).all()


def detail(contractid):
    """Everything on the contract page: one statement for the 1:1 data, one per collection."""
    with transaction(POLICY, write=False) as s:
        c = s.scalar(select(Contract).where(Contract.contractid == contractid).options(
            joinedload(Contract.product), joinedload(Contract.application), joinedload(Contract.decision), joinedload(Contract.outcome),
            joinedload(Contract.billing).selectinload(orm.BillingAccount.invoices),
            selectinload(Contract.benefits).options(joinedload(orm.ContractBenefit.product), joinedload(orm.ContractBenefit.line),
                                                    joinedload(orm.ContractBenefit.premium)),
            selectinload(Contract.parties).joinedload(orm.ContractParty.party),
            selectinload(Contract.documents), selectinload(Contract.scores), selectinload(Contract.events)))
        if c is None or c.application is None:
            raise WorkflowError('Unknown contract.')
        return c, s.get(orm.CountyProfile, c.application.countyfips)


# ------------------------------------------------------------------ decision, billing, issue (UC-05, UC-07, UC-08)
def approve(contractid, ratingclass, reason, actor='underwriter'):
    if ratingclass not in RATING:
        raise WorkflowError('Choose a rating class.')
    reason, factor, today = reason_of(reason), Decimal(RATING[ratingclass]), dt.date.today()
    with transaction(POLICY) as s:
        c = _locked(s, contractid, 'Quoted', 'Only a quote can be approved.')
        lob = s.scalar(select(Product.lineofbusiness).where(Product.productid == c.productid))
        agent = s.scalar(select(orm.AgentContract).where(orm.AgentContract.sitcode == db.AGENTS[lob]))
        benefits = s.scalars(select(orm.ContractBenefit).where(orm.ContractBenefit.contractid == contractid)
                             .options(joinedload(orm.ContractBenefit.line))).all()
        total = Decimal(0)
        for b in benefits:
            amount = money(b.line.indicativepremium * factor)
            total += amount
            s.add(orm.ContractPremium(benefitid=b.benefitid, sellingagentcontractid=agent.agentcontractid, annualizedpremium=amount,
                                      commissionrate=agent.commissionrate, appsigndate=c.quotedate, processdate=today))
        s.add(orm.UnderwritingDecision(contractid=contractid, decision='Approved', ratingclass=ratingclass, ratingfactor=factor,
                                       reason=reason, scoreid=_latest_score(s, contractid), decidedby=actor, decidedat=utcnow()))
        months = MONTHS[c.paymentmode]
        s.add(orm.Invoice(invoicenumber=f'INV-{c.contractnumber}-01', billingaccountid=c.billingaccountid, periodstart=today,
                          periodend=add_months(today, months) - dt.timedelta(days=1), rundate=today,
                          duedate=today + dt.timedelta(days=30), totalamount=money(total * months / 12), status='Open'))
        c.status, c.statusdate = 'Bound', today
        log(s, contractid, 'APPROVED', actor, f'{ratingclass} (factor {factor}); annual premium {total}. {reason}')


def decline(contractid, reason, actor='underwriter'):
    reason = reason_of(reason)
    with transaction(POLICY) as s:
        c = _locked(s, contractid, 'Quoted', 'Only a quote can be declined.')
        s.add(orm.UnderwritingDecision(contractid=contractid, decision='Declined', reason=reason, scoreid=_latest_score(s, contractid),
                                       decidedby=actor, decidedat=utcnow()))
        c.status, c.statusdate = 'Terminated', dt.date.today()
        log(s, contractid, 'DECLINED', actor, reason)


def _latest_score(s, contractid):
    return s.scalar(select(func.max(orm.UnderwritingScore.scoreid)).where(orm.UnderwritingScore.contractid == contractid))


def pay_and_issue(contractid, actor='customer'):
    """The first payment puts the policy in force; its documents are then kept with the policy."""
    today = dt.date.today()
    with transaction(POLICY) as s:
        c = _locked(s, contractid, 'Bound', 'The first premium can be paid only after approval.')
        inv = s.scalar(select(orm.Invoice).where(orm.Invoice.billingaccountid == c.billingaccountid, orm.Invoice.status == 'Open')
                       .order_by(orm.Invoice.invoiceid).with_for_update())
        inv.status, inv.paiddate, inv.paidamount, inv.paymentmethod = 'Paid', today, inv.totalamount, 'Simulated'
        c.status, c.statusdate, c.issuedate = 'InForce', today, today
        for d in s.scalars(select(orm.Document).where(orm.Document.contractid == contractid)):
            d.retentionuntil = None
        log(s, contractid, 'ISSUED', actor, f'Invoice {inv.invoicenumber} paid ({inv.totalamount}); policy in force')


# ------------------------------------------------------------------ observed outcome = new training label (UC-10)
def record_outcome(contractid, claim, actor='data steward'):
    today = dt.date.today()
    with transaction(PIPELINE) as s:
        c = s.scalar(select(Contract).join(QuoteApplication, QuoteApplication.contractid == Contract.contractid)
                     .where(Contract.contractid == contractid))
        if c is None or c.status != 'InForce':
            raise WorkflowError('An outcome can be recorded only for a policy in force.')
        if s.get(orm.PolicyOutcome, contractid):
            raise WorkflowError('The outcome of this policy is already recorded.')
        if claim:
            benefit = s.scalar(select(func.min(orm.ContractBenefit.benefitid)).where(orm.ContractBenefit.contractid == contractid))
            insured = s.scalar(select(orm.ContractParty.partyid).where(orm.ContractParty.contractid == contractid,
                                                                       orm.ContractParty.role == 'Insured'))
            s.add(orm.Claim(claimnumber=f'CLM-{c.contractnumber}', claimdate=today, benefitid=benefit, claimantpartyid=insured,
                            insuredpartyid=insured, status='Reported'))
        s.add(orm.PolicyOutcome(contractid=contractid, claimoccurred=claim, observedon=today))
        log(s, contractid, 'OUTCOME_RECORDED', actor, 'Claim within 12 months' if claim else 'No claim within 12 months')
