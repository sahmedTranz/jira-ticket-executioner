# pre-write-guard.ps1 — Windows PowerShell version of pre-write-guard.sh

$ErrorActionPreference = "Stop"

$input_json = [Console]::In.ReadToEnd()
if (-not $input_json) { exit 0 }

try {
    $payload = $input_json | ConvertFrom-Json
} catch {
    exit 0
}

$file_path = $payload.tool_input.file_path
if (-not $file_path) { $file_path = $payload.tool_input.path }

$content = $payload.tool_input.content
if (-not $content) { $content = $payload.tool_input.new_str }
if (-not $content) { $content = "" }

# Rule 1: never write to .env (except .env.example)
if ($file_path -match '\.env$' -or $file_path -match '\.env\.[^.]+$') {
    if ($file_path -notmatch '\.example$') {
        Write-Error "BLOCKED: Refusing to write to $file_path. Edit .env.example instead."
        exit 2
    }
}

# Rule 2: never write *.pem, *.key, *.token
if ($file_path -match '\.(pem|key|token)$') {
    Write-Error "BLOCKED: Refusing to write a credential file ($file_path)."
    exit 2
}

# Rule 3: refuse plaintext passwords in servers.config.yaml
if ($file_path -match 'servers\.config\.yaml$' -and $file_path -notmatch 'servers\.config\.example\.yaml$') {
    if ($content -match '(?i)password\s*[:=]\s*["'']?[^$\s][^"\s''.]{6,}') {
        Write-Error "BLOCKED: Detected plaintext password in $file_path. Use secret_ref instead."
        exit 2
    }
}

# Rule 4: detect AWS keys and JWTs in content
if ($content -match 'AKIA[0-9A-Z]{16}') {
    Write-Error "BLOCKED: Content contains what looks like an AWS access key (AKIA...)."
    exit 2
}
if ($content -match 'eyJ[a-zA-Z0-9_-]+\.eyJ[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+') {
    Write-Error "BLOCKED: Content contains what looks like a JWT token."
    exit 2
}
if ($content -match '(?i)Password=[^;]{8,};.*Server=') {
    Write-Error "BLOCKED: Content contains what looks like a SQL connection string with password."
    exit 2
}

exit 0
