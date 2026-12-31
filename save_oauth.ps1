# Save complete credential pairs from the current terminal (Windows DPAPI).
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'oauth_config.ps1')
try {
    $values = Read-AgentForgeOAuth
    $count = 0
    foreach ($provider in @('GOOGLE','GITHUB')) {
        $idKey = "AGENTFORGE_${provider}_CLIENT_ID"
        $secretKey = "AGENTFORGE_${provider}_CLIENT_SECRET"
        $id = [Environment]::GetEnvironmentVariable($idKey,'Process')
        $secret = [Environment]::GetEnvironmentVariable($secretKey,'Process')
        if ($id -and $secret) {
            $values[$idKey] = ConvertFrom-SecureString (ConvertTo-SecureString $id -AsPlainText -Force)
            $values[$secretKey] = ConvertFrom-SecureString (ConvertTo-SecureString $secret -AsPlainText -Force)
            $count++
            Write-Host "$provider OAuth pair prepared."
        } elseif ($id -or $secret) {
            Write-Warning "$provider incomplete; previous saved pair retained."
        } else {
            Write-Host "$provider pair not set in this terminal; previous saved pair retained."
        }
    }
    if ($count -eq 0) {
        Write-Host 'No complete OAuth credential pairs found in this terminal. Nothing changed.'
        exit 1
    }
    $folder = Split-Path -Parent $script:OAuthFile
    New-Item -ItemType Directory -Path $folder -Force | Out-Null
    $temp = Join-Path $folder ("oauth-" + [guid]::NewGuid().ToString() + ".tmp")
    try {
        $values | ConvertTo-Json | Set-Content -LiteralPath $temp -Encoding UTF8
        Move-Item -LiteralPath $temp -Destination $script:OAuthFile -Force
    } finally {
        if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp -Force }
    }
    Write-Host 'OAuth settings saved for this Windows user, outside the project folder.'
} catch {
    Write-Host 'Could not save OAuth settings. Existing configuration was not intentionally changed.'
    exit 1
}
