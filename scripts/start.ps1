$ErrorActionPreference = "Stop"

if (Test-Path ".env") {
    Get-Content ".env" | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith("#") -and $line.Contains("=")) {
            $parts = $line -split "=", 2
            $name = $parts[0].Trim()
            $val = $parts[1]
            if ($val -match '^\s*#') {
                $val = ""
            } elseif ($val.Contains(" #")) {
                $val = ($val -split " #", 2)[0]
            }
            $val = $val.Trim()
            if ($name -and $val -and -not [Environment]::GetEnvironmentVariable($name, "Process")) {
                [Environment]::SetEnvironmentVariable($name, $val, "Process")
            }
        }
    }
}

$HostAddr = if ($env:MAAS_HOST) { $env:MAAS_HOST } else { "0.0.0.0" }
$PortNum = if ($env:MAAS_PORT) { $env:MAAS_PORT } else { "8080" }

Write-Host "[maas-gateway] Running Alembic migrations..."
uv run alembic upgrade head
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[maas-gateway] Starting uvicorn on ${HostAddr}:${PortNum}..."
uv run uvicorn maas_gateway.main:create_app --factory --host $HostAddr --port $PortNum
