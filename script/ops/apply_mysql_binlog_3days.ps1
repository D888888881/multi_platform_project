# MySQL 8.0: binlog retention 3 days (+ optional PURGE)
#   .\script\ops\apply_mysql_binlog_3days.ps1 -MySqlHost 127.0.0.1 -MySqlUser root -PurgeNow

param(
    [string]$MySqlHost = "127.0.0.1",
    [int]$MySqlPort = 3306,
    [string]$MySqlUser = "root",
    [switch]$PurgeNow
)

$ErrorActionPreference = "Stop"
$BinlogExpireSeconds = 259200
$ProjectRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$SnippetPath = Join-Path $ProjectRoot "script\ops\my.cnf.binlog_3days.snippet"

if (-not (Get-Command mysql -ErrorAction SilentlyContinue)) {
    Write-Error "mysql client not found. Add MySQL 8.0 bin to PATH."
}

$passPrompt = "MySQL password for ${MySqlUser}@${MySqlHost}"
$pass = Read-Host $passPrompt -AsSecureString
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($pass)
$plain = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)

$env:MYSQL_PWD = $plain
try {
    Write-Host ">> SET binlog_expire_logs_seconds=$BinlogExpireSeconds (3 days) ..."
    $setSql = "SET GLOBAL binlog_expire_logs_seconds=$BinlogExpireSeconds; SHOW VARIABLES LIKE 'binlog_expire_logs_seconds';"
    & mysql -h $MySqlHost -P $MySqlPort -u $MySqlUser -e $setSql

    if ($PurgeNow) {
        Write-Host ">> PURGE binary logs older than 3 days ..."
        $purgeSql = "PURGE BINARY LOGS BEFORE NOW() - INTERVAL 3 DAY; SHOW BINARY LOGS;"
        & mysql -h $MySqlHost -P $MySqlPort -u $MySqlUser -e $purgeSql
    } else {
        Write-Host ">> Skip PURGE. Use -PurgeNow to free disk now."
    }

    Write-Host ""
    Write-Host "Add binlog_expire_logs_seconds=$BinlogExpireSeconds to my.ini [mysqld] and restart MySQL."
    Write-Host "Snippet: $SnippetPath"
} finally {
    Remove-Item Env:MYSQL_PWD -ErrorAction SilentlyContinue
}
