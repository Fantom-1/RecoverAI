"""The realistic corpus must fail closed when callback evidence is incomplete."""
import unittest

from benchmarks.realistic import trace_contract


class TraceContract(unittest.TestCase):
    def test_expected_agents_failure_stays_incomplete(self):
        gap = {"complete": False, "issues": ["event_gap", "unfinished_attempt"]}
        self.assertTrue(trace_contract("openai-agents", "timeout", gap))
        self.assertFalse(trace_contract("python", "timeout", gap))
        self.assertFalse(trace_contract("openai-agents", "success", gap))
        self.assertFalse(trace_contract("openai-agents", "timeout", {"complete": True, "issues": []}))
        self.assertFalse(trace_contract("openai-agents", "timeout", {"complete": False, "issues": ["event_gap"]}))
        self.assertFalse(trace_contract("openai-agents", "timeout", {"complete": False, "issues": ["event_gap", "unfinished_attempt", "sequence_gap"]}))

    def test_other_cases_require_clean_complete_trace(self):
        self.assertTrue(trace_contract("langgraph", "timeout", {"complete": True, "issues": []}))
        self.assertFalse(trace_contract("langgraph", "timeout", {"complete": True, "issues": ["event_gap"]}))
