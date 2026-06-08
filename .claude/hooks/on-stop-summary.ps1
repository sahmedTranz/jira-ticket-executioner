# on-stop-summary.ps1 — session-end summary

$ErrorActionPreference = "Continue"

$log = ".claude\state\audit.log"
if (-not (Test-Path $log)) { exit 0 }

$since = (Get-Date).AddHours(-4)
$lines = Get-Content $log | Where-Object {
    if ($_ -match '^(\S+)\s') {
        try {
            [DateTime]::Parse($matches[1]) -ge $since
        } catch { $false }
    } else { $false }
}
$recent = $lines.Count
$failed = ($lines | Where-Object { $_ -notmatch 'exit=0\t' }).Count

if ($recent -gt 0) {
    Write-Output ""
    Write-Output "-- Session summary --"
    Write-Output "  Bash commands run: $recent"
    Write-Output "  Non-zero exits:    $failed"
    Write-Output "  Full log:          $log"
    Write-Output ""
}

exit 0
