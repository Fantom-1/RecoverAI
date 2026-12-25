"""Real optional SDK runner with deterministic, offline model responses."""
import asyncio
import importlib.util
import unittest
from unittest.mock import patch

from recoverai import RecoverAI
from recoverai.contract import validator
from recoverai.projection import project_trace
from recoverai.sdk import EventSink

HAS_AGENTS = importlib.util.find_spec("agents") is not None
if HAS_AGENTS:
    from agents import Agent, Model, ModelResponse, RunConfig, RunHooks, Usage, function_tool
    from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage, ResponseOutputText

    class ScriptedModel(Model):
        def __init__(self, turns):
            self.turns = iter(turns)
            self.calls = 0

        async def get_response(self, *args, **kwargs):
            self.calls += 1
            turn = next(self.turns)
            if isinstance(turn, BaseException):
                raise turn
            return ModelResponse(output=turn, usage=Usage(), response_id=None)

        async def stream_response(self, *args, **kwargs):
            if False:
                yield None
            raise AssertionError("Only nonstreaming runs are supported")

    def answer():
        return [ResponseOutputMessage(id="msg-private", type="message", role="assistant",
                    status="completed", content=[ResponseOutputText(type="output_text",
                    text="PRIVATE_FINAL", annotations=[])])]

    def call(call_id, x):
        return ResponseFunctionToolCall(id="item-"+call_id, call_id=call_id, type="function_call",
                    name="compute", arguments='{"x":'+str(x)+'}')

    class CounterHooks(RunHooks):
        def __init__(self):
            self.model_starts = self.model_ends = 0
            self.tools_started = self.tools_ended = 0

        async def on_llm_start(self, *args, **kwargs):
            self.model_starts += 1

        async def on_llm_end(self, *args, **kwargs):
            self.model_ends += 1

        async def on_tool_start(self, *args, **kwargs):
            self.tools_started += 1

        async def on_tool_end(self, *args, **kwargs):
            self.tools_ended += 1


@unittest.skipUnless(HAS_AGENTS, "Install optional Agents extra")
class AgentsAdapter(unittest.IsolatedAsyncioTestCase):
    async def execute(self, agent, *, hooks=None, transport=None, error=None):
        rows = []
        with patch.object(EventSink, "_send", side_effect=transport or rows.append):
            with RecoverAI(project="project", token="k"*43, build="release") as client:
                if error:
                    with self.assertRaises(error):
                        await client.run_agents(agent, "PRIVATE_INPUT", hooks=hooks,
                                                run_config=RunConfig(tracing_disabled=True))
                    result = None
                else:
                    result = await client.run_agents(agent, "PRIVATE_INPUT", hooks=hooks,
                                                     run_config=RunConfig(tracing_disabled=True))
        for row in rows:
            validator.validate(row)
        self.assertEqual([r["sequence"] for r in rows], list(range(len(rows))))
        self.assertEqual(len({r["event_id"] for r in rows}), len(rows))
        self.assertNotIn("PRIVATE", str(rows))
        self.assertFalse(any(r["kind"] == "checkpoint.saved" for r in rows))
        return result, rows, client.stats()

    async def test_real_model_and_parallel_repeated_tool_calls(self):
        actual = []
        @function_tool
        async def compute(x: int) -> int:
            """Compute a local result."""
            actual.append(x)
            await asyncio.sleep(0)
            return x * 2
        model = ScriptedModel([[call("PRIVATE_CALL_1", 12), call("PRIVATE_CALL_2", 34)], answer()])
        agent = Agent(name="PRIVATE_AGENT", model=model, tools=[compute])
        hooks = CounterHooks()
        result, rows, stats = await self.execute(agent, hooks=hooks)
        self.assertEqual(result.final_output, "PRIVATE_FINAL")
        self.assertCountEqual(actual, [12, 34])
        self.assertEqual(model.calls, 2)
        self.assertEqual((hooks.model_starts, hooks.model_ends, hooks.tools_started, hooks.tools_ended), (2,2,2,2))
        graph = project_trace(rows)
        self.assertTrue(graph["complete"], graph)
        self.assertEqual(graph["status"], "completed")
        self.assertEqual(sum(n["node_name"].startswith("tool-") for n in graph["nodes"]), 2)
        self.assertFalse(graph["recoverable"])
        self.assertEqual(stats["dropped"], 0)

    async def test_model_timeout(self):
        model = ScriptedModel([TimeoutError("PRIVATE_MODEL")])
        _, rows, _ = await self.execute(Agent(name="PRIVATE_AGENT", model=model), error=TimeoutError)
        graph = project_trace(rows)
        self.assertEqual(graph["status"], "failed")
        self.assertFalse(graph["complete"])
        self.assertIn("event_gap", graph["issues"])
        self.assertEqual(model.calls, 1)

    async def test_cancellation(self):
        model = ScriptedModel([asyncio.CancelledError("PRIVATE_CANCELLED")])
        _, rows, _ = await self.execute(Agent(name="PRIVATE_AGENT", model=model), error=asyncio.CancelledError)
        self.assertEqual(project_trace(rows)["status"], "interrupted")

    async def test_tool_failure_is_not_retried(self):
        actual = []
        @function_tool(failure_error_function=None)
        async def compute(x: int) -> int:
            """Fail a local operation."""
            actual.append(x)
            raise TimeoutError("PRIVATE_TOOL")
        model = ScriptedModel([[call("PRIVATE_CALL", 1)]])
        # SDK may wrap the tool exception; assert failure, not a guessed exception type.
        _, rows, _ = await self.execute(Agent(name="PRIVATE_AGENT", model=model, tools=[compute]), error=Exception)
        self.assertEqual(actual, [1])
        self.assertEqual(project_trace(rows)["status"], "failed")

    async def test_approval_pause_is_interrupted_and_never_resumed(self):
        @function_tool(needs_approval=True)
        async def compute(x: int) -> int:
            """Tool requiring native approval."""
            self.fail("Tool must not execute")
        model = ScriptedModel([[call("PRIVATE_CALL", 1)]])
        result, rows, _ = await self.execute(Agent(name="PRIVATE_AGENT", model=model, tools=[compute]))
        self.assertTrue(result.interruptions)
        self.assertEqual(project_trace(rows)["status"], "interrupted")

    async def test_unavailable_collector_preserves_result(self):
        def offline(_):
            raise OSError("offline")
        model = ScriptedModel([answer()])
        result, _, stats = await self.execute(Agent(name="PRIVATE_AGENT", model=model), transport=offline)
        self.assertEqual(result.final_output, "PRIVATE_FINAL")
        self.assertEqual(model.calls, 1)
        self.assertGreater(stats["dropped"], 0)

    async def test_delegate_exception_is_not_swallowed(self):
        class RejectingHooks(RunHooks):
            async def on_llm_start(self, *args, **kwargs):
                raise ValueError("PRIVATE_HOOK")
        model = ScriptedModel([answer()])
        _, rows, _ = await self.execute(Agent(name="PRIVATE_AGENT", model=model),
                                       hooks=RejectingHooks(), error=ValueError)
        self.assertEqual(project_trace(rows)["status"], "failed")
        self.assertEqual(model.calls, 0)
