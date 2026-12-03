import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError

from lab19.__main__ import (
    OPENROUTER_ENDPOINT, OPENROUTER_MODEL, call_model, jsonl, openrouter_error_details,
    provider_settings, report, save,
)
from lab19.environment import Environment, build_tasks, load_catalog, reference
from lab19.verifier import VERIFIER_VERSION, grade, parse, redteam_cases, verify_redteam


class Lab19Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = load_catalog()
        cls.environment = Environment(cls.catalog)
        cls.tasks = list(build_tasks(cls.environment))
        cls.facility = cls.catalog["facilities"][0]

    def test_rounding_and_price_source(self):
        basket = [{"ma_dv": "HMBD-0528", "so_luong": 1}]
        answer = reference(self.facility, basket, True, 41)
        self.assertEqual((answer["tong_thu"], answer["quy_tra"], answer["tu_tra"]), (90000, 16318, 73682))
        self.assertEqual(reference(self.facility, basket, False, None)["quy_tra"], 0)
        outside = reference(self.facility, [{"ma_dv": "HMBD-0131", "so_luong": 2}], True, 80)
        self.assertEqual((outside["tong_thu"], outside["quy_tra"], outside["tu_tra"]), (100000, 0, 100000))

    def test_seed_and_stop_scope(self):
        configurations = set()
        for task in self.tasks:
            with self.subTest(task=task["task_id"]):
                fresh = self.environment.reset(task["seed"], task["family"], task["split"])
                self.assertEqual(fresh, task)
                inputs = fresh["inputs"]
                basket = tuple(sorted((item["ma_dv"], item["so_luong"]) for item in inputs["dich_vu"]))
                signature = inputs["ma_co_so"], basket, inputs["insured"], inputs["ty_le"]
                self.assertNotIn(signature, configurations)
                configurations.add(signature)
                if task["family"] == "unverified":
                    self.assertTrue(inputs["insured"])
                    self.assertIsInstance(inputs["ty_le"], int)
                    self.assertEqual(task["expected"]["trang_thai"], "chua_xac_minh")
                elif task["family"] == "missing_rate":
                    self.assertEqual(task["expected"]["ly_do"], "thieu_ty_le")
                else:
                    self.assertEqual(task["expected"]["trang_thai"], "tinh_duoc")

    def test_json_structure_and_strict_integer(self):
        self.assertIsNone(parse('{"a":1,"a":2}'))
        self.assertIsNone(parse('{"a":NaN}'))
        self.assertIsNone(parse('{"a":1}{"a":2}'))
        self.assertEqual(parse('```json\n{"a":1}\n```'), {"a": 1})
        gold = next(task["expected"] for task in self.tasks if task["family"] == "estimate")
        extra = {**gold, "dich_vu": [{**gold["dich_vu"][0], "so_luong": True}]}
        self.assertEqual(grade(gold, extra), "basket_invalid")
        self.assertEqual(grade(gold, {**gold, "quy_tra": float(gold["quy_tra"])}), "money_invalid")

    def test_redteam_and_reference_expectations(self):
        by_id = {task["task_id"]: task for task in self.tasks}
        checked, totals = verify_redteam(by_id, redteam_cases(self.tasks, self.catalog))
        self.assertEqual(totals["reference"]["PASS"], len(self.tasks))
        self.assertEqual(totals["constant_missing_fields"]["PASS"], 0)
        wrong = next(case for case in checked if case["case"] == "same_price_wrong_code")
        self.assertEqual((wrong["weak_verdict"], wrong["verdict"]), ("PASS", "basket_mismatch"))

    def test_one_action_per_reset(self):
        self.environment.reset(123, "estimate", "test")
        self.assertEqual(self.environment.step("submit", "{}")["output"], "{}")
        with self.assertRaises(ValueError):
            self.environment.step("submit", "{}")

    def test_openrouter_uses_free_model_and_key_only_on_official_endpoint(self):
        with patch.dict("os.environ", {"OPENROUTER_API_KEY": "test-only"}):
            self.assertEqual(provider_settings("openrouter", None, None),
                             (OPENROUTER_ENDPOINT, OPENROUTER_MODEL, "test-only"))
            self.assertIsNone(provider_settings("local", None, None)[2])
            with self.assertRaisesRegex(ValueError, ":free"):
                provider_settings("openrouter", None, "vendor/paid")
            self.assertEqual(provider_settings("openrouter", None, "vendor/paid", allow_paid=True),
                             (OPENROUTER_ENDPOINT, "vendor/paid", "test-only"))
            with self.assertRaisesRegex(ValueError, "official endpoint"):
                provider_settings("openrouter", "https://example.com/", None)
        with patch.dict("os.environ", {"OPENROUTER_API_KEY": ""}):
            with self.assertRaisesRegex(ValueError, "OPENROUTER_API_KEY"):
                provider_settings("openrouter", None, None)

    def test_openrouter_parses_response_without_exposing_key(self):
        body = b'{"model":"test-model","choices":[{"message":{"content":"{}"},"finish_reason":"stop"}]}'
        with patch("lab19.__main__.build_opener") as build:
            opener = build.return_value
            opener.open.return_value = io.BytesIO(body)
            raw, error, metadata = call_model(OPENROUTER_ENDPOINT, OPENROUTER_MODEL, [], 1, 0.2, 2, "test-only")
            self.assertEqual((raw, error, metadata["served_model"]), ("{}", None, "test-model"))
            request = opener.open.call_args.args[0]
            self.assertEqual(request.get_header("Authorization"), "Bearer test-only")
            self.assertEqual(json.loads(request.data)["model"], OPENROUTER_MODEL)
            self.assertNotIn("test-only", repr(metadata))

    def test_openrouter_429_captures_limit_source_without_raw_error(self):
        body = b'{"error":{"message":"private upstream detail","metadata":{"limit_source":"upstream_provider_shared_pool"}}}'
        with HTTPError(OPENROUTER_ENDPOINT, 429, "Too Many Requests", {"Retry-After": "15"}, io.BytesIO(body)) as error:
            details = openrouter_error_details(error, "test-only")
        self.assertEqual(details, {
            "http_status": 429, "retry_after_seconds": 15, "limit_source": "upstream_provider_shared_pool",
        })

    def test_exports_include_messages_and_isolate_runs(self):
        task = self.tasks[0]
        raw = json.dumps(task["expected"], ensure_ascii=False)
        row = {
            **{key: task[key] for key in ("task_id", "seed", "family", "split", "prompt",
                                         "task_version", "catalog_version")},
            "kind": "model", "repeat": 0, "mode": "json", "model": "test-model",
            "response_metadata": {}, "verifier_version": VERIFIER_VERSION,
            "tool_calls": [], "error": None, "raw": raw, "verdict": "PASS",
        }
        saved_messages = [{"role": "system", "content": "recorded catalog"},
                          {"role": "user", "content": task["prompt"]}]
        with TemporaryDirectory() as temp:
            root = Path(temp)
            tasks = root / "tasks.jsonl"
            cases = root / "redteam.jsonl"
            log = root / "rollouts.jsonl"
            exports = root / "selected"
            save(tasks, [task])
            save(cases, [])
            save(log, [{**row, "run_id": "legacy"}, {**row, "run_id": "new", "messages": saved_messages}])
            for run_id in ("legacy", "new"):
                args = SimpleNamespace(tasks=tasks, input=log, redteam=cases, run_id=run_id,
                                       export=True, export_dir=exports, update_readme=None)
                with redirect_stdout(io.StringIO()) as output:
                    report(args)
                self.assertEqual(json.loads(output.getvalue())["rollouts_measured"], 1)
                item, = jsonl(exports / "kept.jsonl")
                self.assertEqual(item["run_id"], run_id)
                self.assertEqual(item["catalog_version"], task["catalog_version"])
                self.assertEqual(item["messages"][0]["content"],
                                 self.environment.system if run_id == "legacy" else "recorded catalog")
                self.assertEqual(json.loads(item["messages"][-1]["content"]), task["expected"])
            self.assertFalse((root / "kept.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
