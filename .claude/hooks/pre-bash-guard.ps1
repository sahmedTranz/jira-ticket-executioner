# pre-bash-guard.ps1 — Windows PowerShell version of pre-bash-guard.sh
#
# Claude Code on Windows passes the JSON payload on stdin. We parse with
# ConvertFrom-Json, inspect the command, exit 2 to block.

$ErrorActionPreference = "Stop"

$input_json = [Console]::In.ReadToEnd()
if (-not $input_json) { exit 0 }

try {
    $payload = $input_json | ConvertFrom-Json
} catch {
    exit 0
}

$cmd = $payload.tool_input.command
if (-not $cmd) { exit 0 }

# Rule 1: psql/sqlcmd against prod without approval record
if ($cmd -match '(psql|sqlcmd|mysql).*prod-') {
    $approval_file = ".claude\state\current-approval.json"
    if (-not (Test-Path $approval_file)) {
        Write-Error "BLOCKED: A psql/sqlcmd/mysql command targeting a prod host requires an approval record at $approval_file. None found."
        exit 2
    }
    $approval = Get-Content $approval_file | ConvertFrom-Json
    if (-not $approval.granted) {
        Write-Error "BLOCKED: Approval record exists but is not granted. Refusing prod DB command."
        exit 2
    }
}

# Rule 2: inline UPDATE/DELETE without WHERE
if ($cmd -match '(?i)(UPDATE|DELETE)\s+\S+\s+(SET|FROM)\b' -and $cmd -notmatch '(?i)\bWHERE\b') {
    Write-Error "BLOCKED: Detected an UPDATE/DELETE without a WHERE clause in the shell command."
    Write-Error "Command was: $cmd"
    exit 2
}

# Rule 3: rm -rf / Remove-Item -Recurse on memory/ or .git/
if ($cmd -match '(rm\s+-[a-z]*r[a-z]*f?|Remove-Item.*-Recurse|rmdir\s+/s)\s+.*(memory|\.git)') {
    Write-Error "BLOCKED: Refusing to recursively delete memory/ or .git/."
    exit 2
}

# Rule 4: git push from agent context
if ($cmd -match '\bgit\s+push\b') {
    Write-Error "BLOCKED: git push must be run from your shell, not from an agent session."
    exit 2
}

# Rule 5: curl/wget/Invoke-WebRequest uploading config or env
if ($cmd -match '(curl|wget|Invoke-WebRequest|iwr).*(servers\.config\.yaml|\.env\b)') {
    Write-Error "BLOCKED: Refusing to upload config or env files."
    exit 2
}

exit 0
