import json
import unittest
from pathlib import Path
from jsonschema import Draft202012Validator
from recoverai.contract import validator

root = Path(__file__).resolve().parents[1] / "contracts"
schema = json.loads((root / "event.schema.json").read_text(encoding="utf8"))
sample = json.loads((root / "failed.json").read_text(encoding="utf8"))


class Contract(unittest.TestCase):
    def test_packaged_schema_matches_contract(self):
        packaged = root.parent / "recoverai/contracts/event.schema.json"
        self.assertEqual(packaged.read_bytes(), (root / "event.schema.json").read_bytes())

    def test_schema(self):
        Draft202012Validator.check_schema(schema)

    def test_failed_node(self):
        validator.validate(sample)

    def test_required_fields(self):
        for name in schema["required"] + ["attempt_id", "node_name", "node_id", "error_code", "error_class"]:
            with self.subTest(name=name):
                self.assertFalse(validator.is_valid({k: v for k, v in sample.items() if k != name}))

    def test_raw_fields(self):
        for key in ["prompt", "password", "arguments", "output", "stack_trace", "api_key"]:
            self.assertFalse(validator.is_valid(sample | {key: "sentinel"}))

    def test_version_and_kind(self):
        for change in [{"schema_version": 2}, {"kind": "execute"}, {"sequence": -1}]:
            self.assertFalse(validator.is_valid(sample | change))

    def test_timestamp(self):
        self.assertFalse(validator.is_valid(sample | {"occurred_at": "2026-02-31T12:00:00Z"}))

    def test_cost(self):
        self.assertFalse(validator.is_valid(sample | {"cost_usd": 0.01}))
        validator.validate(sample | {"cost_usd": 0.01, "price_basis": "observed"})

    def test_checkpoint(self):
        event = {k: sample[k] for k in schema["required"]}
        event["kind"] = "checkpoint.saved"
        self.assertFalse(validator.is_valid(event))
        validator.validate(event | {"thread_ref": "t1", "checkpoint_ref": "c1"})

    def test_duplicate_parents(self):
        self.assertFalse(validator.is_valid(sample | {"depends_on": ["a", "a"]}))
