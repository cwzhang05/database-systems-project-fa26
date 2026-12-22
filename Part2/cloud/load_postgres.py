"""
Create and load the Part 2 schema in a PostgreSQL database without the psql client.
Works with any PostgreSQL 16+ server: local, Supabase (used for this submission) or Azure.

    pip install "psycopg[binary]"
    $env:PGPASSWORD = '<password>'
    python cloud/load_postgres.py "host=<host> port=5432 dbname=<db> user=<user> sslmode=require" [--reset]

Runs, in order:
    schema/01_logical_schema.sql   (tables)
    schema/02_optimizations.sql    (indexes, triggers, views, roles, row-level security)
    schema/03_load_curated.sql     (each \\copy line becomes a COPY ... FROM STDIN)
then ANALYZE, and prints the server version and the row count of every table
(useful for the report screenshot).
On Supabase it also removes the access of the API roles anon and authenticated (see step 4).
Use --reset to drop the project tables first, so the script can be run again.
Paths are taken relative to this file, so it can be started from any folder.
"""
import re
import sys
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parent.parent      # the Part2 folder
SCHEMA = ROOT / 'schema'                           # 01 / 02 / 03 SQL scripts


def main():
    # positional argument = libpq connection string; options start with --
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    if len(args) != 1:
        sys.exit(__doc__)                          # print usage and stop
    ddl = (SCHEMA / '01_logical_schema.sql').read_text(encoding='utf8')
    # autocommit: each statement is committed at once (DDL, roles and COPY need no explicit transaction);
    # the password is read by libpq from the PGPASSWORD environment variable, never from the command line
    with psycopg.connect(args[0], autocommit=True) as con:
        v = con.info.server_version                # e.g. 170004 = PostgreSQL 17.4
        print(f'connected to {con.info.host}, PostgreSQL {v // 10000}.{v % 10000}')
        if '--reset' in sys.argv:
            # drop only the project tables (names taken from 01); CASCADE also removes their indexes,
            # triggers, policies and the views built on them. Other objects in the database are left alone
            # (on Supabase the public schema also carries platform grants, so the schema itself is kept).
            tables = re.findall(r'^CREATE TABLE (\w+)', ddl, re.M)
            con.execute('DROP TABLE IF EXISTS ' + ', '.join(tables) + ' CASCADE')
            print(f'reset: dropped {len(tables)} project tables (if they existed)')
        # 1) tables, 2) indexes / triggers / views / roles. Without parameters psycopg sends the
        #    whole file in one round trip, so multi-statement scripts run as written.
        con.execute(ddl)
        print('ran 01_logical_schema.sql')
        con.execute((SCHEMA / '02_optimizations.sql').read_text(encoding='utf8'))
        print('ran 02_optimizations.sql')
        # 3) find every line  \copy <Table> FROM '<file>'  in 03_load_curated.sql (keeps the load order of that file)
        copies = re.findall(r"^\\copy\s+(\w+)\s+FROM\s+'([^']+)'", (SCHEMA / '03_load_curated.sql').read_text(encoding='utf8'), re.M)
        with con.cursor() as cur:
            for table, path in copies:
                # COPY ... FROM STDIN: the client streams the CSV file to the server (same as psql \copy)
                with cur.copy(f'COPY {table} FROM STDIN WITH (FORMAT csv, HEADER true)') as cp:
                    cp.write((ROOT / path).read_bytes())
                print(f'loaded {table:<22} from {path}')
            cur.execute('ANALYZE')                 # refresh planner statistics after the bulk load
            # 4) Supabase only: every Supabase project publishes the public schema through an automatic
            #    REST API, and the platform's default privileges give its API roles (anon = anyone holding
            #    the public project key, authenticated = signed-in app users) access to every new table.
            #    This database has no app users, so that access is removed; only the roles of 02 remain.
            #    Elsewhere (local, Azure) these roles do not exist and nothing is done.
            cur.execute("SELECT string_agg(rolname, ', ') FROM pg_roles WHERE rolname IN ('anon', 'authenticated')")
            api_roles = cur.fetchone()[0]
            if api_roles:
                cur.execute(f'REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {api_roles}')     # tables, views, materialized view
                cur.execute(f'REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {api_roles}')  # identity sequences
                print(f'revoked REST API access for roles: {api_roles}')
            # 5) list every table with its row count: evidence that the database is created and loaded
            cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY table_name")
            tables = [r[0] for r in cur.fetchall()]
            print(f'\n{len(tables)} tables in database {con.info.dbname} on {con.info.host}')
            print(f"{'table':<24}{'rows':>10}")
            for t in tables:
                cur.execute(f'SELECT count(*) FROM "{t}"')
                print(f'{t:<24}{cur.fetchone()[0]:>10,}')


if __name__ == '__main__':
    main()
