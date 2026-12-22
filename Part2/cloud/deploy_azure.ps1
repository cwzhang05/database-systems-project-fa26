# =====================================================================
# Project Part 2 - Deploy the hybrid data platform to Microsoft Azure
# STATUS: kept as the script for the target platform (Figure 2). It was NOT executed for this
# submission because no Azure subscription was available; cloud/deploy_supabase.ps1 was used instead.
#   * ADLS Gen2 storage account = data lake (raw / cleansed / curated / documents)
#   * Azure Database for PostgreSQL Flexible Server = Enterprise TDS with the 31-table schema
# Only these two services are created. Data Factory, Databricks, Synapse, Purview and
# Power BI appear in the reference architecture but are NOT deployed (they are billed
# per hour / per unit and are not needed to store and manage this small lake).
#
# Prerequisites (once):
#   winget install -e --id Microsoft.AzureCLI          (then open a NEW PowerShell window)
#   pip install "psycopg[binary]"
#   an Azure subscription, e.g. "Azure for Students"
# Run from the Part2 folder:
#   powershell -ExecutionPolicy Bypass -File .\cloud\deploy_azure.ps1
#   powershell -ExecutionPolicy Bypass -File .\cloud\deploy_azure.ps1 -Location eastus2   (if a region is refused)
#
# Cost: PostgreSQL B1ms + 32 GB storage + 7-day local backup is inside the 12-month free
# allowance (750 h/month); the ~50 MB lake costs a few cents. Delete everything when done:
#   az group delete -n rg-insurance-hybrid --yes --no-wait
# =====================================================================
param([string]$Location = 'eastus')             # Azure region; override with -Location <region>
$ErrorActionPreference = 'Stop'

function Invoke-Az {           # run az and stop on the first failure (native commands do not throw in PS 5.1)
  $out = & az @args
  if ($LASTEXITCODE -ne 0) { throw "az $($args -join ' ') failed (exit $LASTEXITCODE)" }
  return $out
}

if (-not (Get-Command az -ErrorAction SilentlyContinue)) { throw 'Azure CLI not found. Install it, then open a new PowerShell window.' }
python -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('psycopg') else 1)"
if ($LASTEXITCODE -ne 0) { throw 'Python package psycopg missing. Run: pip install "psycopg[binary]"' }
if (-not (Test-Path .\schema\01_logical_schema.sql)) { throw 'Run this script from the Part2 folder.' }

# ---------- names and password ----------
# All resources go into one resource group, so one command deletes everything afterwards.
$RG       = 'rg-insurance-hybrid'
$SUFFIX   = Get-Random -Minimum 10000 -Maximum 99999   # random suffix: storage and server names must be globally unique
$STORAGE  = "insurlake$SUFFIX"                 # 3-24 lowercase letters/digits, globally unique
$PGSERVER = "insur-tds-$SUFFIX"
$PGADMIN  = 'pgadmin'
$PGDB     = 'insurance'
Write-Host 'PostgreSQL admin password: 8-128 characters with upper case, lower case and a digit or symbol.'
$PGPASS   = Read-Host -AsSecureString 'Choose a PostgreSQL admin password'
# convert the secure string to plain text for az / libpq (kept only in memory, never written to disk)
$PGPASS_PLAIN = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($PGPASS))
if ($PGPASS_PLAIN.Length -lt 8) { throw 'Password too short.' }

Write-Host '[1/6] Checking the Azure sign-in ...'
# ---------- sign-in and resource group ----------
# Reuse an existing sign-in (recommended: run 'az login' yourself first and pick the subscription).
# Otherwise sign in here; az login runs without capturing its output so that its questions are visible.
& az account show -o none
if ($LASTEXITCODE -ne 0) {
  Write-Host '      Not signed in yet: a browser window opens for the Azure login.'
  & az login
  if ($LASTEXITCODE -ne 0) { throw 'Azure login failed.' }
}
Invoke-Az account show --query '{subscription:name, user:user.name}' -o table   # show which subscription is billed
# new subscriptions must enable (register) the services they use; repeating it is harmless
Invoke-Az provider register --namespace Microsoft.Storage --wait | Out-Null
Invoke-Az provider register --namespace Microsoft.DBforPostgreSQL --wait | Out-Null
Invoke-Az group create -n $RG -l $Location -o none

# ---------- Data lake (ADLS Gen2 = StorageV2 + hierarchical namespace) ----------
Write-Host "[2/6] Creating data lake storage account $STORAGE ..."
Invoke-Az storage account create -n $STORAGE -g $RG -l $Location --sku Standard_LRS --kind StorageV2 `
   --hns true --min-tls-version TLS1_2 --allow-blob-public-access false -o none
# --hns true = hierarchical namespace (real folders) = Data Lake Storage Gen2; LRS = cheapest redundancy;
# TLS 1.2 minimum and no anonymous public access protect the data
# account key used by the upload commands below (kept in memory only)
$KEY = Invoke-Az storage account keys list -n $STORAGE -g $RG --query '[0].value' -o tsv

Write-Host '[3/6] Creating file systems and uploading the lake ...'
# one file system (container) per lake zone; upload-batch copies the local folder tree unchanged
foreach ($fs in 'raw', 'cleansed', 'curated', 'documents') {
  Invoke-Az storage fs create -n $fs --account-name $STORAGE --account-key $KEY -o none
  Invoke-Az storage blob upload-batch -d $fs -s ".\datalake\$fs" --account-name $STORAGE --account-key $KEY --only-show-errors -o none
  Write-Host "      uploaded datalake\$fs"
}
# lifecycle rule: raw files move to the cool tier after 30 days and to archive after 180 days
$policy = '{"rules":[{"enabled":true,"name":"raw-aging","type":"Lifecycle","definition":{"filters":{"blobTypes":["blockBlob"],"prefixMatch":["raw/"]},"actions":{"baseBlob":{"tierToCool":{"daysAfterModificationGreaterThan":30},"tierToArchive":{"daysAfterModificationGreaterThan":180}}}}}]}'
[IO.File]::WriteAllText((Join-Path $PWD 'cloud\lifecycle.json'), $policy)     # UTF-8 without BOM
Invoke-Az storage account management-policy create --account-name $STORAGE -g $RG --policy '@cloud/lifecycle.json' -o none

# ---------- Enterprise TDS (PostgreSQL Flexible Server) ----------
Write-Host "[4/6] Creating PostgreSQL server $PGSERVER (takes 5-10 minutes) ..."
$MYIP = (Invoke-RestMethod https://api.ipify.org).Trim()   # this computer's public IP, the only address allowed through the firewall
Invoke-Az postgres flexible-server create -g $RG -n $PGSERVER -l $Location --tier Burstable --sku-name Standard_B1ms `
   --storage-size 32 --version 16 --high-availability Disabled --backup-retention 7 --geo-redundant-backup Disabled `
   --storage-auto-grow Disabled --admin-user $PGADMIN --admin-password $PGPASS_PLAIN `
   --public-access $MYIP --yes -o none
# Burstable B1ms + 32 GB, no high availability, 7-day local backup, no auto-grow = stays in the free allowance
# create the project database inside the server
Invoke-Az postgres flexible-server db create -g $RG -s $PGSERVER -d $PGDB -o none

Write-Host '[5/6] Creating the schema and loading curated data ...'
$env:PGPASSWORD = $PGPASS_PLAIN                    # libpq reads the password from here (not shown on screen)
python .\cloud\load_postgres.py "host=$PGSERVER.postgres.database.azure.com port=5432 dbname=$PGDB user=$PGADMIN sslmode=require"
if ($LASTEXITCODE -ne 0) { throw 'Schema load failed.' }
Remove-Item Env:\PGPASSWORD                        # forget the password as soon as it is no longer needed

Write-Host '[6/6] Done.'
# save the resource names (no password) for screenshots and clean-up
@"
Resource group : $RG ($Location)
Data lake      : https://$STORAGE.dfs.core.windows.net/
TDS            : $PGSERVER.postgres.database.azure.com / database $PGDB / user $PGADMIN
Portal         : https://portal.azure.com/#browse/resourcegroups
Clean up       : az group delete -n $RG --yes --no-wait
"@ | Tee-Object -FilePath .\cloud\deployment.txt
