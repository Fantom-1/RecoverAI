# RecoverAI interface design direction

Status: Accepted product direction; implementation after the remaining core release-preparation
engineering gates. Preserve a functional, tested dashboard in the meantime.

## Experience goals

The user requested a Cloudflare-dashboard-inspired experience and Apple-inspired design principles:
clarity, consistent hierarchy, minimal friction, and attention to interaction details. Use these
as references for information architecture and usability, not as templates to reproduce. RecoverAI
must have its own brand, typography, colors, iconography, components and responsive layouts.

Build the interface for developers who need to act on a failure quickly. The dashboard must reduce
cognitive load without hiding evidence or making a consequential recovery action ambiguous.

## Navigation and screen structure

- Persistent, collapsible left navigation: Overview, Executions, Recoveries, Integrations, Settings.
- Project/workspace switcher, search and contextual actions where they save time.
- Overview: agent health, unresolved failures, recent executions and actionable recovery queue.
- Execution detail: graph/timeline and status; selection opens contextual node evidence, checkpoint
  reference, diagnosis and suggested next action. Keep details accessible without navigating away.
- Recovery: clearly distinguish proposed, awaiting approval, dispatched, verified, rejected,
  stale, blocked and unresolved states. Preserve original/child execution lineage.
- Integrations: copy-ready setup instructions and verified connection status. Make onboarding
  actionable, with a first observed run as the success criterion.
- Settings: token lifecycle and privacy/retention controls as the backend supports them.

## Interaction and visual principles

- Neutral surfaces, purposeful accent color, readable type scale and restrained use of borders.
- Prefer a stable information hierarchy and data density over decorative elements. Use a clear
  status label plus icon/color, never color alone. Distinguish observation-only traces from recoverable
  ones and do not advertise an unavailable action.
- Progressive disclosure: default to the actionable failure summary, with full evidence one step
  away. Explain why a recovery is blocked. Approval must show effects and checkpoint compatibility,
  require an explicit decision, and never bypass the deterministic backend safety policy.
- Clear loading, empty, offline, partial-trace, permission-denied and network-error states. Retain safe
  user context on refresh; never store owner tokens in localStorage or expose them in URLs.
- Support keyboard navigation, visible focus, reduced motion, mobile layout and WCAG 2.2 AA
  contrast targets. Prefer fast, purposeful interactions rather than gratuitous animation.
- Achieve a distinct visual identity. Do not use Cloudflare or Apple logos, proprietary styling
  assets, or reproduce either company's exact interface.

## Acceptance gates for the frontend pass

1. A new developer can connect an existing LangGraph app, find its failure and review a recovery
   without documentation beyond in-product setup guidance.
2. The five-minute onboarding target is evaluated with at least five independent developer trials;
   report completion rate, time-to-first-event and time-to-first-approved-recovery, not assumptions.
3. All real API and native recovery browser smoke paths remain green; no fake execution data is
   used as the only implementation. Include accessibility and responsive-layout checks.
4. Recovery actions show their prerequisites, disabled reasons and audit history, and the dashboard
   cannot bypass approval, credential scope, checkpoint validation or idempotency protections.
5. The interface is visually distinct, consistent and usable without a large client bundle. Measure
   loading performance and interaction latency on a normal device before setting release claims.

## Implementation order

Complete the reproducible deployment, crash reconciliation, developer setup, security and native
adapter gates first. Then perform the full dashboard design pass, usability validation and release
review. Low-risk usability fixes remain permitted during core engineering; a large visual rewrite
must not displace safety and integration work.
