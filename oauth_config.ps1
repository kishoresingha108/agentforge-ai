# Windows-only OAuth configuration. Never prints credential values.
$ErrorActionPreference = 'Stop'
$script:OAuthFile = Join-Path $env:LOCALAPPDATA 'AgentForge\oauth.json'

function Read-AgentForgeOAuth {
    $values = @{}
    if (Test-Path -LiteralPath $script:OAuthFile) {
        $json = Get-Content -LiteralPath $script:OAuthFile -Raw | ConvertFrom-Json
        foreach ($property in $json.PSObject.Properties) {
            $values[$property.Name] = [string]$property.Value
        }
    }
    return $values
}

function Import-AgentForgeOAuth {
    $saved = Read-AgentForgeOAuth
    foreach ($provider in @('GOOGLE','GITHUB')) {
        $idKey = "AGENTFORGE_${provider}_CLIENT_ID"
        $secretKey = "AGENTFORGE_${provider}_CLIENT_SECRET"
        # Do not mix half of an environment pair with half of a stored pair.
        $id = [Environment]::GetEnvironmentVariable($idKey,'Process')
        $secret = [Environment]::GetEnvironmentVariable($secretKey,'Process')
        if ($id -and $secret) { continue }
        if ($id -or $secret) {
            Write-Warning "$provider has incomplete environment configuration; supply both values."
            continue
        }
        if ($saved.ContainsKey($idKey) -and $saved.ContainsKey($secretKey)) {
            try {
                $newId = [System.Net.NetworkCredential]::new('', (ConvertTo-SecureString $saved[$idKey])).Password
                $newSecret = [System.Net.NetworkCredential]::new('', (ConvertTo-SecureString $saved[$secretKey])).Password
                [Environment]::SetEnvironmentVariable($idKey,$newId,'Process')
                [Environment]::SetEnvironmentVariable($secretKey,$newSecret,'Process')
                Write-Host "$provider OAuth configuration loaded."
            } catch { Write-Warning "$provider saved credentials could not be decrypted for this Windows user." }
        }
    }
}
