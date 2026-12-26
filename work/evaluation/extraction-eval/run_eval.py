#!/usr/bin/env python3
"""Run the app's raw-text parser and normalization helpers against a labeled dataset.

The parser code is extracted from work/app/mvp.html at run time, so the harness
tests the actual app code rather than a copy. Results are written to results.json.
"""

from __future__ import annotations

import json
import re
from difflib import SequenceMatcher
from pathlib import Path

from quickjs import Context

BASE_DIR = Path(__file__).resolve().parent
ROOT = BASE_DIR.parents[2]
APP_PATH = ROOT / "work" / "app" / "mvp.html"
DATASET_PATH = BASE_DIR / "dataset.json"
RESULTS_PATH = BASE_DIR / "results.json"


def load_js_parser() -> str:
    html = APP_PATH.read_text(encoding="utf-8")
    start = html.index("function normText")
    end = html.index("const FIXTURES")
    return html[start:end]


def norm_ws(value: object) -> str:
    return re.sub(r"\s+", " ", str(value)).strip().lower()


def similarity(left: str, right: str) -> float:
    return SequenceMatcher(None, norm_ws(left), norm_ws(right)).ratio()


def extra_ratio(actual: str, expected: str) -> float:
    actual_tokens = set(re.findall(r"\S+", norm_ws(actual)))
    expected_tokens = set(re.findall(r"\S+", norm_ws(expected)))
    if not actual_tokens:
        return 1.0
    return len(actual_tokens - expected_tokens) / len(actual_tokens)


def score_requests(actual: list[str], expected: list[str]) -> dict:
    actual = [str(item) for item in actual]
    expected = [str(item) for item in expected]
    if not expected:
        return {
            "precision": 0.0 if actual else 1.0,
            "recall": 1.0,
            "tp": 0,
            "fp": len(actual),
            "fn": 0,
            "matched": [],
        }

    matched = [False] * len(expected)
    strict_tp = 0
    for actual_sentence in actual:
        best_index = None
        best_score = 0.0
        for index, expected_sentence in enumerate(expected):
            score = similarity(actual_sentence, expected_sentence)
            if score > best_score:
                best_score = score
                best_index = index
        if best_index is not None and best_score >= 0.6:
            matched[best_index] = True
            if extra_ratio(actual_sentence, expected[best_index]) <= 0.25:
                strict_tp += 1

    fn = sum(1 for item in matched if not item)
    fp = len(actual) - strict_tp
    precision = strict_tp / len(actual) if actual else 0.0
    recall = (len(expected) - fn) / len(expected)
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "tp": strict_tp,
        "fp": fp,
        "fn": fn,
        "matched": [expected[i] for i, ok in enumerate(matched) if ok],
    }


def mean(values: list[float]) -> float:
    return round(sum(values) / len(values), 4) if values else 0.0


def main() -> None:
    dataset = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    js = load_js_parser()
    ctx = Context()
    ctx.eval(js)
    ctx.eval("globalThis.__api = { parseText, resolveDue, normText, normPhone, normEmail, normDomain };")

    case_results = []
    for case in dataset["cases"]:
        result = {
            "id": case["id"],
            "split": case["split"],
            "channel": case["channel"],
            "ok": True,
            "checks": {},
            "errors": [],
        }
        try:
            payload = json.dumps(
                {
                    "kind": "문자" if case["channel"] == "문자" else "메일",
                    "at": case["at"],
                    "value": case["raw"],
                },
                ensure_ascii=False,
            )
            parsed = ctx.eval(f"JSON.stringify(__api.parseText({payload}))")
            actual = json.loads(parsed)
        except Exception as exc:  # noqa: BLE001 - report parser failures per case
            result["ok"] = False
            result["errors"].append(f"parser exception: {exc}")
            case_results.append(result)
            continue

        expected = case["expect"]
        checks = {}
        for field in ("category", "urgency", "dept", "name"):
            actual_value = (
                actual.get("mailMeta", {}).get(field)
                if field in ("category", "urgency", "dept")
                else actual.get(field)
            )
            checks[field] = {
                "expected": expected.get(field),
                "actual": actual_value,
                "ok": actual_value == expected.get(field),
            }
            if not checks[field]["ok"]:
                result["ok"] = False

        request_score = score_requests(actual.get("requests") or [], expected.get("requestSentences") or [])
        checks["requests"] = request_score
        if request_score["precision"] < 1.0 or request_score["recall"] < 1.0:
            result["ok"] = False

        result["checks"] = checks
        result["actual"] = {
            "category": actual.get("mailMeta", {}).get("category"),
            "urgency": actual.get("mailMeta", {}).get("urgency"),
            "dept": actual.get("mailMeta", {}).get("dept"),
            "name": actual.get("name"),
            "company": actual.get("company"),
            "requests": actual.get("requests") or [],
            "commitments": actual.get("commitments") or [],
        }
        if "due" in expected:
            resolved = [
                ctx.eval(f"JSON.stringify(__api.resolveDue({json.dumps(sentence)}, {json.dumps(dataset['baseDate'])}))")
                for sentence in actual.get("requests") or []
            ]
            result["checks"]["due"] = {
                "expected": expected["due"],
                "actual": next((item for item in resolved if item and expected["due"] in item), None),
                "ok": any(item and expected["due"] in item for item in resolved),
            }
            if not result["checks"]["due"]["ok"]:
                result["ok"] = False
        case_results.append(result)

    def aggregate(rows: list[dict]) -> dict:
        def rate(field: str) -> float:
            values = [
                1.0
                for row in rows
                if row.get("checks", {}).get(field, {}).get("ok") is True
            ]
            return round(len(values) / len(rows), 4) if rows else 0.0

        request_tp = sum(row.get("checks", {}).get("requests", {}).get("tp", 0) for row in rows)
        request_fp = sum(row.get("checks", {}).get("requests", {}).get("fp", 0) for row in rows)
        request_fn = sum(row.get("checks", {}).get("requests", {}).get("fn", 0) for row in rows)
        precision = round(request_tp / (request_tp + request_fp), 4) if request_tp + request_fp else 0.0
        recall = round(request_tp / (request_tp + request_fn), 4) if request_tp + request_fn else 0.0
        f1 = round(2 * precision * recall / (precision + recall), 4) if precision + recall else 0.0
        return {
            "total": len(rows),
            "passed": sum(1 for row in rows if row.get("ok")),
            "category_accuracy": rate("category"),
            "urgency_accuracy": rate("urgency"),
            "dept_accuracy": rate("dept"),
            "name_accuracy": rate("name"),
            "request_precision_micro": precision,
            "request_recall_micro": recall,
            "request_f1_micro": f1,
        }

    tune = [row for row in case_results if row["split"] == "tune"]
    holdout = [row for row in case_results if row["split"] == "holdout"]

    date_results = []
    for test in dataset["dateTests"]:
        try:
            actual = ctx.eval(
                f"JSON.stringify(__api.resolveDue({json.dumps(test['text'])}, {json.dumps(dataset['baseDate'])}))"
            )
            actual_value = json.loads(actual) if actual not in ("null", "") else None
        except Exception as exc:  # noqa: BLE001
            actual_value = f"ERROR: {exc}"
        date_results.append(
            {
                "id": test["id"],
                "text": test["text"],
                "expected": test["expected"],
                "actual": actual_value,
                "ok": actual_value == test["expected"],
            }
        )

    normalization_results = []
    for test in dataset["normalizationTests"]:
        try:
            actual = ctx.eval(f"JSON.stringify(__api.{test['fn']}({json.dumps(test['value'])}))")
            actual_value = json.loads(actual)
        except Exception as exc:  # noqa: BLE001
            actual_value = f"ERROR: {exc}"
        normalization_results.append(
            {
                "id": test["id"],
                "fn": test["fn"],
                "value": test["value"],
                "expected": test["expected"],
                "actual": actual_value,
                "ok": actual_value == test["expected"],
            }
        )

    coverage = {
        "company_non_empty": sum(1 for row in case_results if (row.get("actual") or {}).get("company")),
        "commitments_default": sum(
            1
            for row in case_results
            if (row.get("actual") or {}).get("commitments") == ["문의 확인 후 회신드리겠습니다"]
        ),
        "cases_with_due_expectation": sum(1 for case in dataset["cases"] if "due" in case["expect"]),
        "cases_with_due_resolved": sum(
            1
            for row in case_results
            if row.get("checks", {}).get("due", {}).get("ok") is True
        ),
    }

    report = {
        "app": str(APP_PATH),
        "dataset": str(DATASET_PATH),
        "baseDate": dataset["baseDate"],
        "summary": {
            "extraction_tune": aggregate(tune),
            "extraction_holdout": aggregate(holdout),
            "extraction_all": aggregate(case_results),
            "date": {
                "total": len(date_results),
                "passed": sum(1 for row in date_results if row["ok"]),
            },
            "normalization": {
                "total": len(normalization_results),
                "passed": sum(1 for row in normalization_results if row["ok"]),
            },
            "coverage": coverage,
        },
        "cases": case_results,
        "dateTests": date_results,
        "normalizationTests": normalization_results,
    }
    RESULTS_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("== extraction ==")
    for split, rows in (("tune", tune), ("holdout", holdout)):
        stats = aggregate(rows)
        print(
            f"{split}: passed {stats['passed']}/{stats['total']} | "
            f"category {stats['category_accuracy']:.2%} | urgency {stats['urgency_accuracy']:.2%} | "
            f"dept {stats['dept_accuracy']:.2%} | name {stats['name_accuracy']:.2%} | "
            f"request P/R/F1 {stats['request_precision_micro']:.2%}/{stats['request_recall_micro']:.2%}/{stats['request_f1_micro']:.2%}"
        )
    print(f"failed cases: {', '.join(row['id'] for row in case_results if not row['ok']) or 'none'}")
    print("\n== date resolution ==")
    print(f"{sum(1 for row in date_results if row['ok'])}/{len(date_results)} passed")
    for row in date_results:
        if not row["ok"]:
            print(f"  {row['id']}: expected {row['expected']}, actual {row['actual']} | {row['text']}")
    print("\n== normalization ==")
    print(f"{sum(1 for row in normalization_results if row['ok'])}/{len(normalization_results)} passed")
    for row in normalization_results:
        if not row["ok"]:
            print(f"  {row['id']} {row['fn']}: expected {row['expected']!r}, actual {row['actual']!r}")
    print(f"\nwrote {RESULTS_PATH}")


if __name__ == "__main__":
    main()