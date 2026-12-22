-- =====================================================================
-- Project Part 2: load reference data and curated lake facts into the TDS
-- Run with psql from the Part2 folder after 01 and 02 (paths are client-side).
-- The CSV files are produced by:  python datalake/pipeline.py load
--
-- \copy is a psql command: the file is read on the client and streamed to
-- the server, so it works with a cloud database. azure/load_postgres.py
-- reads these same lines and runs them as COPY ... FROM STDIN without psql.
-- Order matters: parent tables are loaded before the tables that reference
-- them (StateRef > County > ZipCode; DataSource > Dataset > HealthIndicator
-- > IndicatorObservation). The sample people and documents are not loaded.
-- =====================================================================
\copy StateRef             FROM 'datalake/curated/pg/stateref.csv'             WITH (FORMAT csv, HEADER true)
\copy County               FROM 'datalake/curated/pg/county.csv'               WITH (FORMAT csv, HEADER true)
\copy ZipCode              FROM 'datalake/curated/pg/zipcode.csv'              WITH (FORMAT csv, HEADER true)
\copy DataSource           FROM 'datalake/curated/pg/datasource.csv'           WITH (FORMAT csv, HEADER true)
\copy Dataset              FROM 'datalake/curated/pg/dataset.csv'              WITH (FORMAT csv, HEADER true)
\copy RiskFactor           FROM 'datalake/curated/pg/riskfactor.csv'           WITH (FORMAT csv, HEADER true)
\copy ChronicDisease       FROM 'datalake/curated/pg/chronicdisease.csv'       WITH (FORMAT csv, HEADER true)
\copy HealthIndicator      FROM 'datalake/curated/pg/healthindicator.csv'      WITH (FORMAT csv, HEADER true)
\copy IndicatorObservation FROM 'datalake/curated/pg/indicatorobservation.csv' WITH (FORMAT csv, HEADER true)
ANALYZE;   -- refresh planner statistics after the bulk load
