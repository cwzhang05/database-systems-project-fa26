# =====================================================================
# Project Part 2 - Deploy the hybrid data platform to Supabase (free plan)
#   * Supabase Storage  = data lake (private buckets raw / cleansed / curated / documents)
#   * Supabase Postgres = Enterprise TDS with the 31-table schema
# Supabase is a managed cloud platform (hosted on AWS) that offers standard PostgreSQL and
# object storage. It replaces the two Azure services of cloud/deploy_azure.ps1 one to one.
#
# Before running (once, in the browser - see README section 6):
#   1. sign up at https://supabase.com and create a project (Free plan); note the database password
#   2. project page > Connect > "Session pooler" > copy the connection string
#   3. Project Settings > API Keys > copy the Secret key
#   pip install "psycopg[binary]"
# Run from the Part2 folder:
#   powershell -ExecutionPolicy Bypass -File .\cloud\deploy_supabase.ps1           (first run)
#   ... deploy_supabase.ps1 -ConnectionString "postgresql://postgres.<ref>:[YOUR-PASSWORD]@<host>:5432/postgres"
#   powershell -ExecutionPolicy Bypass -File .\cloud\deploy_supabase.ps1 -Reset    (run again: drop and reload the tables)
#
# Cost: none. The free plan includes a 500 MB database and 1 GB of file storage; this project
# uses about 60 MB of each. Free projects are paused after 7 days without activity.
# Delete everything when done: project page > Project Settings > General > Delete project.
# =====================================================================
param([string]$ConnectionString = '',      # optional: the Session pooler string (otherwise you are asked for it)
      [switch]$Reset)                       # -Reset: drop the project tables first (for a second run)
$ErrorActionPreference = 'Stop'

# ---------- pre-checks ----------
python -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('psycopg') else 1)"
if ($LASTEXITCODE -ne 0) { throw 'Python package psycopg missing. Run: pip install "psycopg[binary]"' }
if (-not (Test-Path .\schema\01_logical_schema.sql)) { throw 'Run this script from the Part2 folder.' }

# ---------- connection details (typed by you; nothing is written to disk) ----------
if (-not $ConnectionString) {
  Write-Host 'Paste the Session pooler connection string from Supabase (Connect > Session pooler).'
  Write-Host 'Example: postgresql://postgres.abcdefghijklmnop:[YOUR-PASSWORD]@aws-0-us-east-1.pooler.supabase.com:5432/postgres'
}
$uri = $ConnectionString.Trim()
if (-not $uri) { $uri = (Read-Host 'Connection string').Trim() }
# split the URI into user, host, port and database; the password part (or the placeholder) is ignored
if ($uri -notmatch '^postgres(?:ql)?://([^:@/]+)(?::[^@]*)?@([^:/]+):(\d+)/([^?\s]+)') { throw 'This does not look like a postgresql:// connection string.' }
$PGUSER = $Matches[1]; $PGHOST = $Matches[2]; $PGPORT = $Matches[3]; $PGDB = $Matches[4]
if ($PGPORT -eq '6543') { throw 'This is the Transaction pooler (port 6543). Copy the Session pooler string (port 5432).' }
# the project reference is the part after "postgres." in the pooler user name (or in db.<ref>.supabase.co)
if ($PGUSER -match '^postgres\.(\w+)$') { $REF = $Matches[1] }
elseif ($PGHOST -match '^db\.(\w+)\.supabase\.co$') { $REF = $Matches[1] }
else { throw 'Cannot find the project reference in the connection string.' }
$SUPABASE_URL = "https://$REF.supabase.co"           # base URL of the Storage API

# read a secret without echoing it and return it as plain text (kept only in memory)
function Read-Secret([string]$prompt) {
  $s = Read-Host -AsSecureString $prompt
  return [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s))
}
$PGPASS = Read-Secret 'Database password (chosen when the project was created)'
$KEY    = Read-Secret 'Secret key (Project Settings > API Keys)'
if (-not $PGPASS -or -not $KEY) { throw 'Password and secret key are both required.' }

# ---------- data lake -> Supabase Storage ----------
Write-Host "[1/3] Uploading the data lake to Supabase Storage ($SUPABASE_URL) ..."
$env:SUPABASE_URL = $SUPABASE_URL; $env:SUPABASE_KEY = $KEY        # read by upload_storage.py
python .\cloud\upload_storage.py
$rc = $LASTEXITCODE
Remove-Item Env:\SUPABASE_KEY                                        # forget the key as soon as it is no longer needed
if ($rc -ne 0) { throw 'Storage upload failed.' }

# ---------- Enterprise TDS -> Supabase Postgres ----------
Write-Host '[2/3] Creating the schema and loading curated data ...'
$env:PGPASSWORD = $PGPASS                                            # libpq reads the password from here (not shown on screen)
$dsn = "host=$PGHOST port=$PGPORT dbname=$PGDB user=$PGUSER sslmode=require"   # SSL is required by Supabase
if ($Reset) { python .\cloud\load_postgres.py $dsn --reset } else { python .\cloud\load_postgres.py $dsn }
$rc = $LASTEXITCODE
Remove-Item Env:\PGPASSWORD
if ($rc -ne 0) { throw 'Schema load failed. If the tables already exist, run again with -Reset.' }

Write-Host '[3/3] Done.'
# save the resource names (no password, no key) for the screenshots and the clean-up
@"
Platform   : Supabase (Free plan), project $REF
Data lake  : $SUPABASE_URL/storage/v1  buckets raw, cleansed, curated, documents (private)
TDS        : ${PGHOST}:$PGPORT / database $PGDB / user $PGUSER (SSL)
Dashboard  : https://supabase.com/dashboard/project/$REF
Clean up   : Dashboard > Project Settings > General > Delete project
"@ | Tee-Object -FilePath .\cloud\deployment.txt
