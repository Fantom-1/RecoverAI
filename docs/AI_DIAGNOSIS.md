# RA-21: Optional multi-provider AI-assisted diagnosis

RecoverAI works without API keys. With explicit server opt-in, an owner can
choose one of three direct provider integrations per execution. Provider output
is advisory only, never a prerequisite for diagnosis or recovery.

## Setup

Set RECOVERAI_AI_DIAGNOSIS=1 on the **RecoverAI server**, not the agent SDK.
Provide any one, two or all three keys through your shell, deployment secret
manager or a private .env used by Docker Compose. Do not commit .env or paste
secrets into the dashboard, command arguments, issue trackers or logs.

| Provider | Key environment variable | Optional model override | Default model |
|---|---|---|---|
| Google Gemini (AI Studio Developer API) | GEMINI_API_KEY (or GOOGLE_API_KEY) | RECOVERAI_GOOGLE_MODEL | gemini-3.8-flash |
| OpenAI | OPENAI_API_KEY | RECOVERAI_OPENAI_MODEL | gpt-6.1-terra |
| Anthropic Claude | ANTHROPIC_API_KEY | RECOVERAI_ANTHROPIC_MODEL | claude-haiku-5-5 |

Example private .env template (replace only the placeholders for your providers):

    RECOVERAI_AI_DIAGNOSIS=1
    GEMINI_API_KEY=
    OPENAI_API_KEY=
    ANTHROPIC_API_KEY=
    RECOVERAI_AI_MAX_CALLS=50

Compose reads .env and passes the values to the server; recreate the API
container after a change. For a direct local server, supply the environment
through your shell or secret manager and restart recoverai serve. The CLI does
not implicitly load dotenv files. Model defaults are configuration choices and
may change in availability or pricing; override with a supported text model
from your provider account. No keys are required for deterministic diagnosis.

## Using it

1. Open a failed execution. The original deterministic diagnosis appears immediately.
2. Select a configured provider under AI-assisted diagnosis.
3. Click Run AI diagnosis and confirm the data-sharing notice.
4. Inspect the suggested investigation priorities, supporting local event IDs,
   and reported token usage. Recovery continues through the existing worker,
   evidence, approval and claim protocol.

API: GET /api/diagnosis/providers lists configured provider names/model IDs
for authenticated owners. POST /api/executions/{id}/diagnose/assist?project_id=...
requires an owner credential and JSON {"provider":"google","consent":true}.
Allowed selections are google, openai, anthropic. The response contains the
unchanged deterministic diagnosis and a separate assisted result. A fallback
has a fixed reason code, never a raw upstream error. Neither API accepts API
keys, arbitrary hosts, model overrides or text prompts from browser callers.

## Safety and privacy architecture

- Fixed HTTPS origins, no redirects/proxy inheritance, no external SDK telemetry.
  Provider keys are sent only in the selected provider's authentication header.
- The request contains only deterministic failure categories, confidence,
  trace status/integrity, and synthetic evidence aliases (e1, e2, ...), plus
  locally authored candidate hypotheses/checks. It excludes raw node names,
  event IDs, input/output payloads, state values, project identifiers, timestamps,
  checkpoint IDs, exception text, and user secrets. The provider still receives
  the derived diagnostic facts and may process/retain them under its own policies.
- The model chooses one or two category-specific hypothesis IDs and supporting
  aliases. Strict local validation rejects invented refs, duplicate keys,
  unrelated categories, insufficient retry evidence, arbitrary prose, execution
  authority, and fields outside the contract. Local templates render possible
  explanations and read-only investigation steps; these are hypotheses, not facts.
- Model outputs cannot override failure_type, trace integrity, native eligibility,
  approval, effect validation, dispatch, or post-recovery verification.
- One outbound request per explicit action, at most 1024 output tokens, 128 KiB
  response size, 12-second socket timeout, 2 concurrent calls, 6 calls/minute
  and 50 attempted calls per process by default (RECOVERAI_AI_MAX_CALLS).
  These are in-process request limits, not a durable monetary budget; restarts
  reset them and providers may charge for failed requests. Use provider-side spend
  limits. There is no automated retry or fallback to a different provider.
- Provider errors, missing keys, no failure evidence, invalid responses and
  quota exhaustion leave the baseline diagnosis available. Never log raw
  provider responses or credentials. Token counts are reported when available;
  no speculative cost estimate is made.

This is a self-hosted, local-first feature with server-scoped credentials.
Do not switch it on in untrusted shared/public multi-tenant deployments; owner
accounts on one server can use the same configured keys. Per-project secret
vaults, persistent quotas, live-provider quality benchmarking and billing
accounting are deferred. The provider request has no tools or code execution.
OpenAI requests set store=false; this is not a blanket promise of zero retention.

## Verification

Offline provider fixtures exercise the three wire formats without real keys,
including malformed or rejected output, fabricated references, incorrect
categories, retry reference coverage, quota exhaustion, redaction, owner scope,
consent and fallback. Browser CI uses synthetic provider responses and verifies
selection of all three options. The RA-20 deterministic evaluation remains
unchanged. A live smoke test requires the operator's own credentials and
explicit action; no live provider interoperability or diagnosis quality is
claimed by the offline fixtures.

## API references

- OpenAI Responses: https://developers.openai.com/api/reference/resources/responses/methods/create
- Google Gemini generateContent: https://ai.google.dev/api/generate-content
- Anthropic Messages: https://platform.claude.com/docs/en/api/messages/create
