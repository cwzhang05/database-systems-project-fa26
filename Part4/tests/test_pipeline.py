"""Inbox, automatic retraining, gate, idempotence, retention."""
import csv
import datetime as dt
import os
import time

import pytest
from sqlalchemy import select

import config
import db
import documents
import model
import orm
import pipeline
import services
import simulate
from conftest import HEALTHY


def drop(name, data):
    p = config.INBOX / name
    p.write_bytes(data)
    os.utime(p, (time.time() - 60,) * 2)


def rewrite(change):
    path = config.TRAINING / 'document_ocr.csv'
    rows = model.read_csv(path)
    change(rows)
    with path.open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def active():
    with db.transaction(write=False) as s:
        return services.active_model(s).modelversion


def test_inbox_is_processed_without_user_action(quote):
    c, _ = services.detail(quote())
    drop(f'{c.contractnumber}__letter.txt', HEALTHY)
    drop('no_contract_number.txt', HEALTHY)
    drop(f'{c.contractnumber}__scan.pdf', b'%PDF-1.4 broken')
    assert pipeline.ingest_inbox() == {'processed': 1, 'rejected': 2}
    after, _ = services.detail(c.contractid)
    assert len(after.scores) == 2 and after.events[-1].event == 'QUOTE_CREATED'
    assert 'cannot be read' in (config.INBOX / 'rejected' / f'{c.contractnumber}__scan.pdf.reason.txt').read_text()


def test_retraining_cycle(quote):
    """One scenario: unchanged, too few labels, enough labels, repeated check."""
    assert pipeline.check()['result'] == 'UNCHANGED'
    before = active()
    issued = simulate.issue_labelled(9, seed=5)
    assert pipeline.check() | {} == {'result': 'WAITING', 'model': before, 'new_outcomes': 9, 'needed': 10}
    open_quote = quote()
    simulate.issue_labelled(3, seed=6)
    r = pipeline.check()
    assert r['result'] == 'ACTIVATED' and active() == r['model'] != before
    assert r['metrics']['outcomes_used'] == 12 and r['metrics']['auc'] >= r['metrics']['champion_auc'] - 0.005
    assert [x.modelversion for x in services.detail(open_quote)[0].scores] == [r['model'], before]
    assert services.detail(open_quote)[0].application.currentmodel == r['model']
    assert len(services.detail(issued[0])[0].scores) == 1                   # issued policies keep their score
    assert pipeline.check()['result'] == 'UNCHANGED'


def test_changed_corpus_starts_retraining():
    def add(rows):
        for r in rows[:300]:
            r['ExtractedText'] += ' Reviewed electronically.'
    rewrite(add)
    r = pipeline.check()
    assert r['result'] == 'ACTIVATED' and 'electronically' in r['metrics']['new_words']


def test_new_runtime_folder_on_an_existing_database(quote):
    """Another computer: no local corpus, and the files of some labelled policies are elsewhere."""
    for name in model.CORPUS:
        (config.TRAINING / name).unlink()
    assert pipeline.register_baseline() is False and all((config.TRAINING / n).exists() for n in model.CORPUS)
    lost, *_ = simulate.issue_labelled(12, seed=9)
    documents.delete(services.detail(lost)[0].documents[0].storageuri)
    elsewhere = quote()
    documents.delete(services.detail(elsewhere)[0].documents[0].storageuri)
    r = pipeline.check()
    assert r['result'] in ('ACTIVATED', 'REJECTED') and r['metrics']['outcomes_used'] == pipeline_outcomes() - 1
    assert len(services.detail(elsewhere)[0].scores) == 1


def pipeline_outcomes():
    with db.transaction(write=False) as s:
        return len(pipeline.outcome_labels(s))


def test_invalid_corpus_keeps_the_active_model():
    good, before = (config.TRAINING / 'document_ocr.csv').read_bytes(), active()
    rewrite(lambda rows: rows[0].update(ExtractedText=''))
    assert pipeline.check()['result'] == 'INVALID_INPUT' and active() == before
    assert pipeline.check()['result'] == 'UNCHANGED'
    (config.TRAINING / 'document_ocr.csv').write_bytes(good)
    assert pipeline.check()['result'] == 'UNCHANGED'


def test_gate_rejects_a_worse_candidate(quote):
    cid, good, before = quote(), (config.TRAINING / 'contract_sample.csv').read_bytes(), active()
    rows = model.read_csv(config.TRAINING / 'contract_sample.csv')
    for r in rows:
        if r['ContractID'] not in pipeline.test_ids():
            r['ClaimOccurred'] = str(1 - int(r['ClaimOccurred']))             # wrong labels in the training part
    with (config.TRAINING / 'contract_sample.csv').open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    r = pipeline.check()
    assert r['result'] == 'REJECTED' and active() == before and len(services.detail(cid)[0].scores) == 1
    (config.TRAINING / 'contract_sample.csv').write_bytes(good)


def test_retention_deletes_content_but_keeps_the_evidence(quote):
    cid, kept = quote(), quote()
    services.decline(cid, 'Declined for the retention test')
    d = services.detail(cid)[0].documents[0]
    assert pipeline.apply_retention() == 0
    pipeline.apply_retention(dt.date.today() + dt.timedelta(days=380))        # just before 13 months
    assert documents.path_of(d.storageuri).exists()
    assert pipeline.apply_retention(services.add_months(dt.date.today(), 13) + dt.timedelta(days=2)) >= 2
    after = services.detail(cid)[0].documents[0]
    assert not documents.path_of(d.storageuri).exists() and after.sha256 == d.sha256 and after.extractedmetadata['content_deleted']
    assert services.detail(kept)[0].status == 'Terminated'
