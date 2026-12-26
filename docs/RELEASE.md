# Beta candidate and release checklist (RA-24 / RA-25)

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
RA-25/RA-26 also exercises isolated server, LangGraph, LangChain Core, OpenAI Agents SDK and Pydantic AI
extras independently, plus the combined install, on hosted Linux, Windows and
macOS runners for Python 3.12 and 3.13. Required installed-wheel conformance suites
must run without skips. This is a runner-specific compatibility check, not a
claim about every OS version, architecture, or other Python release.
The source archive includes the examples; they are deliberately excluded
from the runtime wheel.

## Evidence required for promotion

- Recovery matrix on Python 3.12 and 3.13, PostgreSQL API tests and browser.
- SQLite and PostgreSQL Compose restart/persistence checks.
- Strict dependency audit and recorded dependency licence metadata.
- Clean wheel installation, source-to-wheel asset comparison, dependency
  consistency, CLI and dashboard/API smoke tests outside the checkout.
- Six-cell release platform matrix; inspect per-job SHA-256 inventory and
  platform-verification JSON (commit, runner OS, Python, test counts and isolated
  profile checks). Preserve the artifacts before expiration; rerun on the
  exact final source revision.
- Recorded synthetic native LangGraph failure, human approval simulation,
  preserved A, verified value 21, and duplicate continuation blocked.
- Versioned diagnosis and recovery evaluation JSON; no live model calls.
- Inspect artifact hashes, read support boundaries and review candidate
  changelog. Record the commit and successful workflow links.

## RA-25 initial verification checkpoint

The initial engineering checkpoint at `5e6249536ba8fe35d82fd95729280d7c31e57eea`
passed the six-cell [platform matrix](https://github.com/Fantom-1/RecoverAI/actions/runs/51973030329)
(30 tests per combination, no skips); the [recovery suite](https://github.com/Fantom-1/RecoverAI/actions/runs/51973030309)
(125 tests plus 51 PostgreSQL API tests per Python version),
[strict audit](https://github.com/Fantom-1/RecoverAI/actions/runs/51973030403),
[deployment](https://github.com/Fantom-1/RecoverAI/actions/runs/51973030429) and
[distribution](https://github.com/Fantom-1/RecoverAI/actions/runs/51973030408)
checks also passed. These results precede the stricter no-skip and isolated
profile gate, so they do not establish the result of that later revision.
They are engineering evidence, not an independent security assessment or a
public-release approval.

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
- Optional generic Python, LangChain Core, OpenAI Agents SDK and Pydantic AI observation.
- Evidence-linked deterministic diagnosis and opt-in assisted diagnosis with
  validation and fallback. No advisory result grants execution permission.
