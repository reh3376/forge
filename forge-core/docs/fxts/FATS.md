# FATS — Forge API Test Specification

**Framework ID:** FATS
**Full Name:** Forge API Test Specification
**CI Gate:** Hard-fail (merge-blocking)
**Status:** Schema + Runner implemented (v0.1.0)
**Phase:** F11
**MDEMG Analog:** UATS

---

## Purpose

FATS governs API contracts. When a FATS spec declares an endpoint, that endpoint MUST exist and behave exactly as specified. FATS is the primary mechanism for ensuring that every Forge platform service (gateway, registry, context engine, storage, curation, decision support) exposes APIs that are predictable, documented, and enforceable.

## What FATS Governs

| Aspect | What the spec declares | What the runner checks |
|--------|------------------------|------------------------|
| **Endpoint** | Path (e.g., `/v1/health`) | Path format, existence |
| **Method** | HTTP method (GET, POST, etc.) | Valid method enum |
| **Authentication** | Required/optional, allowed schemes | Auth fields present, schemes valid |
| **Request** | Request body schema, headers, query params | Request envelope present |
| **Response** | Success status code, error format, latency | Status code match, structure, timing |
| **Rate Limit** | Requests per minute | Rate limit field present |

## Specs

**Location:** `forge-hub/fxts/fats/` — 26 specs, one per route the hub app serves on its own (platform, Context Engine under `/v1/context`, Schema Registry under `/v1/schemas`). The specs of the REST register and the REST ingest were retired with their routes on 2026-12-13 (FB-123): a module registers and sends records only over gRPC. `forge-hub/tests/api/test_hub_api.py` holds the inventory in both directions: every spec's endpoint is served by the hub, and every served Context Engine and Schema Registry route has a spec (FB-001, 2026-10-22).

## Schema

**Location:** `forge-core/contract/fxts/fats/schema/fats.schema.json`

Top-level fields:

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `spec_version` | string | yes | Schema version (currently `0.1.0`) |
| `endpoint` | string | yes | API path (must start with `/`) |
| `method` | string | yes | HTTP method (GET, POST, PUT, PATCH, DELETE) |
| `authentication` | object | yes | `required: bool`, `schemes: string[]` |
| `request` | object | yes | Request body/params definition |
| `response` | object | yes | `success_status: int`, `error_format: object` |
| `rate_limit` | object | yes | `requests_per_minute: int` |

## Runner

**Location:** `forge-core/src/python/forge_core/fxts/fats/runners/fats_runner.py`
**Class:** `FATSRunner(FxTSRunner)`
**Version:** 0.1.0

### Check Catalog

| Check ID | Spec Ref | What it validates |
|----------|----------|-------------------|
| `fats:spec-version` | `FATS/spec_version` | Spec version is `0.1.0` |
| `fats:endpoint-format` | `FATS/endpoint` | Endpoint starts with `/` |
| `fats:endpoint-match` | `FATS/endpoint` | Spec endpoint matches target |
| `fats:method` | `FATS/method` | Method is in allowed set |
| `fats:authentication` | `FATS/authentication` | `required` and `schemes` fields present |
| `fats:request` | `FATS/request` | Request section exists |
| `fats:response` | `FATS/response` | `success_status` and `error_format` present |
| `fats:rate-limit` | `FATS/rate_limit` | `requests_per_minute` defined |

### Live Checks (optional, `--live` flag)

| Check ID | What it validates |
|----------|-------------------|
| `fats:live-status` | Actual HTTP status matches `success_status` |
| `fats:live-latency` | Response time within `max_latency_ms` |
| `fats:live-connect` | Endpoint is reachable |

### Usage

An API spec's identity is its method and its path (FB-268): `GET /v1/schemas` and `POST /v1/schemas` are two specs. A path that two specs share is refused as an id, with both named; give the method, or the file. Two specs with one method and path are refused by the gate.

```bash
# Static validation (spec-only, no HTTP calls): a spec by its identity, or its file
forge governance run fats "GET /v1/health"
forge governance run fats /v1/health                       # a path only one spec has
forge governance run fats forge-hub/fxts/fats/v1_health.json

# Live validation against a running service
forge governance run fats "GET /v1/health" --live
```

### Programmatic Usage

```python
from forge_core.fxts.fats.runners.fats_runner import FATSRunner

runner = FATSRunner(
    schema_path="governance/fats/schema/fats.schema.json",
    base_url="http://localhost:8000",
)

# Static check
report = await runner.run(target="/v1/health", spec=my_spec_dict)

# Live check
report = await runner.run(target="/v1/health", spec=my_spec_dict, live=True)

if not report.passed:
    for v in report.verdicts:
        if v.status != "PASS":
            print(f"  [{v.status}] {v.check_id}: {v.message}")
```

## Writing a FATS Spec

### Example: Health Endpoint

```json
{
  "spec_version": "0.1.0",
  "endpoint": "/v1/health",
  "method": "GET",
  "authentication": {
    "required": false,
    "schemes": []
  },
  "request": {
    "body": null,
    "query_params": [],
    "headers": []
  },
  "response": {
    "success_status": 200,
    "error_format": {
      "type": "object",
      "properties": {
        "error": { "type": "string" },
        "message": { "type": "string" }
      }
    },
    "max_latency_ms": 500
  },
  "rate_limit": {
    "requests_per_minute": 60
  }
}
```

### Naming Convention

`{service}-{endpoint-slug}.fats.json`

Examples:
- `gateway-health.fats.json`
- `registry-schema-register.fats.json`
- `context-enrich.fats.json`

## Planned Enhancements (Future Versions)

- Variant support (multiple test cases per spec)
- Environment variable resolution (`${FORGE_BASE_URL}`)
- JSONPath body assertions for response validation
- Request/response schema validation against JSON Schema definitions
- Makefile targets: `make test-api`, `make test-api-{spec}`

## Integrity

Every FATS spec carries an FHTS integrity block since 2026-11-18 (D-14, F-4); the 28 specs of that day were stamped and the owner approved all of them that day (two were retired with their routes on 2026-12-13, FB-123). They are thin: none declares a request or response body, and the owner asked for them to be built out (FB-162). The shared runner gives `fats:hash-verified` and `fats:hash-approved` on every run. The schema gained the `integrity` property for this under its existing version; laying out schema versions is FB-151.
