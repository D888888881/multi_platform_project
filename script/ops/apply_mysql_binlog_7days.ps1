# Deprecated wrapper — calls 3-day retention script.
& (Join-Path $PSScriptRoot "apply_mysql_binlog_3days.ps1") @args
