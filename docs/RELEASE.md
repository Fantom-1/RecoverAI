# RA-24: beta candidate and release checklist

Candidate version: **0.1.0b1**. This version is a local-first engineering
preview, not a published package or a production service. Build from a clean
checkout. CI builds the source archive with pinned build tools and builds the
wheel **from that archive**, checks packaged assets and licence metadata, and
records SHA-256 hashes. The hash inventory identifies the exact candidate;
it does not claim byte-identical builds on every machine.

## Reproduce the distribution build (Python 3.12 or 3.13)

Create and activate a fresh virtual environment, then:

```sh
python -m pip install setuptools==80.9.0 wheel==0.45.1
python -c "from setuptools.build_meta import build_sdist; build_sdist('dist')"
python -m pip wheel --no-deps --no-build-isolation dist/recoverai-0.1.0b1.tar.gz -w dist
python scripts/verify_distribution.py dist
```

Use a separate clean environment and install the resulting wheel by path,
with constraints and the extras needed by your application. The release CI
tests the dependency-free SDK and then the server and LangGraph extensions.
The source archive includes the examples; they are deliberately excluded
from the runtime wheel.

## Evidence required for promotion

- Recovery matrix on Python 3.12 and 3.13, PostgreSQL API tests and browser.
- SQLite and PostgreSQL Compose restart/persistence checks.
- Strict dependency audit and recorded dependency licence metadata.
- Clean wheel installation, source-to-wheel asset comparison, dependency
  consistency, CLI and dashboard/API smoke tests outside the checkout.
- Recorded synthetic native LangGraph failure, human approval simulation,
  preserved A, verified value 21, and duplicate continuation blocked.
- Versioned diagnosis and recovery evaluation JSON; no live model calls.
- Inspect artifact hashes, read support boundaries and review candidate
  changelog. Record the commit and successful workflow links.

## Public release hold

Do not publish to PyPI, create a public release, or deploy a hosted service
until the maintainer approves the exact tested artifacts and confirms a
working private vulnerability-reporting channel. This is not an unattended
release pipeline. A live provider integration assessment and independent
security review remain unverified. Existing native recovery remains restricted
to explicitly registered compatible LangGraph checkpoints; other integrations
are observation-only. See [security](SECURITY.md), [deployment](DEPLOYMENT.md),
[recovery](RECOVERY.md) and [evaluation limitations](EVALUATION.md).

## Candidate changes since the initial proof

- Durable LangGraph continuation with explicit review, verification and stale
  checkpoint/runtime denial; unknown side effects and lost reports fail closed.
- Scoped trace ingestion, OTLP JSON subset, SQLite/PostgreSQL, API and dashboard.
- Optional generic Python, OpenAI Agents SDK and Pydantic AI observation.
- Evidence-linked deterministic diagnosis and opt-in assisted diagnosis with
  validation and fallback. No advisory result grants execution permission.
