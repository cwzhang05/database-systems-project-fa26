# Part IV: PolicyFlow, a data-driven quote-to-policy application

## Run it

From the root of the repository, with Python 3.11 or later:

```powershell
python -m pip install -r Part4/requirements.txt
python Part4/app/web.py
```

Open <http://127.0.0.1:8765>. No database server is needed: the first start copies the Part II database (`Part2/ods_demo.sqlite`), adds the Part IV tables and registers the Part III model. Delete `Part4/runtime` to start again from the beginning.

### Five-minute tour

1. **New quote** (role Customer): choose a plan, use ZIP `37725`, attach `Part4/samples/questionnaire_high_risk.pdf`.
2. Copy `Part4/samples/questionnaire_updated.pdf` to `Part4/runtime/inbox/<contract number>__update.pdf`. Within a minute the monitor stores it and scores the quote again.
3. **Work list** (role Underwriter): priority reviews come first. Open a quote, then approve it with a rating class or decline it.
4. Role Customer: pay the first premium. The policy is now in force.
5. **Product catalog** (role Actuary): change a rate or add a plan. Existing quotes keep their rate.
6. In a second terminal run `python Part4/tools/simulate.py 24`. It issues 24 policies and records their outcomes. Within a minute the monitor trains a new model version; see **Models**.

## Files

| Path | Purpose |
|---|---|
| `app/web.py`, `templates/`, `static/` | pages, routes and role checks (Flask) |
| `app/services.py` | workflow: each operation is one transaction |
| `app/pipeline.py` | inbox, change detection, retraining, quality and fairness gate, retention |
| `app/model.py` | features, training (scikit-learn), evaluation and scoring (NumPy) |
| `app/documents.py` | text extraction, SHA-256 hash, document zone |
| `app/orm.py`, `app/db.py` | ORM mapping; engine, transactions, database roles, migration |
| `schema/08_workflow.sql` | tables of Part IV (PostgreSQL and SQLite) |
| `schema/09_workflow_postgres.sql` | sequences, roles and row-level security (PostgreSQL) |
| `tests/` | 34 automatic tests |
| `tools/simulate.py` | synthetic applicants |
| `tools/measure_queries.py` | query measurements of the report |
| `tools/gate_stability.py` | how often a candidate passes the gate |
| `tools/browser_session.py` | drives the application with a real browser and takes the screenshots |
| `cloud/deploy_part4.ps1`, `verify_cloud.py` | deployment to Supabase and verification there |
| `diagrams/`, `evidence/` | diagrams of the report; screenshots and measured results |

## Tests

```powershell
python -m pip install pytest
python -m pytest Part4/tests
```

The tests use a temporary folder and database. Set `TEST_DATABASE_URL` to a disposable copy of the Part III database to run them on PostgreSQL.

## PostgreSQL / Supabase

```powershell
powershell -ExecutionPolicy Bypass -File Part4\cloud\deploy_part4.ps1 -Serve -ConnectionString "<Session pooler string>"
```

The script asks for the database password and does not store it. If the database is empty it first loads Parts II and III. Do not run `Part3/cloud/deploy_part3.py` afterwards: it rebuilds the `ml` schema and would delete the model versions and scores of Part IV.

## Settings (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `P4_DATABASE_URL` | SQLite file | PostgreSQL connection string; the password can be in `PGPASSWORD` |
| `P4_RUNTIME` | `Part4/runtime` | document zone, inbox, working copy of the training files |
| `P4_MONITOR_SECONDS` | 60 | interval of the monitor |
| `P4_MIN_NEW_LABELS` | 20 | new policy outcomes that start a retraining |
| `P4_PORT` | 8765 | port of the web server |

## Limits

Synthetic data only. The role switch replaces a login, payments are simulated, and scanned pages without a text layer need OCR before upload. The server listens on the local computer only.
