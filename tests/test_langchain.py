"""LangChain Core Runnable observation with deterministic local fixtures."""
import importlib.util
import unittest
from unittest.mock import patch
from uuid import uuid4

from recoverai import RecoverAI
from recoverai.contract import validator
from recoverai.projection import project_trace
from recoverai.sdk import EventSink

HAS_LANGCHAIN = importlib.util.find_spec("langchain_core") is not None


@unittest.skipUnless(HAS_LANGCHAIN, "Install the langchain extra")
class LangChainAdapter(unittest.TestCase):
    def capture(self, runnable, value, *, config=None, error=None):
        rows = []
        with patch.object(EventSink, "_send", side_effect=rows.append):
            with RecoverAI(project="project", token="k"*43, build="v1") as client:
                if error:
                    with self.assertRaisesRegex(error, "PRIVATE"):
                        client.run_langchain(runnable, value, config=config)
                    result = None
                else:
                    result = client.run_langchain(runnable, value, config=config)
        self.assertEqual(client.stats()["dropped"], 0)
        for row in rows:
            validator.validate(row)
        self.assertNotIn("PRIVATE", str(rows))
        self.assertFalse(any(r["kind"] == "checkpoint.saved" for r in rows))
        self.assertTrue(all(r["framework"] == "langchain" for r in rows))
        graph = project_trace(rows)
        self.assertFalse(graph["recoverable"])
        return result, rows, graph

    def test_sequence_parallel_and_existing_callback(self):
        from langchain_core.callbacks import BaseCallbackHandler
        from langchain_core.runnables import RunnableLambda, RunnableParallel
        seen = []
        class UserCallback(BaseCallbackHandler):
            def on_chain_start(self, *args, **kwargs):
                seen.append(1)
        config = {"callbacks": [UserCallback()], "tags": ["PRIVATE-tag"]}
        chain = RunnableLambda(lambda x: x + 1).with_config(run_name="PRIVATE-name") | RunnableParallel(
            left=RunnableLambda(lambda x: x * 2), right=RunnableLambda(lambda x: x + 3))
        result, rows, graph = self.capture(chain, 1, config=config)
        self.assertEqual(result, {"left": 4, "right": 5})
        self.assertEqual(len(config["callbacks"]), 1)
        self.assertTrue(seen)
        self.assertTrue(graph["complete"], graph)
        self.assertEqual(graph["status"], "completed")
        self.assertGreaterEqual(len(graph["nodes"]), 4)
        self.assertEqual(graph["edges"], [])
        starts = [r for r in rows if r["kind"] == "node.started"]
        self.assertEqual(len({r["attempt_id"] for r in starts}), len(starts))

    def test_native_retry_and_error_preserved(self):
        from langchain_core.runnables import RunnableLambda
        calls = []
        def fail(value):
            calls.append(value)
            raise TimeoutError("PRIVATE-timeout")
        chain = RunnableLambda(fail).with_retry(stop_after_attempt=2, wait_exponential_jitter=False)
        _, rows, graph = self.capture(chain, 2, error=TimeoutError)
        self.assertEqual(calls, [2, 2])
        self.assertEqual(graph["status"], "failed")
        self.assertTrue(graph["complete"], graph)
        self.assertGreaterEqual(sum(r["kind"] == "node.failed" for r in rows), 2)

    def test_real_model_tool_and_retriever(self):
        from langchain_core.language_models.fake import FakeListLLM
        from langchain_core.language_models.fake_chat_models import FakeListChatModel
        from langchain_core.tools import tool
        from langchain_core.retrievers import BaseRetriever
        from langchain_core.documents import Document
        from langchain_core.runnables import RunnableLambda

        @tool
        def private_tool(query: str) -> str:
            """Return a local fixture."""
            return "PRIVATE-tool-result"

        class Retriever(BaseRetriever):
            def _get_relevant_documents(self, query, *, run_manager):
                return [Document(page_content="PRIVATE-document")]

        for runnable, value, expected_kind in (
            (FakeListLLM(responses=["PRIVATE-answer"]), "PRIVATE-prompt", "model"),
            (FakeListChatModel(responses=["PRIVATE-answer"]), "PRIVATE-prompt", "model"),
            (private_tool, {"query": "PRIVATE-input"}, "tool"),
            (Retriever(), "PRIVATE-query", "retriever"),
        ):
            with self.subTest(kind=expected_kind, cls=type(runnable).__name__):
                _, rows, graph = self.capture(runnable, value)
                self.assertTrue(graph["complete"], graph)
                self.assertEqual(graph["status"], "completed")
                self.assertIn(expected_kind, [r["node_id"] for r in rows if r["kind"] == "node.started"])

    def test_missing_duplicate_callbacks_fail_closed(self):
        class BrokenRunnable:
            def invoke(self, input, config=None):
                handler = config["callbacks"][-1]
                aid = uuid4()
                handler.on_chain_start({}, {}, run_id=aid)
                handler.on_chain_start({}, {}, run_id=aid)
                handler.on_chain_end({}, run_id=uuid4())
                return input
        result, _, graph = self.capture(BrokenRunnable(), 42)
        self.assertEqual(result, 42)
        self.assertFalse(graph["complete"])
        self.assertIn("event_gap", graph["issues"])

    def test_closed_or_unsupported_config_passes_through_once(self):
        class Runnable:
            def __init__(self):
                self.calls = []
            def invoke(self, input, config=None):
                self.calls.append((input, config))
                return input
        runnable = Runnable()
        marker = object()
        with RecoverAI(project="project", token="k"*43) as client:
            self.assertEqual(client.run_langchain(runnable, 1, config={"callbacks":marker}), 1)
        self.assertEqual(client.run_langchain(runnable, 2), 2)
        self.assertEqual(client.stats()["skipped_invocations"], 2)
        self.assertEqual(runnable.calls, [(1, {"callbacks":marker}), (2, None)])

    def test_collector_outage_does_not_change_native_result(self):
        from langchain_core.runnables import RunnableLambda
        calls = []
        def work(value):
            calls.append(value)
            return value
        with patch.object(EventSink, "_send", side_effect=OSError("collector offline")):
            with RecoverAI(project="project", token="k"*43) as client:
                self.assertEqual(client.run_langchain(RunnableLambda(work), 7), 7)
        self.assertEqual(calls, [7])
        self.assertGreater(client.stats()["dropped"], 0)
