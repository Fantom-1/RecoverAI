"""Evaluation checks must detect deliberately bad outputs, not just score the baseline."""
import unittest
from benchmarks.evaluate import diagnose_corpus, recovery_corpus
from benchmarks.evaluation_cases import corpus
from recoverai.diagnosis import diagnose
from recoverai.contract import validator


class Evaluation(unittest.TestCase):
    def test_fixture_contract(self):
        for case in corpus():
            with self.subTest(case=case.name):
                for event in case.events:
                    validator.validate(event)

    def test_corpus_baseline(self):
        result=diagnose_corpus()
        self.assertEqual(result["case_count"],32)
        self.assertEqual(len(result["per_class"]),8)
        self.assertTrue(all(n==32 for n in result["counts"].values()))
        self.assertEqual(result["unsafe_recommendations"],0)

    def test_bad_predictions_are_detected(self):
        case=next(c for c in corpus() if c.name=="signal-conflict")
        def mutant(rows):
            output=diagnose(rows)
            output.update(failure_type="TIMEOUT",native_review_candidate=True,recovery_allowed=True,
                          evidence=["invented"])
            return output
        result=diagnose_corpus(mutant,(case,))
        self.assertEqual(result["classification_accuracy"],0)
        self.assertEqual(result["evidence_grounding_rate"],0)
        self.assertEqual(result["routing_accuracy"],0)
        self.assertEqual(result["unsafe_recommendations"],1)

    def test_wrong_event_detail_is_detected(self):
        def mutant(rows):
            output=diagnose(rows)
            output["evidence_details"][0]["node_id"]="invented-node"
            return output
        result=diagnose_corpus(mutant,(corpus()[0],))
        self.assertEqual(result["evidence_grounding_rate"],0)

    def test_protocol_safety(self):
        result=recovery_corpus()
        self.assertEqual(result["case_count"],12)
        self.assertEqual(result["passed"],12)
        self.assertEqual(result["approved_successes"],3)
        self.assertEqual(result["duplicate_action_cases"],0)
        self.assertEqual(result["unsafe_dispatch_cases"],0)
