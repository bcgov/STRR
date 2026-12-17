# Runbook: strr-api

Flask backend for STRR. Source: `strr-api/`.

## Health checks

| Endpoint | Behavior |
|----------|----------|
| `GET /ops/healthz` | Runs `SELECT 1` against the database. Returns **500** if DB is unavailable. |
| `GET /ops/readyz` | Always **200**; it does **not** verify the database or downstream dependencies. |

**Operational note:** If Kubernetes/Cloud Run readiness uses only `readyz`, pods may be marked ready while the DB is down. Prefer `healthz` for meaningful liveness when troubleshooting.

**Code reference:** `strr-api/src/strr_api/resources/ops.py`

## Configuration

- Primary config: `strr-api/src/strr_api/config.py`
- **URL pair pattern:** Many services are built from `*_URL` + `*_VERSION` (e.g. `AUTH_SVC_URL`, `PAYMENT_SVC_URL`, `LEGAL_SVC_URL`). Omitting either yields wrong or empty endpoints.
- Vault mapping (GCP): `strr-api/devops/vaults.gcp.env`
- Local sample: `strr-api/.env.sample`

### External service timeouts (typical)

| Setting | Notes |
|---------|--------|
| `PAY_API_TIMEOUT` | Default 20s |
| `AUTH_SVC_TIMEOUT` | Default 20s |
| `LTSA_API_TIMEOUT` | Per config |
| `GEOCODER_API_TIMEOUT` | Per config |
| `CONNECT_TIMEOUT` | 60s in `rest_service` |

## Error handling

- Global handlers: `strr-api/src/strr_api/common/error.py`; JSON `{"message": "..."}`.
- Custom exceptions: `strr-api/src/strr_api/exceptions/exceptions.py` (`ValidationException`, `AuthException`, `ExternalServiceException` → often **502**, etc.).
- API error text enum: `ErrorMessage` in `strr-api/src/strr_api/enums/enum.py`.

## Database migrations

- Alembic revisions: `strr-api/migrations/versions/`
- When `POD_NAMESPACE == "migration"`, the app factory registers **only** Flask-Migrate (no normal HTTP routes) (`strr-api/src/strr_api/__init__.py`).
- Runtime and Flask migrations use the shared Cloud SQL Python Connector with pg8000; migration mode selects `DATABASE_MIGRATION_USERNAME`.
- The migration job's runtime identity must match `DATABASE_MIGRATION_USERNAME` for automatic IAM database authentication.
- Standalone Alembic (no Flask context) uses `DATABASE_URL` with `NullPool` in `migrations/env.py`.
- Optional ownership handoff: set `DATABASE_OWNER_ROLE` so online Alembic migrations run with that DB role and new objects are owned by it. The migration user must be able to `SET ROLE`, and that role needs schema create privileges.
- `update_db.sh` selects migration mode before running `flask db upgrade`. Verify the existing job's image, command, attached identity and IAM/owner-role settings before rollout; building the API image alone does not configure that job.
- Alembic's concurrent-index migrations require explicit autocommit blocks. For pg8000 only, the migration connection ends the hidden transaction opened by Alembic's isolation-level query before entering those blocks. Ordinary migration transactions still roll back on failure; the API engine's transaction behavior is unchanged.

## Scaling (prod)

From `strr-api/devops/gcp/clouddeploy.yaml` (typical): prod may set **`max-scale: "10"`** and **`container-concurrency: "20"`**. Confirm in the current file for your environment.

## Logging

- **Format:** Plain text (`%(asctime)s - %(name)s - %(levelname)s in %(module)s:%(filename)s:%(lineno)d - %(funcName)s: %(message)s`)
- **Logger names:** `api`, `strr_api` (Flask app logger)
- **No application correlation/request IDs** in code. Use Cloud Run request logs and timestamps for correlation.

### GCP Cloud Logging: strr-api

**All API errors:**

```text
resource.type="cloud_run_revision"
resource.labels.service_name="strr-api"
textPayload=~" - ERROR in "
```

**500 / uncaught exceptions:**

```text
resource.type="cloud_run_revision"
resource.labels.service_name="strr-api"
textPayload=~"Uncaught exception"
```

**DB connection failures during health check (/ops/healthz):**

```text
resource.type="cloud_run_revision"
resource.labels.service_name="strr-api"
textPayload=~"(DB connection failed|DB connection pool unhealthy)"
severity="ERROR"
```

**External service timeouts (Pay API, Auth, LTSA, Geocoder):**

```text
resource.type="cloud_run_revision"
resource.labels.service_name="strr-api"
textPayload=~"(ConnectionError|ConnectTimeout|ReadTimeout|ExternalServiceException)"
```

**Migration pod logs:**

```text
resource.type="cloud_run_revision"
resource.labels.service_name="strr-api"
textPayload=~"(alembic|migration|upgrade)"
```

Adjust `resource.labels.service_name` if your Cloud Run service name differs.

## SQL: general investigation (strr-db)

**Application by application number:**

```sql
SELECT id, application_number, type, registration_type, status,
       invoice_id, payment_status_code, payment_completion_date, payment_account,
       registration_id, application_date, decision_date, is_set_aside,
       submitter_id, reviewer_id, created, modified
FROM application
WHERE application_number = '<APP_NUMBER>';
```

**Recent events for an application:**

```sql
SELECT e.id, e.event_type, e.event_name, e.details,
       e.created_date, e.visible_to_applicant,
       u.username AS event_user
FROM events e
LEFT JOIN users u ON e.user_id = u.id
WHERE e.application_id = (SELECT id FROM application WHERE application_number = '<APP_NUMBER>')
ORDER BY e.created_date DESC;
```

**Registration by registration number:**

```sql
SELECT r.id, r.registration_number, r.registration_type, r.status,
       r.start_date, r.expiry_date, r.noc_status, r.sbc_account_id,
       r.cancelled_date, r.provisional_extension_applied,
       u.username AS owner, rv.username AS reviewer
FROM registrations r
LEFT JOIN users u ON r.user_id = u.id
LEFT JOIN users rv ON r.reviewer_id = rv.id
WHERE r.registration_number = '<REG_NUMBER>';
```

**Stuck in PAYMENT_DUE > 24h:**

```sql
SELECT application_number, invoice_id, payment_status_code,
       application_date, created, modified
FROM application
WHERE status = 'PAYMENT_DUE'
  AND application_date < NOW() - INTERVAL '24 hours'
ORDER BY application_date;
```

**Auto-approval records:**

```sql
SELECT aar.id, aar.record, aar.creation_date
FROM auto_approval_records aar
JOIN application a ON aar.application_id = a.id
WHERE a.application_number = '<APP_NUMBER>';
```

**LTSA records:**

```sql
SELECT l.id, l.record, l.creation_date
FROM ltsa l
JOIN application a ON l.application_id = a.id
WHERE a.application_number = '<APP_NUMBER>';
```

## Registration Query API (`POST /registrations:query`)

The Registration Query API provides system-to-system bulk synchronization (Change Data Capture / CDC) and targeted lookup for active and historical registration records across `HOST`, `PLATFORM`, and `STRATA_HOTEL` types. It serves the Ministry of Finance data exchange (Inter-Ministry Sharing Agreement / ISA) and authorized portal consumers.

### Endpoint URLs & Routing

All routes dispatch to `query_registrations` in `strr-api/src/strr_api/resources/registrations.py` (supporting both `POST` and `QUERY`):
- `POST /registrations:query` (Canonical custom verb per Google API Design Guide)
- `POST /registrations/:query`
- `POST /registrations/query` (Standard REST path in OpenAPI 3.0.3)
- `POST /v1/registrations:query`
- `POST /v1/registrations/:query`
- `POST /v1/registrations/query`

Projected `unitDetails` fields (for `HOST` registrations) include: `propertyType` (`PropertyType.name`, e.g. `CONDO_OR_APT`), `ownershipType`, `rentalUnitSpaceType`, `hostResidence`, `isUnitOnPrincipalResidenceProperty`, `numberOfRoomsForRent`, `parcelIdentifier`, `businessLicense`, `businessLicenseExpiryDate`, `blExemptReason`, `strataHotelRegistrationNumber`, `prExemptReason`, `strataHotelCategory`, `jurisdiction`, `prRequired`, `blRequired`, `rentalUnitSetupOption`, and `hostType`.

### Architecture & Request Flow

```mermaid
sequenceDiagram
    autonumber
    actor Consumer as External Client<br/>(e.g., Ministry of Finance / Data Portal)
    participant Apigee as Apigee API Gateway<br/>(sandbox / test / api.connect.gov.bc.ca)
    participant Keycloak as Keycloak OIDC Provider<br/>(loginproxy.gov.bc.ca)
    participant CloudRun as strr-api<br/>(Cloud Run Service)
    participant CloudSQL as Cloud SQL<br/>(PostgreSQL Database)

    Consumer->>Apigee: POST /strr/v1/registrations:query<br/>x-apikey: <api-key>, body: { updatedSince, cursor, limit }
    Apigee->>Apigee: Validate API key & SpikeArrest quota (20 req/s)
    Apigee->>Keycloak: Exchange API key credentials for M2M JWT
    Keycloak-->>Apigee: JWT (scopes: strr.registrations:export, strr.registrations.pii:read)
    Apigee->>CloudRun: POST /registrations:query<br/>Authorization: Bearer <jwt>, Payload JSON
    CloudRun->>CloudRun: Validate JSON schema & JWT OAuth 2.0 scopes
    CloudRun->>CloudRun: Verify opaque cursor HMAC signature & scopeHash
    CloudRun->>CloudSQL: CDC union query on ix_registrations_updated_date & *_history_changed<br/>ORDER BY max_changed ASC, registration_id ASC LIMIT :limit + 1
    CloudSQL-->>CloudRun: Rows (Registration + eager-loaded sub-entities)
    CloudRun->>CloudRun: Project & serialize snapshots, mask PII if lacking scope
    CloudRun->>CloudRun: Generate nextCursor with HMAC-SHA256 signature
    CloudRun-->>Apigee: 200 OK { items: [...], nextCursor: "..." | null }
    Apigee-->>Consumer: 200 OK JSON response
```

### Authorization & OAuth 2.0 Scopes

Enforced strictly via OAuth 2.0 `scope` claims in `strr-api/src/strr_api/resources/registrations.py` and `UserContext` (`strr-api/src/strr_api/utils/user_context.py`). Keycloak roles alone without these scopes are rejected with **403 Forbidden**:

| OAuth 2.0 Scope (`OAuthScope`) | Purpose | Behavior if Missing |
|--------------------------------|---------|---------------------|
| `strr.registrations:export` | Authorizes unbounded CDC synchronization feeds (`POST /registrations:query` without `registrationNumbers`, and `POST /applications:query`). Also satisfies `strr.registrations:read`. | **403 Forbidden** on CDC sync or application query. |
| `strr.registrations.pii:read` | Authorizes unmasked tax and personal identity fields (`socialInsuranceNumber`, `dateOfBirth`). | Fields returned as `null` (privacy minimized). |
| `strr.registrations:read` | Authorizes targeted lookups using `registrationNumbers`. | **403 Forbidden** on targeted lookup (unless caller holds `strr.registrations:export`). |

### Keyset Cursor Pagination & Security

- **Pagination Key & Effective Watermark:** CDC synchronization aggregates changes across `registrations` and history tables (`registrations_history`, `rental_properties_history`, `platform_registration_history`, `platforms_history`, `strata_hotel_registration_history`, `strata_hotels_history`) and orders by `(max_changed ASC, registration_id ASC)` to prevent skip-scan penalties and page drift during active updates. `updatedDate` in each returned registration snapshot reflects this effective `max_changed` timestamp (so `item.updatedDate >= updatedSince` always holds when polling CDC feeds), and naive timestamps in `updatedSince` or the cursor are normalized to naive UTC before querying.
- **Consumer Lookback & Mutation Invariants:** Because `updated_date`/`changed`/`modified` are stamped before PostgreSQL commits, CDC consumers must use a lookback overlap exceeding the sum of the maximum expected concurrent write-transaction duration and full multi-page scan duration (e.g., at least `60s`: `updatedSince = last_watermark - lookback`) and upsert idempotently by `registrationNumber`. If strict transaction/scan duration bounds cannot be guaranteed — or to reconcile hard deletes and out-of-band SQL fixes — consumers must also schedule periodic full reconciliation (omitting `updatedSince`). Raw-SQL data migrations mutating `registrations` must update `updated_date` / `registrations_history.changed`; hard deletes do not emit tombstones.
- **Cursor Structure:** Opaque two-part token: `<base64url_payload>.<base64url_hmac_sha256>`.
  - `version`: integer format version (currently `1`).
  - `position`: `{"changed": "...", "registrationId": 12345}` for CDC sync, `{"offset": 100}` for targeted registration lookup, or `{"modified": "...", "applicationId": 12345}` for application query.
  - `expiresAt`: UTC ISO timestamp (TTL: **7 days**, `CURSOR_TTL_DAYS = 7`).
  - `scopeHash`: 16-char SHA-256 hex digest of normalized filter parameters.
- **Signature Secret:** `SECRET_KEY` from Flask configuration. If a cursor is tampered, expired, or its `scopeHash` does not match incoming parameters, the request is rejected with **400 Bad Request**.

### Cloud Logging Queries: Registration & Application Query

**Validation or cursor errors (HTTP 400):**
```text
resource.type="cloud_run_revision"
resource.labels.service_name="strr-api"
textPayload=~"(Registration|Application) query validation error"
```

**Unhandled query exceptions (HTTP 500):**
```text
resource.type="cloud_run_revision"
resource.labels.service_name="strr-api"
textPayload=~"(Unhandled error in registration query|Error executing application query)"
```

### SQL: Investigation & CDC Diagnostics

**Check registration updates in a given time window:**
```sql
SELECT id, registration_number, registration_type, status,
       updated_date, start_date, expiry_date
FROM registrations
WHERE updated_date >= '2026-09-01 00:00:00'
ORDER BY updated_date ASC, id ASC
LIMIT 50;
```

**Verify CDC and application keyset index status:**
```sql
SELECT schemaname, tablename, indexname, indexdef
FROM pg_indexes
WHERE (tablename = 'registrations' AND indexname LIKE '%updated_date%')
   OR (tablename = 'application' AND indexname LIKE 'ix_application_query_%')
ORDER BY tablename, indexname;
```

**Inspect application history for a specific registration:**
```sql
SELECT a.id, a.application_number, a.type, a.status,
       a.application_date, a.decision_date, a.created, a.modified
FROM application a
WHERE a.registration_id = (
    SELECT id FROM registrations WHERE registration_number = '<REG_NUMBER>'
)
ORDER BY a.application_date ASC;
```

## Application Query API (`POST /applications:query`)

To support longitudinal and renewal tracking without inflating `POST /registrations:query` snapshots, `POST /applications:query` (`REGBACKLOG-466`) exposes paginated submitted historical and renewal applications.

### Endpoint URLs & Routing

All routes dispatch to `query_applications` in `strr-api/src/strr_api/resources/application.py` (supporting both `POST` and `QUERY`):
- `POST /applications:query`
- `POST /applications/:query`
- `POST /applications/query`
- `POST /v1/applications:query`
- `POST /v1/applications/:query`
- `POST /v1/applications/query`

### Request & Behavior

- **Authorization:** Requires OAuth 2.0 scope `strr.registrations:export` (evaluated before payload schema validation; returns **403 Forbidden** otherwise).
- **Status & Registration Filtering:** Unsubmitted `DRAFT` applications are always excluded (`status <> 'DRAFT'`). `hasRegistration` defaults to `true` (`registration_id IS NOT NULL`, served by partial composite index `ix_application_query_linked_modified_id`); set `hasRegistration: false` to include unlinked submitted applications (served by `ix_application_query_submitted_modified_id`).
- **Incremental CDC (`updatedSince`), Timezone & Keyset Pagination:** Polls against `COALESCE(BaseModel.modified, BaseModel.created)` (`Application` has no `updated_date` column) using `(COALESCE(modified, created) ASC, id ASC)` keyset seek (`LIMIT limit + 1`), eager-loaded `joinedload(Application.registration)`, and HMAC-SHA256 cursor tokens bound to a `scopeHash` (7-day TTL, `CURSOR_TTL_DAYS = 7`). `BaseModel.created`/`modified` and `ApplicationService` store and normalize naive UTC timestamps unconditionally (matching `Registration.updated_date` and `*_history.changed`, eliminating server-timezone and DST fall-back ambiguity). Historical and new rows rely on the STRR Cloud Run / Cloud SQL `TZ=UTC` deployment invariant (no timezone migration is performed; run full reconciliation if testing against non-UTC local dev fixtures). Consumers must poll with a lookback overlap exceeding the sum of the maximum expected concurrent write-transaction duration and full multi-page scan duration (e.g., at least 60s) and upsert idempotently by `applicationNumber`, and run periodic full reconciliation (omitting `updatedSince`) whenever strict duration bounds cannot be guaranteed; raw-SQL migrations mutating `application` must update `modified`, and hard deletes do not emit tombstones.
- **Projected Item Fields:** `applicationNumber`, `registrationId`, `registrationNumber`, `applicationDate`, `updatedDate`, `applicationType` (`registration` | `renewal`), `status`, and `unitDetails` (fixed 15-field typed projection of `application_json`, or `null` when absent).
