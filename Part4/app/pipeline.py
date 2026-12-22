"""Data-driven module: document inbox, detection of new training data, retraining, activation.

The monitor calls run_once() at a fixed interval.  Nobody has to start a step by hand:
    1. files in the inbox are validated, stored, attached to their quote and scored
    2. the labelled data (corpus files + recorded policy outcomes) are compared with the last run
    3. if they changed enough, a candidate is trained, evaluated and, if it passes, activated;
       all open quotes are scored again in the same transaction
    4. quotes past their retention period are closed and their documents deleted
"""
import csv
import datetime as dt
import hashlib
import re
import shutil
import threading
import time
from decimal import Decimal
from functools import lru_cache

import numpy as np
from sqlalchemy import func, select

import config
import db
import documents
import model
import orm
import services
from db import transaction, utcnow
from errors import WorkflowError
from orm import Contract, ModelRegistry, TrainingRun, UnderwritingModel

MIN_AUC, AUC_TOLERANCE, MIN_GENDER_RATIO = 0.65, 0.005, 0.80      # quality and fairness gate
_lock = threading.Lock()


# ------------------------------------------------------------------ 1. document inbox
def ingest_inbox(min_age=2.0):
    """File name: <contract number>__<any name>.pdf|.txt ; accepted -> processed/, else -> rejected/."""
    result = {'processed': 0, 'rejected': 0}
    for f in sorted(p for p in config.INBOX.iterdir() if p.is_file()):
        if time.time() - f.stat().st_mtime < min_age:                 # still being copied
            continue
        try:
            m = re.fullmatch(r'(Q\d{4}-[0-9A-F]{8})__(.+)', f.name)
            if not m:
                raise WorkflowError('File name must be <contract number>__<name>.')
            with transaction(services.POLICY, write=False) as s:
                cid = s.scalar(select(Contract.contractid).where(Contract.contractnumber == m.group(1)))
            if cid is None:
                raise WorkflowError(f'Unknown contract {m.group(1)}.')
            services.upload_document(cid, f.read_bytes(), m.group(2), actor='document monitor')
            target, note = 'processed', None
        except WorkflowError as ex:
            target, note = 'rejected', str(ex)
        folder = config.INBOX / target
        folder.mkdir(exist_ok=True)
        shutil.move(f, folder / f.name)
        if note:
            (folder / (f.name + '.reason.txt')).write_text(note, encoding='utf-8')
        result[target] += 1
    return result


# ------------------------------------------------------------------ 2. training data
def county_inputs(s):
    r = orm.CountyRiskScore
    return {c: (float(p), t) for c, p, t in s.execute(
        select(r.countyfips, r.predicted_diabetes, r.risk_tier).where(r.modelversion == db.COUNTY_MODEL))}


@lru_cache(maxsize=1)
def test_ids():
    """ContractIDs of the Part III test set.  They stay out of the training of every version."""
    rows = model.read_csv(config.PART3_ML / 'data' / model.CORPUS[0])
    _, te = model.split(np.array([int(r['ClaimOccurred']) for r in rows]))
    return frozenset(rows[i]['ContractID'] for i in te)


def outcome_labels(s):
    """Labelled contracts of the operational database: (contract, document hash, label)."""
    o, a, d = orm.PolicyOutcome, orm.QuoteApplication, orm.Document
    return [tuple(r) for r in s.execute(select(o.contractid, d.sha256, o.claimoccurred).join(a, a.contractid == o.contractid)
                                        .join(d, d.documentid == a.currentdocumentid).order_by(o.contractid))]


def source_hash(corpus, labels):
    return hashlib.sha256((corpus + ''.join(f'|{c}:{h.strip()}:{int(y)}' for c, h, y in labels)).encode()).hexdigest()


def load_split(counties):
    rows, y = model.load_corpus(counties)
    test = np.array([r['ContractID'] in test_ids() for r in rows])
    if test.sum() < 500 or (~test).sum() < 500:
        raise ValueError('the corpus no longer contains the Part III test set')
    pick = lambda mask: ([r for r, k in zip(rows, mask) if k], y[mask])
    return pick(~test), pick(test)


# ------------------------------------------------------------------ registry
def _register(s, version, parent, state, cutoff, params, metrics, trainrows):
    reg = s.get(ModelRegistry, version)
    if reg is None:                                 # the baseline is already registered in Part III
        s.add(ModelRegistry(modelversion=version, modelname='Underwriting claim risk (demonstration)',
                            algorithm='Logistic regression, structured + OCR text (TF-IDF)', datasource='synthetic',
                            trainedon=dt.date.today(), trainrows=trainrows, metricname='ROC-AUC (test)',
                            metricvalue=Decimal(str(metrics['auc'])), artefacturi='ml.underwriting_model',
                            approvedby='automatic gate' if state == 'ACTIVE' else None))
        s.flush()
    m = UnderwritingModel(modelversion=version, parentversion=parent, state=state, reviewcutoff=Decimal(str(round(cutoff, 6))),
                          parameters=params, metrics=metrics, createdat=utcnow())
    s.add(m)
    s.flush()
    return m


def register_baseline():
    """Refit the selected Part III model with its own code definition, data and split."""
    folder = config.PART3_ML / 'data'
    for name in model.CORPUS:                      # also when another computer registered the baseline
        if not (config.TRAINING / name).exists():
            shutil.copyfile(folder / name, config.TRAINING / name)
    with transaction(services.PIPELINE, write=False) as s:
        if s.scalar(select(func.count()).select_from(UnderwritingModel)):
            return False
        counties = county_inputs(s)
    rows, y = model.load_corpus(counties, folder)
    tr, te = model.split(y)
    params = model.fit([rows[i] for i in tr], y[tr])
    cut, metrics = model.evaluate([rows[i] for i in te], y[te], params)
    metrics['train_rows'], metrics['vocabulary'] = len(tr), len(params['vocabulary'])
    corpus = model.corpus_hash(folder)
    with transaction(services.PIPELINE) as s:
        _register(s, model.BASELINE, None, 'ACTIVE', cut, params, metrics, len(tr))
        s.add(TrainingRun(sourcehash=source_hash(corpus, []), corpushash=corpus, outcomes=0, result='BASELINE',
                          modelversion=model.BASELINE, detail='Model of Part III', finishedat=utcnow()))
    return True


# ------------------------------------------------------------------ 3. retraining
def check():
    """Decide whether the labelled data require a retraining, and do it.  Idempotent."""
    with _lock:
        corpus = model.corpus_hash()
        with transaction(services.PIPELINE, write=False) as s:
            labels, counties = outcome_labels(s), county_inputs(s)
            last = s.scalar(select(TrainingRun).order_by(TrainingRun.runid.desc()).limit(1))
            valid = s.scalar(select(TrainingRun).where(TrainingRun.result != 'INVALID_INPUT').order_by(TrainingRun.runid.desc()).limit(1))
            champion = services.active_model(s)
            champion_version, champion_params = champion.modelversion, champion.parameters
            cases = services.features(s, [c for c, _, _ in labels], skip_missing=True) if labels else []
        source = source_hash(corpus, labels)
        if source in (last.sourcehash, valid.sourcehash):
            return {'result': 'UNCHANGED', 'model': champion_version}
        new = len(labels) - valid.outcomes
        if corpus in (last.corpushash, valid.corpushash) and new < config.MIN_NEW_LABELS:
            return {'result': 'WAITING', 'model': champion_version, 'new_outcomes': new, 'needed': config.MIN_NEW_LABELS}

        started = time.perf_counter()
        run = {'sourcehash': source, 'corpushash': corpus, 'outcomes': len(labels)}
        try:
            (train, y_train), (test, y_test) = load_split(counties)
            label = {c: int(v) for c, _, v in labels}
            train, y_train = train + [r for _, _, r in cases], np.array([*y_train, *(label[c] for c, _, _ in cases)])
            params = model.fit(train, y_train)
        except (ValueError, KeyError, csv.Error) as ex:
            with transaction(services.PIPELINE) as s:
                s.add(TrainingRun(**run, result='INVALID_INPUT', detail=f'{type(ex).__name__}: {ex}', finishedat=utcnow()))
            return {'result': 'INVALID_INPUT', 'model': champion_version, 'reason': str(ex)}
        if model.corpus_hash() != corpus:
            return {'result': 'WAITING', 'model': champion_version, 'reason': 'the corpus changed during training'}

        cutoff, metrics = model.evaluate(test, y_test, params)
        _, reference = model.evaluate(test, y_test, champion_params)
        metrics |= {'train_rows': len(train), 'outcomes_used': len(cases), 'vocabulary': len(params['vocabulary']),
                    'champion': champion_version, 'champion_auc': reference['auc'],
                    'new_words': sorted(set(params['vocabulary']) - set(champion_params['vocabulary']))[:20]}
        failed = [text for ok, text in (
            (metrics['auc'] >= MIN_AUC, f'AUC below {MIN_AUC}'),
            (metrics['auc'] >= reference['auc'] - AUC_TOLERANCE, f'AUC more than {AUC_TOLERANCE} below the active model'),
            (metrics['gender_ratio'] >= MIN_GENDER_RATIO, f'gender review ratio below {MIN_GENDER_RATIO}')) if not ok]
        with transaction(services.PIPELINE) as s:
            version = f'uw-risk-v1.{s.scalar(select(func.count()).select_from(UnderwritingModel))}'
            if not failed:
                s.scalar(select(UnderwritingModel).where(UnderwritingModel.state == 'ACTIVE').with_for_update()).state = 'RETIRED'
                s.flush()
            m = _register(s, version, champion_version, 'REJECTED' if failed else 'ACTIVE', cutoff, params, metrics, len(train))
            rescored = 0
            if not failed:
                rescored = services.score_contracts(s, s.scalars(select(Contract.contractid).join(Contract.application)
                                                                 .where(Contract.status == 'Quoted')).all(), m, skip_missing=True)
            result = 'REJECTED' if failed else 'ACTIVATED'
            detail = '; '.join(failed) or f'{rescored} open quote(s) scored again'
            if len(cases) < len(labels):
                detail += f'; {len(labels) - len(cases)} labelled document(s) not in this document zone were skipped'
            s.add(TrainingRun(**run, result=result, modelversion=version, detail=detail, finishedat=utcnow()))
            services.log(s, None, f'MODEL_{result}', 'model monitor', f'{version}: AUC {metrics["auc"]} (active {reference["auc"]}). {detail}')
        return {'result': result, 'model': version, 'rescored': rescored, 'seconds': round(time.perf_counter() - started, 1), 'metrics': metrics}


# ------------------------------------------------------------------ 4. retention
def apply_retention(today=None):
    """Close quotes older than the retention period and delete the documents that are due."""
    today = today or dt.date.today()
    limit = services.add_months(today, -services.RETENTION_MONTHS)
    with transaction(services.POLICY) as s:
        for c in s.scalars(select(Contract).join(Contract.application).where(Contract.status == 'Quoted', Contract.quotedate < limit)):
            c.status, c.statusdate = 'Terminated', today
            services.log(s, c.contractid, 'EXPIRED', 'retention job', f'Quote older than {services.RETENTION_MONTHS} months')
        s.flush()
        due = s.scalars(select(orm.Document).join(orm.Document.contract).join(Contract.application)
                        .where(orm.Document.retentionuntil < today, Contract.status == 'Terminated')).all()
        uris = [d.storageuri for d in due]
        for d in due:
            d.extractedmetadata, d.retentionuntil = {**d.extractedmetadata, 'content_deleted': today.isoformat()}, None
            services.log(s, d.contractid, 'DOCUMENT_DELETED', 'retention job', f'Document {d.documentid}: content deleted, hash and metadata kept')
    for uri in uris:                                    # after the commit: a failure leaves a file, never a dangling row
        documents.delete(uri)
    return len(uris)


# ------------------------------------------------------------------ monitor
def overview():
    with transaction(services.PIPELINE, write=False) as s:
        models = s.scalars(select(UnderwritingModel).order_by(UnderwritingModel.createdat.desc(), UnderwritingModel.modelversion.desc())).all()
        runs = s.scalars(select(TrainingRun).order_by(TrainingRun.runid.desc()).limit(10)).all()
        done = s.scalar(select(TrainingRun.outcomes).where(TrainingRun.result != 'INVALID_INPUT').order_by(TrainingRun.runid.desc()).limit(1)) or 0
        return models, runs, s.scalar(select(func.count()).select_from(orm.PolicyOutcome)) - done


def run_once():
    return {'inbox': ingest_inbox(), 'training': check(), 'documents_deleted': apply_retention()}


def start_monitor():
    def loop():
        while True:
            time.sleep(config.MONITOR_SECONDS)
            try:
                r = run_once()
                if any(r['inbox'].values()) or r['training']['result'] not in ('UNCHANGED', 'WAITING') or r['documents_deleted']:
                    print('monitor:', {k: v for k, v in r.items() if k != 'training'}, r['training']['result'], r['training']['model'], flush=True)
            except Exception as ex:                      # the next cycle tries again
                print('monitor error:', type(ex).__name__, ex, flush=True)
    threading.Thread(target=loop, daemon=True, name='monitor').start()
