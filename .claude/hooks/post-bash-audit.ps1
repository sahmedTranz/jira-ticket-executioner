# post-bash-audit.ps1 — appends every bash command to local audit log

$ErrorActionPreference = "Continue"

$input_json = [Console]::In.ReadToEnd()
if (-not $input_json) { exit 0 }

try {
    $payload = $input_json | ConvertFrom-Json
} catch {
    exit 0
}

$cmd = $payload.tool_input.command
$exit_code = $payload.tool_response.exit_code
if (-not $exit_code) { $exit_code = "?" }
if (-not $cmd) { exit 0 }

$state_dir = ".claude\state"
if (-not (Test-Path $state_dir)) {
    New-Item -ItemType Directory -Path $state_dir -Force | Out-Null
}

$ts = Get-Date -Format "yyyy-MM-ddTHH:mm:sszzz"
$short_cmd = if ($cmd.Length -gt 200) { $cmd.Substring(0, 200) + "..." } else { $cmd }
"$ts`texit=$exit_code`t$short_cmd" | Out-File -Append -Encoding utf8 "$state_dir\audit.log"

exit 0
