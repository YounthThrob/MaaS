## ADDED Requirements

### Requirement: Production Deployment Topology and Readiness Probe (NFR Deployment Elasticity)
The system SHALL support switching between All-in-One SQLite/in-memory and production PostgreSQL/Redis topologies via `MAAS_*` environment variables, provide a `/health/ready` readiness probe verifying database connectivity, and ship containerized deployment manifests (`Dockerfile` and `docker-compose.yml`).

#### Scenario: Readiness probe succeeds when database is reachable
- **GIVEN** a running MaaS Gateway connected to its configured database
- **WHEN** a client or container orchestrator calls `GET /health/ready`
- **THEN** the gateway returns HTTP `200` with `{"status": "ready", "database": "ok"}` and `X-Maas-Trace-Id`

#### Scenario: Database engine applies pooling options for PostgreSQL URLs without breaking SQLite
- **GIVEN** `MAAS_DATABASE_URL` is configured with `postgresql+asyncpg://...` and `MAAS_DB_POOL_SIZE=20`
- **WHEN** the async engine factory builds engine kwargs
- **THEN** PostgreSQL pooling parameters (`pool_size`, `max_overflow`, `pool_pre_ping`) are enabled, whereas `sqlite+aiosqlite://` URLs omit incompatible pool kwargs

#### Scenario: Docker Compose manifest defines PostgreSQL, Redis, and Gateway services without hardcoded secrets
- **GIVEN** the repository `docker-compose.yml` and `Dockerfile`
- **WHEN** parsed and validated
- **THEN** `docker-compose.yml` defines `postgres`, `redis`, and `gateway` services with healthchecks and env-based secret injection, and `Dockerfile` runs as a non-root user
