"""Safe first-run fixtures for the bundled observation adapters."""
import asyncio
import contextlib
import os
import sys
import ipaddress
import json
from urllib.parse import urlsplit

from .client import RecoverAI
from .config import Settings
from .doctor import check


def _local(url):
    host = urlsplit(url).hostname
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _operation(fail):
    if fail:
        raise TimeoutError("deliberate local demo timeout")
    return 2


def _python(client, fail):
    with client.observe(framework="python") as run:
        with run.step("increment"):
            return _operation(fail)


def _langgraph(client, fail):
    from typing import TypedDict
    from langgraph.graph import StateGraph, START, END

    class State(TypedDict):
        value: int

    def increment(state):
        _operation(fail)
        return {"value": state["value"] + 1}

    graph = StateGraph(State).add_node("increment", increment)
    graph.add_edge(START, "increment").add_edge("increment", END)
    result = client.instrument(graph.compile()).invoke({"value": 1})
    return result["value"]


def _langchain(client, fail):
    from langchain_core.runnables import RunnableLambda

    def increment(value):
        _operation(fail)
        return value + 1

    chain = RunnableLambda(lambda value: value) | RunnableLambda(increment)
    return client.run_langchain(chain, 1)


async def _agents(client, fail):
    from agents import Agent, Model, ModelResponse, RunConfig, Usage
    from openai.types.responses import ResponseOutputMessage, ResponseOutputText

    class LocalModel(Model):
        async def get_response(self, *args, **kwargs):
            _operation(fail)
            answer = ResponseOutputMessage(
                id="demo-message", type="message", role="assistant", status="completed",
                content=[ResponseOutputText(type="output_text", text="2", annotations=[])],
            )
            return ModelResponse(output=[answer], usage=Usage(), response_id=None)

        async def stream_response(self, *args, **kwargs):
            if False:
                yield None
            raise AssertionError("Demo uses nonstreaming execution only")

    result = await client.run_agents(Agent(name="local-demo", model=LocalModel()), "local demo",
                                     run_config=RunConfig(tracing_disabled=True))
    return int(result.final_output)


async def _pydantic(client, fail):
    from pydantic_ai import Agent, ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel

    async def model(messages, info):
        _operation(fail)
        return ModelResponse(parts=[TextPart("2")])

    result = await client.run_pydantic(Agent(FunctionModel(model)), "local demo")
    return int(result.output)


def _crewai(client, fail):
    # The CLI fixture has no external model or private application inputs.
    from crewai import Agent, Crew, Task
    from crewai.llms.base_llm import BaseLLM

    class LocalModel(BaseLLM):
        def call(self, *args, **kwargs):
            return "Final Answer: 2"
        def supports_function_calling(self):
            return False

    def callback(output):
        _operation(fail)

    model = LocalModel(model="local-demo", context_window_size=8192)
    agent = Agent(role="Local demo", goal="Return 2", backstory="Local fixture",
                  llm=model, allow_delegation=False, max_retry_limit=0)
    task = Task(description="Return 2", expected_output="2", agent=agent, callback=callback)
    crew = Crew(agents=[agent], tasks=[task], verbose=False, memory=False,
                share_crew=False, tracing=False)
    result = client.run_crewai(crew)
    return int(result.raw)


def run_demo(framework="python", fail=False):
    result = {"framework": framework, "requested_failure": fail,
              "status": "not_started", "delivery": None}
    try:
        settings = Settings.from_env()
    except ValueError:
        result["next_step"] = "Set the collector URL, project ID and scoped ingestion token; run recoverai doctor."
        return 2, result
    if not _local(settings.url):
        result["next_step"] = "The demo requires a loopback collector."
        return 2, result
    if framework == "crewai" and any(os.environ.get(k, "").lower() != v for k, v in (
            ("CREWAI_DISABLE_TELEMETRY", "true"), ("CREWAI_TRACING_ENABLED", "false"),
            ("OTEL_SDK_DISABLED", "true"))):
        result["next_step"] = ("Before the offline demo, set CREWAI_DISABLE_TELEMETRY=true, "
                               "CREWAI_TRACING_ENABLED=false and OTEL_SDK_DISABLED=true.")
        return 2, result
    code, connection = check(framework)
    if code:
        result["next_step"] = connection["next_step"]
        return code, result
    client = RecoverAI(url=settings.url, project=settings.project, token=settings.token, build="quickstart-v2", request_timeout=8)
    try:
        try:
            if framework == "python":
                value = _python(client, fail)
            elif framework == "langgraph":
                value = _langgraph(client, fail)
            elif framework == "langchain":
                value = _langchain(client, fail)
            elif framework == "openai-agents":
                value = asyncio.run(_agents(client, fail))
            elif framework == "pydantic-ai":
                value = asyncio.run(_pydantic(client, fail))
            elif framework == "crewai":
                # Native console output must not corrupt the JSON result.
                with contextlib.redirect_stdout(sys.stderr):
                    value = _crewai(client, fail)
            else:
                raise ValueError("Unknown demo framework")
            if value != 2 or fail:
                result["status"] = "unexpected_result"
            else:
                result["status"] = "completed"
        except TimeoutError:
            result["status"] = "failed_as_requested" if fail else "unexpected_error"
        except Exception:
            result["status"] = "unexpected_error"
    finally:
        drained = client.close(timeout=30)
        result["delivery"] = client.stats()
    stats = result["delivery"]
    if (not drained or stats["delivered"] == 0 or stats["dropped"] or stats["queued_or_in_flight"]
        or stats["skipped_invocations"]):
        result["next_step"] = "Delivery is incomplete. Check collector and queue stats; do not infer a complete trace."
        return 1, result
    if result["status"] == "completed":
        result["next_step"] = "Inspect the completed demo execution in the dashboard."
        return 0, result
    if result["status"] == "failed_as_requested":
        result["next_step"] = "Inspect the deliberately failed demo execution; it is observation-only."
        return 3, result
    result["next_step"] = "Unexpected demo result. Check the installed framework version and collector."
    return 1, result


def demo(framework="python", fail=False, as_json=False):
    code, result = run_demo(framework, fail)
    if as_json:
        print(json.dumps(result))
    else:
        print("RecoverAI local demo: " + result["framework"])
        print("  status: " + result["status"])
        if result["delivery"] is not None:
            print("  delivery: " + json.dumps(result["delivery"]))
        print(result["next_step"])
    return code
