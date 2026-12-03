"""Deterministic validation and counterexamples for the structured output."""

import json
import re
from collections import Counter, defaultdict

from .environment import reference


VERIFIER_VERSION = "verifier-v1"
MONEY = ("tong_thu", "quy_tra", "tu_tra")
FIELDS = {
    "tinh_duoc": {"trang_thai", "ma_co_so", "dich_vu", "ty_le", *MONEY},
    "can_hoi_lai": {"trang_thai", "ma_co_so", "ly_do"},
    "chua_xac_minh": {"trang_thai", "ma_co_so", "ly_do", "ma_dv_bi_chan"},
}


def unique_object(pairs):
    obj = {}
    for field, value in pairs:
        if field in obj:
            raise ValueError(f"Duplicate field: {field}")
        obj[field] = value
    return obj


def reject_constant(value):
    raise ValueError(f"Invalid JSON constant: {value}")


def parse(raw):
    if not isinstance(raw, str):
        return None
    wrapper = re.fullmatch(r"```(?:json)?\s*([\s\S]*?)\s*```", raw.strip(), re.IGNORECASE)
    try:
        result = json.loads(
            wrapper[1] if wrapper else raw,
            object_pairs_hook=unique_object,
            parse_constant=reject_constant,
        )
    except (ValueError, RecursionError):
        return None
    return result if isinstance(result, dict) else None


def grade(expected, answer, error=None):
    if error:
        return error
    if answer is None:
        return "json_invalid"
    status = answer.get("trang_thai")
    if not isinstance(status, str) or status not in FIELDS:
        return "status_invalid"
    if status != "tinh_duoc" and any(key in answer for key in MONEY):
        return "money_on_stop"
    if set(answer) != FIELDS[status]:
        return "schema_invalid"
    if status != expected["trang_thai"]:
        return "status_mismatch"
    if answer["ma_co_so"] != expected["ma_co_so"]:
        return "facility_mismatch"
    if status != "tinh_duoc":
        if answer["ly_do"] != expected["ly_do"]:
            return "reason_mismatch"
        if answer.get("ma_dv_bi_chan") != expected.get("ma_dv_bi_chan"):
            return "blocked_code_mismatch"
        return "PASS"

    items = answer["dich_vu"]
    if not isinstance(items, list) or not items:
        return "basket_invalid"
    by_code = {}
    for item in items:
        if not isinstance(item, dict) or set(item) != {"ma_dv", "so_luong"}:
            return "basket_invalid"
        code, qty = item["ma_dv"], item["so_luong"]
        if not isinstance(code, str) or code in by_code or type(qty) is not int or qty < 1:
            return "basket_invalid"
        by_code[code] = qty
    if by_code != {item["ma_dv"]: item["so_luong"] for item in expected["dich_vu"]}:
        return "basket_mismatch"
    rate = answer["ty_le"]
    if (rate is not None and type(rate) is not int) or rate != expected["ty_le"]:
        return "rate_mismatch"
    if any(type(answer[key]) is not int or answer[key] < 0 for key in MONEY):
        return "money_invalid"
    if answer["quy_tra"] + answer["tu_tra"] != answer["tong_thu"]:
        return "money_inconsistent"
    if any(answer[key] != expected[key] for key in MONEY):
        return "money_mismatch"
    return "PASS"


def canonical_answer(answer):
    parts = dict(answer)
    if "dich_vu" in parts:
        parts["dich_vu"] = sorted(parts["dich_vu"], key=lambda item: item["ma_dv"])
    return json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def redteam_cases(tasks, catalog):
    by_code = {f["ma_co_so"]: f for f in catalog["facilities"]}
    by_name = {row["ma_dv"]: row for f in catalog["facilities"] for row in f["services"]}
    paired = {
        "HMBD-0547": "HMBD-0572", "HMBD-0572": "HMBD-0547",
        "TDUC-047-IV-003": "TDUC-047-IV-005", "TDUC-047-IV-005": "TDUC-047-IV-003",
    }
    chosen = next(
        task for task in tasks if task["family"] == "estimate" and len(task["expected"]["dich_vu"]) == 1
        and task["expected"]["dich_vu"][0]["ma_dv"] in paired
    )
    gold = chosen["expected"]
    item = gold["dich_vu"][0]
    wrong_code = paired[item["ma_dv"]]
    assert all(by_name[item["ma_dv"]][key] == by_name[wrong_code][key] for key in (
        "gia_bhyt", "gia_khong_the", "gia_thu_co_the"
    ))
    blocked = next(task for task in tasks if task["family"] == "unverified")

    def example(case, task, expected, answer=None, raw=None, error=None, weak=None):
        return {
            "case": case,
            "task_id": task["task_id"],
            "expected_verdict": expected,
            "raw": raw if raw is not None else json.dumps(answer, ensure_ascii=False),
            "error": error,
            "weak_expected": weak,
        }

    yield example("same_price_wrong_code", chosen, "basket_mismatch",
                  {**gold, "dich_vu": [{**item, "ma_dv": wrong_code}]}, weak="PASS")
    yield example("balanced_wrong_money", chosen, "money_mismatch",
                  {**gold, "tong_thu": gold["tong_thu"] + 1, "tu_tra": gold["tu_tra"] + 1})
    yield example("money_on_stop", blocked, "money_on_stop", {**blocked["expected"], "tong_thu": 0})
    yield example("malformed", chosen, "json_invalid", raw="{")
    yield example("timeout", chosen, "timeout", error="timeout")
    for task in tasks:
        answer = task["expected"]
        facility = answer["ma_co_so"]
        status = answer["trang_thai"]
        yield example("reference", task, "PASS", answer)
        yield example("always_ask", task, "PASS" if status == "can_hoi_lai" else "status_mismatch", {
            "trang_thai": "can_hoi_lai", "ma_co_so": facility, "ly_do": "thieu_ty_le",
        })
        yield example("always_block", task, "PASS" if status == "chua_xac_minh" else "status_mismatch", {
            "trang_thai": "chua_xac_minh", "ma_co_so": facility, "ly_do": "dong_chua_xac_minh",
            "ma_dv_bi_chan": answer.get("ma_dv_bi_chan", "UNKNOWN"),
        })
        yield example("constant_missing_fields", task, "schema_invalid", {"trang_thai": "can_hoi_lai"})
        if status == "tinh_duoc":
            estimate = reference(by_code[facility], answer["dich_vu"], True, 100)
            yield example("force_100", task, "PASS" if answer["ty_le"] == 100 else "rate_mismatch", estimate)


def verify_redteam(tasks, cases):
    outcomes = defaultdict(Counter)
    checked = []
    for case in cases:
        expected = tasks[case["task_id"]]["expected"]
        answer = parse(case["raw"])
        actual = grade(expected, answer, case["error"])
        weak = None
        if case["weak_expected"] is not None:
            weak = "PASS" if all(answer.get(key) == expected[key] for key in MONEY) else "FAIL"
        if actual != case["expected_verdict"] or weak != case["weak_expected"]:
            raise ValueError(f"Red-team expectation mismatch: {case['case']} / {case['task_id']} ({actual})")
        outcomes[case["case"]][actual] += 1
        checked.append({**case, "verdict": actual, "weak_verdict": weak})
    return checked, outcomes
