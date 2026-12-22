# =====================================================================
# Project Part III - deploy the physical design and the model results to Supabase
# (the project that already hosts the Part 2 schema and data lake).
#
# Before running:
#   1. Supabase dashboard: if the project shows "Paused", click Restore and wait until it is healthy
#   2. project page > Connect > "Session pooler" > copy the connection string (port 5432)
#   3. Project Settings > API Keys > Secret key (used to copy the ML files to Storage)
#   pip install "psycopg[binary]"
# Run from the submission folder:
#   powershell -ExecutionPolicy Bypass -File .\cloud\deploy_part3.ps1
#   ... deploy_part3.ps1 -ConnectionString "postgresql://postgres.<ref>:[YOUR-PASSWORD]@<host>:5432/postgres"
# Re-running is safe: 04 skips the partition migration when it is already done, 05 reloads.
# Output: cloud\part3_verification.txt (evidence for the report)
# =====================================================================
param([string]$ConnectionString = '')
$ErrorActionPreference = 'Stop'

python -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('psycopg') else 1)"
if ($LASTEXITCODE -ne 0) { throw 'Python package psycopg missing. Run: pip install "psycopg[binary]"' }
if (-not (Test-Path .\schema\04_physical_design.sql)) { throw 'Run this script from the Part III submission folder.' }

if (-not $ConnectionString) {
  Write-Host 'Paste the Session pooler connection string from Supabase (Connect > Session pooler).'
}
$uri = $ConnectionString.Trim()
if (-not $uri) { $uri = (Read-Host 'Connection string').Trim() }
if ($uri -notmatch '^postgres(?:ql)?://([^:@/]+)(?::[^@]*)?@([^:/]+):(\d+)/([^?\s]+)') { throw 'This does not look like a postgresql:// connection string.' }
$PGUSER = $Matches[1]; $PGHOST = $Matches[2]; $PGPORT = $Matches[3]; $PGDB = $Matches[4]
if ($PGPORT -eq '6543') { throw 'This is the Transaction pooler (port 6543). Copy the Session pooler string (port 5432).' }
if ($PGUSER -match '^postgres\.(\w+)$') { $REF = $Matches[1] }
elseif ($PGHOST -match '^db\.(\w+)\.supabase\.co$') { $REF = $Matches[1] }
else { throw 'Cannot find the project reference in the connection string.' }

function Read-Secret([string]$prompt) {
  $s = Read-Host -AsSecureString $prompt
  return [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s))
}
$PGPASS = Read-Secret 'Database password'
$KEY    = Read-Secret 'Secret key (Enter to skip the Storage upload)'
if (-not $PGPASS) { throw 'The database password is required.' }

$env:PGPASSWORD = $PGPASS
if ($KEY) { $env:SUPABASE_URL = "https://$REF.supabase.co"; $env:SUPABASE_KEY = $KEY }
try {
  python .\cloud\deploy_part3.py "host=$PGHOST port=$PGPORT dbname=$PGDB user=$PGUSER sslmode=require"
  $rc = $LASTEXITCODE
} finally {
  Remove-Item Env:\PGPASSWORD -ErrorAction SilentlyContinue        # forget the secrets
  Remove-Item Env:\SUPABASE_KEY -ErrorAction SilentlyContinue
}
if ($rc -ne 0) { throw 'Part III deployment failed (nothing was changed by a failed 04/05: each runs in one transaction).' }
Write-Host "Done. Evidence: cloud\part3_verification.txt   Dashboard: https://supabase.com/dashboard/project/$REF"
