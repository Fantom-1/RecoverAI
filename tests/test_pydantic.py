"""Actual Pydantic AI graph runs with offline model fixtures."""
import asyncio
import importlib.util
import unittest
from unittest.mock import patch

from recoverai import RecoverAI
from recoverai.contract import validator
from recoverai.diagnosis import diagnose
from recoverai.projection import project_trace
from recoverai.sdk import EventSink

HAS_PYDANTIC = importlib.util.find_spec("pydantic_ai") is not None
if HAS_PYDANTIC:
    from pydantic_ai import Agent, ModelRetry, models
    from pydantic_ai.models.test import TestModel
    from pydantic_ai.models.function import FunctionModel


@unittest.skipUnless(HAS_PYDANTIC, "Install optional Pydantic AI extra")
class PydanticAdapter(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch.object(models,"ALLOW_MODEL_REQUESTS",False).start()

    async def capture(self,agent,error=None):
        rows=[]
        with patch.object(EventSink,"_send",side_effect=rows.append):
            with RecoverAI(project="project",token="k"*43,build="release") as client:
                if error:
                    with self.assertRaises(error):
                        await client.run_pydantic(agent,"PRIVATE_INPUT")
                    result=None
                else:
                    result=await client.run_pydantic(agent,"PRIVATE_INPUT")
        for row in rows:
            validator.validate(row)
        self.assertEqual([r["sequence"] for r in rows],list(range(len(rows))))
        self.assertEqual(len({r["event_id"] for r in rows}),len(rows))
        self.assertNotIn("PRIVATE",str(rows))
        self.assertTrue(all(r["framework"]=="pydantic-ai" for r in rows))
        self.assertFalse(any(r["kind"]=="checkpoint.saved" for r in rows))
        graph=project_trace(rows)
        return result,rows,graph

    async def test_real_tool_and_result(self):
        calls=[]
        agent=Agent(TestModel(custom_output_text="PRIVATE_FINAL"))
        @agent.tool_plain
        async def private_tool():
            """Return a local value."""
            calls.append(1)
            return "PRIVATE_TOOL_RESULT"
        result,rows,graph=await self.capture(agent)
        self.assertEqual(result.output,"PRIVATE_FINAL")
        self.assertEqual(calls,[1])
        self.assertEqual(graph["status"],"completed")
        self.assertTrue(graph["complete"])
        self.assertEqual(len(graph["edges"]),len(graph["nodes"])-1)
        self.assertGreaterEqual(sum(n["node_id"]=="model-request" for n in graph["nodes"]),2)
        self.assertFalse(diagnose(rows)["native_review_candidate"])

    async def test_retry_and_parallel_tools(self):
        from pydantic_ai import ModelResponse, TextPart, ToolCallPart
        calls=[]
        turns=0
        async def model(messages,info):
            nonlocal turns
            turns+=1
            if turns==1:
                return ModelResponse(parts=[ToolCallPart("lookup",{},tool_call_id="PRIVATE_1"),
                                            ToolCallPart("other",{},tool_call_id="PRIVATE_2")])
            if turns==2:
                # A handled tool retry can be represented differently across SDK versions.
                # If the SDK has not retried internally, request the second tool attempt.
                self.assertIn(calls.count("lookup"),(1,2))
                if calls.count("lookup")==1:
                    return ModelResponse(parts=[ToolCallPart("lookup",{},tool_call_id="PRIVATE_3")])
            return ModelResponse(parts=[TextPart("PRIVATE_FINAL")])
        agent=Agent(FunctionModel(model))
        @agent.tool_plain
        async def lookup():
            """Perform a retryable local lookup."""
            calls.append("lookup")
            if calls.count("lookup")==1:
                raise ModelRetry("PRIVATE_RETRY")
            return 2
        @agent.tool_plain
        async def other():
            """Perform another local operation."""
            calls.append("other")
            return 3
        result,rows,graph=await self.capture(agent)
        self.assertEqual(result.output,"PRIVATE_FINAL")
        self.assertCountEqual(calls,["lookup","lookup","other"])
        self.assertIn(turns,(2,3))
        self.assertTrue(graph["complete"])
        self.assertEqual(sum(n["node_id"]=="model-request" for n in graph["nodes"]),turns)
        self.assertFalse(any(r["kind"]=="node.failed" for r in rows))

    async def test_real_model_failure(self):
        async def fail(*args):
            raise TimeoutError("PRIVATE_ERROR")
        agent=Agent(FunctionModel(fail))
        _,rows,graph=await self.capture(agent,TimeoutError)
        self.assertTrue(graph["complete"])
        self.assertEqual(graph["status"],"failed")
        self.assertEqual([n["node_id"] for n in graph["nodes"] if n["status"]=="failed"],["model-request"])
        self.assertEqual(diagnose(rows)["failure_type"],"TIMEOUT")

    async def test_real_tool_failure(self):
        agent=Agent(TestModel())
        @agent.tool_plain
        async def private_tool():
            """Fail a local operation."""
            raise TimeoutError("PRIVATE_ERROR")
        _,rows,graph=await self.capture(agent,TimeoutError)
        self.assertEqual(graph["status"],"failed")
        self.assertEqual([n["node_id"] for n in graph["nodes"] if n["status"]=="failed"],["response-and-tools"])
        self.assertEqual(diagnose(rows)["failure_type"],"TIMEOUT")

    async def test_cancel_without_false_completion(self):
        entered=asyncio.Event()
        async def wait(*args):
            entered.set()
            await asyncio.Event().wait()
        rows=[]
        agent=Agent(FunctionModel(wait))
        with patch.object(EventSink,"_send",side_effect=rows.append):
            with RecoverAI(project="project",token="k"*43) as client:
                task=asyncio.create_task(client.run_pydantic(agent,"PRIVATE_INPUT"))
                await asyncio.wait_for(entered.wait(),5)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
        self.assertEqual(rows[-1]["kind"],"run.interrupted")
        self.assertFalse(project_trace(rows)["complete"])
        self.assertIn("trace.gap",[r["kind"] for r in rows])

    async def test_closed_client_runs_once_unobserved(self):
        client=RecoverAI(project="project",token="k"*43)
        self.assertTrue(client.close())
        calls=[]
        agent=Agent(TestModel(custom_output_text="PRIVATE_FINAL"))
        @agent.tool_plain
        def compute():
            """Return a local value."""
            calls.append(1)
            return 1
        result=await client.run_pydantic(agent,"PRIVATE_INPUT")
        self.assertEqual(result.output,"PRIVATE_FINAL")
        self.assertEqual(calls,[1])
        self.assertEqual(client.stats()["skipped_invocations"],1)
