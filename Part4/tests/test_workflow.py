"""Business rules of the quote-to-policy workflow."""
import datetime as dt
from decimal import Decimal

import pytest
from sqlalchemy import func, select

import config
import db
import documents
import orm
import services
from conftest import HEALTHY, SEVERE
from errors import WorkflowError


def count(cls):
    with db.transaction(write=False) as s:
        return s.scalar(select(func.count()).select_from(cls))


def test_quote_writes_all_tables(quote):
    cid = quote()
    c, county = services.detail(cid)
    assert c.status == 'Quoted' and [p.role for p in c.parties] and len(c.parties) == 3
    assert c.benefits[0].line.indicativepremium == Decimal('1000.00') and c.benefits[0].premium is None
    assert len(c.scores) == 1 and c.application.currentscore == c.scores[0].riskscore and c.application.reviewflag
    assert county.countyfips == c.application.countyfips == '47089'


def test_riders_add_benefits_and_premium(quote, form):
    plan = next(p for p in services.plans() if p.plancode == 'CI-100')
    c, _ = services.detail(quote(riders=[str(r.productid) for r in plan.riders]))
    assert len(c.benefits) == 3 and sum(b.line.indicativepremium for b in c.benefits) == Decimal('1275.00')
    other = next(p for p in services.plans() if p.plancode == 'TL-20')
    with pytest.raises(WorkflowError, match='rider'):
        quote(riders=[str(other.riders[0].productid)])


@pytest.mark.parametrize('field,value', [('zip', '00000'), ('coverage', '1'), ('coverage', 'x'), ('dob', '2020-01-01'),
                                         ('gender', 'X'), ('payment', 'Weekly'), ('first', ''), ('product', '999999')])
def test_invalid_input_changes_nothing(quote, field, value):
    before = [count(t) for t in (orm.Party, orm.Contract, orm.Document, orm.WorkflowEvent)]
    with pytest.raises(WorkflowError):
        quote(**{field: value})
    assert before == [count(t) for t in (orm.Party, orm.Contract, orm.Document, orm.WorkflowEvent)]


def test_failure_after_file_was_stored_leaves_no_file(quote, monkeypatch):
    files = lambda: sorted(p.name for p in config.DOCUMENTS.rglob('*') if p.is_file())
    before, contracts = files(), count(orm.Contract)
    monkeypatch.setattr(services, 'score_contracts', lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        quote(b'Unique text for the rollback test of the document zone.')
    assert files() == before and count(orm.Contract) == contracts


def test_new_document_keeps_history(quote):
    cid = quote()
    services.upload_document(cid, HEALTHY, 'update.txt')
    c, _ = services.detail(cid)
    assert len(c.documents) == len(c.scores) == 2
    assert c.application.currentscore == c.scores[0].riskscore < c.scores[1].riskscore and not c.application.reviewflag
    with pytest.raises(WorkflowError, match='already uploaded'):
        services.upload_document(cid, HEALTHY, 'again.txt')


def test_changed_file_is_detected(quote):
    cid = quote()
    c, _ = services.detail(cid)
    documents.path_of(c.documents[0].storageuri).write_bytes(b'changed')
    with pytest.raises(WorkflowError, match='SHA-256'), db.transaction(write=False) as s:
        services.features(s, [cid])


def test_approve_pay_issue(quote):
    cid = quote()
    services.approve(cid, 'Substandard 1', 'Controlled diabetes, loading applied')
    c, _ = services.detail(cid)
    assert c.status == 'Bound' and c.benefits[0].premium.annualizedpremium == Decimal('1250.00')
    assert c.decision.scoreid == c.scores[0].scoreid and c.billing.invoices[0].totalamount == Decimal('312.50')
    services.pay_and_issue(cid)
    c, _ = services.detail(cid)
    assert c.status == 'InForce' and c.issuedate == dt.date.today() and c.billing.invoices[0].status == 'Paid'
    assert c.documents[0].retentionuntil is None


def test_decline(quote):
    cid = quote()
    with pytest.raises(WorkflowError, match='reason'):
        services.decline(cid, ' ')
    services.decline(cid, 'Risk outside the guidelines')
    c, _ = services.detail(cid)
    assert c.status == 'Terminated' and c.issuedate is None and c.decision.decision == 'Declined' and not c.billing.invoices


def test_illegal_transitions(quote):
    cid = quote()
    for step in (lambda: services.pay_and_issue(cid), lambda: services.record_outcome(cid, True), lambda: services.approve(cid, 'Free', 'invalid class')):
        with pytest.raises(WorkflowError):
            step()
    services.approve(cid, 'Standard', 'Standard terms')
    for step in (lambda: services.decline(cid, 'too late'), lambda: services.approve(cid, 'Standard', 'twice'), lambda: services.upload_document(cid, HEALTHY, 'x')):
        with pytest.raises(WorkflowError):
            step()


def test_work_list_order(quote):
    low, high = quote(HEALTHY), quote()
    done = quote()
    services.decline(done, 'Not in the work list any more')
    q = services.work_list(1000)
    ids, flags = [c.contractid for c in q], [c.application.reviewflag for c in q]
    assert ids.index(high) < ids.index(low) and done not in ids and flags == sorted(flags, reverse=True)


def test_rate_change_does_not_alter_quotes(quote):
    first = quote()
    pid = next(p.productid for p in services.plans() if p.plancode == 'CI-100')
    services.change_rate(pid, '22.50', 'Annual rate review', 'actuary')
    second = quote()
    premium = lambda cid: services.detail(cid)[0].benefits[0].line.indicativepremium
    assert premium(first) == Decimal('1000.00') and premium(second) == Decimal('1125.00')
    services.change_rate(pid, '20.00', 'Reset after the test', 'actuary')
    with pytest.raises(WorkflowError):
        services.change_rate(pid, '-1', 'Negative rate', 'actuary')


def test_only_products_with_a_confirmed_rate_are_offered(quote):
    assert all(p.rates for p in services.catalog()) and all(p.plancode != 'AH-CRIT-01' for p in services.plans())
    if not db.is_postgres():
        with pytest.raises(WorkflowError, match='Unknown plan'):
            quote(product='1')


def test_new_plan_can_be_quoted(quote):
    code = f'HI-{count(orm.Product)}'
    pid = services.add_plan(code, 'Hospital Income', 'AH', '8.00', 'actuary')
    assert services.detail(quote(product=str(pid)))[0].benefits[0].line.indicativepremium == Decimal('400.00')


@pytest.mark.skipif(not db.is_postgres(), reason='SQLite has no roles')
def test_database_roles_are_enforced(quote):
    from sqlalchemy import text
    from sqlalchemy.exc import ProgrammingError
    quote()
    for role, sql in (('app_policy', 'UPDATE product SET baseannualrate = 1'), ('app_policy', "UPDATE ml.underwriting_model SET state = 'RETIRED'"),
                      ('app_policy', 'DELETE FROM contract'), ('app_policy', 'UPDATE ml.underwriting_score SET riskscore = 0'),
                      ('app_catalog', 'SELECT * FROM party'), ('data_engineer', "UPDATE contract SET status = 'InForce'"),
                      ('data_engineer', 'DELETE FROM workflowevent')):
        with pytest.raises(ProgrammingError, match='permission denied'), db.transaction(role) as s:
            s.execute(text(sql))
