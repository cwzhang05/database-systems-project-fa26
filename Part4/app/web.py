"""Browser interface (Flask).  Start:  python Part4/app/web.py   then open http://127.0.0.1:8765"""
import secrets
from functools import wraps

from flask import Flask, flash, redirect, render_template, request, session, url_for

import config
import db
import pipeline
import services
from errors import NotAllowed, WorkflowError

ROLES = {'customer': 'Customer', 'underwriter': 'Underwriter', 'actuary': 'Actuary', 'steward': 'Data steward'}
app = Flask(__name__)
app.config.update(SECRET_KEY=secrets.token_hex(32), SESSION_COOKIE_SAMESITE='Lax', MAX_CONTENT_LENGTH=6_000_000)


def role():
    return session.get('role', 'customer')


def only(*allowed):
    """Server-side check of the role (the role switch replaces a login in this prototype)."""
    def wrap(f):
        @wraps(f)
        def inner(*a, **k):
            if role() not in allowed:
                raise NotAllowed('This action needs the role: ' + ' or '.join(ROLES[r] for r in allowed) + '.')
            return f(*a, **k)
        return inner
    return wrap


@app.context_processor
def common():
    return {'roles': ROLES, 'role': role(), 'database': 'PostgreSQL' if db.is_postgres() else 'SQLite'}


@app.template_filter('usd')
def usd(x):
    return '-' if x is None else f'${x:,.2f}'


@app.template_filter('pct')
def pct(x, digits=1):
    return '-' if x is None else f'{100 * float(x):.{digits}f}%'


@app.errorhandler(WorkflowError)
def workflow_error(ex):
    return render_template('error.html', message=str(ex)), 403 if isinstance(ex, NotAllowed) else 400


@app.errorhandler(404)
@app.errorhandler(413)
def http_error(ex):
    return render_template('error.html', message=ex.description), ex.code


@app.get('/')
def home():
    return render_template('quote.html', plans=services.plans(), payments=services.MONTHS)


@app.post('/quotes')
@only('customer')
def new_quote():
    form = {**request.form.to_dict(), 'riders': request.form.getlist('riders')}
    data, name = _document()
    cid = services.create_quote(form, data, name)
    flash('Quote created and document scored.')
    return redirect(url_for('contract', cid=cid), 303)


def _document():
    f = request.files.get('document')
    if f and f.filename:
        return f.read(), f.filename
    text = request.form.get('text', '').strip()
    if not text:
        raise WorkflowError('Upload a document or enter its text.')
    return text.encode('utf-8'), 'questionnaire.txt'


@app.get('/contracts/<int:cid>')
def contract(cid):
    c, county = services.detail(cid)
    return render_template('contract.html', c=c, county=county, rating=services.RATING)


@app.post('/contracts/<int:cid>/documents')
@only('customer')
def add_document(cid):
    services.upload_document(cid, *_document())
    flash('Document stored; the quote was scored again.')
    return redirect(url_for('contract', cid=cid), 303)


@app.post('/contracts/<int:cid>/approve')
@only('underwriter')
def approve(cid):
    services.approve(cid, request.form.get('ratingclass'), request.form.get('reason'))
    flash('Quote approved; first invoice created.')
    return redirect(url_for('contract', cid=cid), 303)


@app.post('/contracts/<int:cid>/decline')
@only('underwriter')
def decline(cid):
    services.decline(cid, request.form.get('reason'))
    flash('Quote declined.')
    return redirect(url_for('contract', cid=cid), 303)


@app.post('/contracts/<int:cid>/pay')
@only('customer')
def pay(cid):
    services.pay_and_issue(cid)
    flash('First premium paid; the policy is in force.')
    return redirect(url_for('contract', cid=cid), 303)


@app.post('/contracts/<int:cid>/outcome')
@only('steward')
def outcome(cid):
    services.record_outcome(cid, request.form.get('claim') == 'yes')
    flash('Outcome recorded as a new training label.')
    return redirect(url_for('contract', cid=cid), 303)


@app.get('/worklist')
def worklist():
    page = max(request.args.get('page', 1, int), 1)
    return render_template('worklist.html', quotes=services.work_list(50, 50 * (page - 1)), page=page, policies=services.policies())


@app.get('/catalog')
def catalog():
    return render_template('catalog.html', products=services.catalog(), lines=db.AGENTS)


@app.post('/catalog/<int:pid>/rate')
@only('actuary')
def rate(pid):
    services.change_rate(pid, request.form.get('rate', ''), request.form.get('reason'), 'actuary')
    flash('Rate changed. Existing quotes keep the rate they were given.')
    return redirect(url_for('catalog'), 303)


@app.post('/catalog')
@only('actuary')
def plan():
    f = request.form
    services.add_plan(f.get('code', ''), f.get('name', ''), f.get('lob', ''), f.get('rate', ''), 'actuary')
    flash('Plan added; it can be quoted at once.')
    return redirect(url_for('catalog'), 303)


@app.get('/models')
def models():
    versions, runs, waiting = pipeline.overview()
    return render_template('models.html', models=versions, runs=runs, waiting=waiting, needed=config.MIN_NEW_LABELS,
                           seconds=config.MONITOR_SECONDS)


@app.post('/models/check')
@only('steward')
def check():
    r = pipeline.run_once()['training']
    flash(f"Check finished: {r['result']} (active model {r['model']})." if r['result'] != 'REJECTED' else f"Candidate {r['model']} was rejected by the gate.")
    return redirect(url_for('models'), 303)


@app.post('/role')
def switch_role():
    if request.form.get('role') in ROLES:
        session['role'] = request.form['role']
    target = request.form.get('next', '/')
    return redirect(target if target.startswith('/') and not target.startswith(('//', '/\\')) else '/', 303)


def start():
    db.migrate()
    if pipeline.register_baseline():
        print('registered the Part III model as baseline', flush=True)


if __name__ == '__main__':
    start()
    pipeline.start_monitor()
    print(f"PolicyFlow on http://127.0.0.1:{config.PORT}  ({db.engine().dialect.name})", flush=True)
    app.run('127.0.0.1', config.PORT, threaded=True)
