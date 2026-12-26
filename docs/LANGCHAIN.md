# LangChain Core observation (RA-26)

The optional `langchain` extra pins LangChain Core 1.9.6, already resolved and
audited as a dependency of the existing LangGraph configuration. The new
adapter is a distinct entry point for synchronous `Runnable.invoke` pipelines.
It does not require the LangGraph extra or the full LangChain agent package.

## Connect

After configuring a local collector, project and scoped ingestion token, install
from the source checkout in your application environment:

```sh
python -m pip install -c constraints-ci.txt ".[langchain]"
recoverai doctor --framework langchain
recoverai demo --framework langchain
recoverai demo --framework langchain --fail
```

The last command deliberately fails with exit code 3. See [onboarding](ONBOARDING.md)
for a local candidate wheel, environment variables and delivery status.

```python
from recoverai import RecoverAI
from langchain_core.runnables import RunnableLambda

chain = RunnableLambda(lambda n: n + 1) | RunnableLambda(lambda n: n * 2)
with RecoverAI(build="example-v1") as observer:
    result = observer.run_langchain(chain, 2)
print(result)  # 6
```

For a long-running process, keep a client alive and drain its exporter when
stopping. The original Runnable retains control of execution, parallelism,
retries and exceptions. The optional per-call callback list is copied, not
mutated. A callback manager object or closed exporter results in a single
unobserved invocation and an incremented skipped-invocation count.

## Observation boundaries

- Public chain, LLM/chat-model, tool and retriever start/end/error callbacks
  map to anonymous static event labels and generated attempt IDs.
- No prompts, outputs, document contents, tool arguments, application callback
  metadata, exception messages, native IDs or names are exported.
- Callback parentage represents containment, not a verified data dependency.
  No dependency edge is inferred from callback order or containment.
- Duplicate, missing or incomplete lifecycle callbacks mark a trace gap.
  An error handled by the application may be visible even if the outer
  invocation succeeds; no extra retry is performed by RecoverAI.
- Only synchronous `invoke` with a callback list is in scope. Async methods,
  streaming, custom events, batch and the full LangChain agent package are
  not independently validated.
- There is no native checkpoint reference, replay or recovery registration.
  The product's server must reject native recovery requests for this framework.

Tests use real RunnableLambda sequences, parallel Runnables, native retry,
offline model fixtures, a local tool/retriever and a local collector. The
installed-wheel platform gate must pass before promoting this candidate.

Public interface references:
- [BaseCallbackHandler](https://reference.langchain.com/python/langchain-core/callbacks/base/BaseCallbackHandler)
- [RunnableSequence.invoke](https://reference.langchain.com/python/langchain-core/runnables/base/RunnableSequence/invoke)
