# =====================================================================
# Project Part IV - deploy to Supabase and verify there
#
#   powershell -ExecutionPolicy Bypass -File Part4\cloud\deploy_part4.ps1 -ConnectionString "<Session pooler string>"
#
# The connection string is on the project page under Connect > Session pooler (port 5432).
# The password is typed at the prompt; it is kept only in the memory of this process.
#   -Session   also runs tools\browser_session.py on the cloud database (needs playwright)
#   -Serve     starts the application on the cloud database afterwards
# =====================================================================
param([Parameter(Mandatory)][string]$ConnectionString, [string]$Python = 'python', [switch]$Session, [switch]$Serve)
$ErrorActionPreference = 'Stop'
if ($ConnectionString -notmatch '^postgres(?:ql)?://([^:@/]+)(?::[^@]*)?@([^:/]+):(\d+)/([^?\s]+)') { throw 'This is not a postgresql:// connection string.' }
$user = $Matches[1]; $server = $Matches[2]; $port = $Matches[3]; $name = $Matches[4]
if ($port -eq '6543') { throw 'This is the transaction pooler. Copy the Session pooler string (port 5432).' }
$secure = Read-Host -AsSecureString 'Database password'
$ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
$env:PGPASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr)
[Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr)
$env:P4_DATABASE_URL = "postgresql://${user}@${server}:${port}/${name}?sslmode=require"
$root = Split-Path $PSScriptRoot
$env:P4_RUNTIME = "$root\runtime_cloud"          # document zone and inbox that belong to the cloud database
try {
  & $Python "$PSScriptRoot\verify_cloud.py"
  if ($LASTEXITCODE -ne 0) { throw 'Cloud verification failed.' }
  if ($Session) {
    & $Python "$root\tools\browser_session.py"
    if ($LASTEXITCODE -ne 0) { throw 'The browser session failed.' }
  }
  Write-Host 'PART IV DEPLOYMENT FINISHED' -ForegroundColor Green
  if ($Serve) { & $Python "$root\app\web.py" }
} finally {
  Remove-Item Env:\PGPASSWORD, Env:\P4_DATABASE_URL, Env:\P4_RUNTIME -ErrorAction SilentlyContinue
}
