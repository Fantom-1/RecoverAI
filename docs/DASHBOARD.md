# RA-23 Dashboard and developer experience

## Decision

Maintain the bundled local-first dashboard served by FastAPI, rather than introduce
a frontend build pipeline for this checkpoint. The original RecoverAI design uses
a compact project sidebar, clear hierarchy, light/dark system preference and
responsive layouts. It has no external fonts, scripts, images or analytics.
This is an intentional deviation from the SRS's proposed React stack; the user
workflow and authenticated API stay portable. Reconsider a separate frontend if
the graph/interaction requirements outgrow the dependency-free UI.

## User flow

1. Owner token connects to the local workspace (in memory, not local storage).
2. Create or select a project. All five supported integration routes are available.
3. Create an ingestion token, copy it into a secret manager or local environment,
   follow the framework-specific install/wrapper guidance and run the doctor check.
   LangGraph snippet observes only by default; native recovery requires explicit
   checkpoint configuration and an application worker. OTLP accepts HTTP JSON.
4. Refresh after a run. Reported lifecycle badges, search and status filter apply
   only to the loaded runs; select Load more to expand the dataset.
5. Select an execution. Review actual graph attempts and reported dependencies,
   node events, redacted error fields and opaque checkpoint references.
6. Review the deterministic diagnosis; AI assistance is optional and consent-gated.
7. Approve only when existing deterministic policy and registered worker provide
   matching evidence. Verify recovery lineage, audit history or reconcile an
   unresolved worker. These routes are unchanged.

## Summary API

GET /api/executions?project_id=...&summary=true&limit=25

The existing items and next_cursor fields remain unchanged, including ID-based
pagination. Opt-in summaries align with items and contain execution ID, reported
status, framework, run-start timestamp and event count (or span count).
The owner-scoped query aggregates only the requested page and never returns
full events, state or secret metadata. Contradictory lifecycle markers or
mixed framework names produce unknown; OTLP has observed status rather than
a verified terminal outcome. Summary statuses are not trace integrity or policy
decisions. The detailed projection remains authoritative. No DB migration.

Metrics and text search intentionally cover loaded executions only, not all
historical runs. No fabricated analytics or fake state. Full project-wide
filtered queries, richer graph layouts and time-series analytics are future work.

## Acceptance and failure routes

- Backwards compatible pagination and cross-owner/ingestion credential denial.
- Correct lifecycle summary and OTLP observation-only behavior.
- Project switching clears prior credentials and run details; failed detail
  fetch hides controls instead of showing stale approval.
- Browser verification of filters, node details, checkpoint refs and Pydantic
  onboarding, plus existing approval, lineage, uncertain dispatch and provider flows.
- Mobile layout no horizontal overflow at 390 px; keyboard focus and native controls.
- Both Python versions, PostgreSQL, Compose packages and dependency audit must pass.
- Failed CI is a fix-forward checkpoint; stable main remains intact.
- No claim of user-study usability, full-history analytics or raw state access.
