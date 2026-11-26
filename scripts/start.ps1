$ErrorActionPreference = "Stop"

$HostAddr = if ($env:MAAS_HOST) { $env:MAAS_HOST } else { "0.0.0.0" }
$PortNum = if ($env:MAAS_PORT) { $env:MAAS_PORT } else { "8080" }

Write-Host "[maas-gateway] Running Alembic migrations..."
uv run alembic upgrade head
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[maas-gateway] Starting uvicorn on ${HostAddr}:${PortNum}..."
uv run uvicorn maas_gateway.main:create_app --factory --host $HostAddr --port $PortNum
