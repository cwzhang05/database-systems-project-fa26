"""Drives the running application with a real browser and saves the screenshots of the report.

    pip install playwright          (uses the installed Microsoft Edge; no browser download)
    python Part4/tools/browser_session.py

The script starts the server on a free port with a new runtime folder and a 4-second monitor, then
works only through the pages, the document inbox and tools/simulate.py.  With P4_DATABASE_URL the
session runs on PostgreSQL.  Output: evidence/*.png and evidence/browser_session_<database>.json
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SAMPLES, OUT = ROOT / 'samples', ROOT / 'evidence'
steps = []


def main():
    with socket.socket() as k:
        k.bind(('127.0.0.1', 0))
        port = k.getsockname()[1]
    keep = os.environ.get('P4_RUNTIME')            # a deployment keeps the documents of the session
    runtime = Path(keep or tempfile.mkdtemp(prefix='p4_session_'))
    runtime.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, P4_RUNTIME=str(runtime), P4_PORT=str(port), P4_MONITOR_SECONDS='4', P4_MIN_NEW_LABELS='20', PYTHONUNBUFFERED='1')
    log = open(runtime / 'server.log', 'w', encoding='utf-8')
    server = subprocess.Popen([sys.executable, str(ROOT / 'app' / 'web.py')], env=env, stdout=log, stderr=subprocess.STDOUT)
    base = f'http://127.0.0.1:{port}'
    try:
        for _ in range(240):
            if server.poll() is not None:
                sys.exit((runtime / 'server.log').read_text(encoding='utf-8'))
            with socket.socket() as k:
                if k.connect_ex(('127.0.0.1', port)) == 0:
                    break
            time.sleep(0.5)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel='msedge', args=['--lang=en-US'])
            page = browser.new_context(locale='en-US', viewport={'width': 1160, 'height': 720}, device_scale_factor=1.6).new_page()
            page.set_default_timeout(30000)
            database = session(page, base, runtime, env)
            version = browser.version
            browser.close()
    finally:
        server.terminate()
        server.wait(10)
        log.close()
    result = {'date': time.strftime('%Y-%m-%d %H:%M'), 'browser': f'Microsoft Edge {version}', 'database': database, 'host': os.environ.get('P4_DATABASE_URL', '').rpartition('@')[2].split('/')[0] or 'local file', 'steps': steps,
              'server_log': [x for x in (runtime / 'server.log').read_text(encoding='utf-8').splitlines() if x.startswith(('PolicyFlow', 'registered', 'monitor'))]}
    (OUT / f'browser_session_{database.lower()}.json').write_text(json.dumps(result, indent=1), encoding='utf-8')
    if not keep:
        shutil.rmtree(runtime, ignore_errors=True)
    print(json.dumps(result, indent=1))


def session(page, base, runtime, env):
    def shot(name, full_page=True):
        page.evaluate('document.activeElement.blur(); window.scrollTo(0, 0)')
        page.screenshot(path=str(OUT / f'{name}.png'), full_page=full_page)

    def note(step, **kw):
        steps.append({'step': step, **kw})

    def role(name):
        page.select_option('#role', name)
        page.click('#switch')

    def apply(first, dob, zip_, pdf, riders=0, picture=None):
        page.goto(base)
        page.select_option('#product', value=page.locator('#product option', has_text='CI-100').get_attribute('value'))
        for i in range(riders):
            page.locator('.riders:not([hidden]) input').nth(i).check()
        for field, value in (('first', first), ('last', 'Sample'), ('dob', dob), ('zip', zip_)):
            page.fill(f'#{field}', value)
        page.select_option('#gender', 'M')
        page.select_option('#payment', 'Quarterly')
        page.set_input_files('#document', str(SAMPLES / pdf))
        if picture:
            shot(picture)
        page.click('#quote button')
        page.wait_for_selector('#status')
        return page.url, page.title(), page.inner_text('#score'), page.inner_text('#premium')

    # 1-2 quote with an uploaded PDF
    url, number, score, premium = apply('Alex', '1957-03-15', '37725', 'questionnaire_high_risk.pdf', riders=1, picture='01_quote_form')
    shot('02_quote_scored')
    note('quote created from a PDF', contract=number, score=score, premium=premium)
    # 3 a newer document arrives in the inbox; nobody touches the application
    t = time.time()
    shutil.copyfile(SAMPLES / 'questionnaire_updated.pdf', runtime / 'inbox' / f'{number}__followup_examination.pdf')
    while page.locator('#scores tr').count() < 3:
        if time.time() - t > 90:
            raise TimeoutError('the inbox was not processed')
        time.sleep(1)
        page.reload()
    note('document from the inbox stored and scored', seconds=round(time.time() - t, 1), score=page.inner_text('#score'))
    shot('03_inbox_rescored')
    # 4 two more quotes and the work list
    low = apply('Casey', '1994-06-02', '10001', 'questionnaire_low_risk.pdf')
    high = apply('Jordan', '1955-09-20', '39201', 'questionnaire_high_risk.pdf')
    keep = apply('Morgan', '1960-01-11', '77002', 'questionnaire_high_risk.pdf')
    role('underwriter')
    page.goto(f'{base}/worklist')
    order = page.locator('#open td:first-child').all_inner_texts()
    note('work list', order=order, created=[number, low[1], high[1], keep[1]], scores=page.locator('#open td:nth-child(5)').all_inner_texts())
    assert order[:2] == [high[1], keep[1]], 'priority reviews are not first'
    shot('04_work_list', full_page=False)
    # 5 approve, 6 decline
    page.goto(url)
    page.select_option('#approve select', 'Standard')
    page.fill('#approve input', 'Follow-up examination is unremarkable; standard terms')
    shot('05_decision')
    page.click('#approve button')
    page.wait_for_selector('.flash')
    note('approved', status=page.inner_text('#status'), premium=page.inner_text('#premium'))
    page.goto(high[0])
    page.fill('#decline input', 'Several severe conditions outside the guidelines')
    page.click('#decline button')
    page.wait_for_selector('.flash')
    note('declined', contract=high[1], status=page.inner_text('#status'))
    # 7 first premium
    role('customer')
    page.goto(url)
    page.click('#pay button')
    page.wait_for_selector('.flash')
    page.goto(url)
    note('first premium paid', status=page.inner_text('#status'))
    shot('06_policy_in_force')
    # 8 catalog
    role('actuary')
    page.goto(f'{base}/catalog')
    f = page.locator('form[data-code="CI-100"]')
    f.locator('input[name=rate]').fill('21.50')
    f.locator('input[name=reason]').fill('Annual rate review')
    f.locator('button').click()
    page.wait_for_selector('.flash')
    if not page.get_by_text('Hospital Income Plan').count():
        for name, value in (('code', 'HI-10'), ('name', 'Hospital Income Plan'), ('rate', '8.00')):
            page.fill(f'#plan input[name={name}]', value)
        page.click('#plan button')
        page.wait_for_selector('.flash')
    page.goto(url)
    note('rate changed, policy unchanged', premium=page.inner_text('#premium'))
    page.goto(f'{base}/catalog')
    shot('07_catalog')
    # 9 new outcomes arrive in batches of 24; the monitor retrains without a user action.
    #   A candidate that fails the gate is recorded and the next batch is simulated.
    role('steward')
    page.goto(f'{base}/models')
    for batch in range(1, 7):
        before = page.locator('#models tr').count()
        subprocess.run([sys.executable, str(ROOT / 'tools' / 'simulate.py'), '24', str(batch)], env=env, check=True, capture_output=True)
        t = time.time()
        while page.locator('#models tr').count() == before:
            if time.time() - t > 90:
                raise TimeoutError('no retraining')
            time.sleep(1)
            page.reload()
        newest = page.locator('#models tr').nth(1).locator('td').all_inner_texts()
        note('retraining started by the monitor', batch=batch, seconds=round(time.time() - t, 1), newest=newest,
             detail=page.locator('#runs tr').nth(1).locator('td').all_inner_texts()[-1])
        if newest[1] == 'ACTIVE':
            break
    shot('08_models')
    page.goto(keep[0])
    note('open quote scored again', scores=[r.split('\t') for r in page.locator('#scores tr').all_inner_texts()[1:]])
    shot('09_open_quote_rescored')
    page.goto(url)
    note('issued policy keeps its scores', scores=[r.split('\t') for r in page.locator('#scores tr').all_inner_texts()[1:]])
    return page.inner_text('footer').rsplit(' ', 1)[-1]


if __name__ == '__main__':
    main()
