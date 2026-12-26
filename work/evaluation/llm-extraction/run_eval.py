#!/usr/bin/env python3
"""Compare rules-only extraction with Solar extraction on the raw-text pilot.

Rules-only is always evaluated. Solar is optional and requires the proxy to be
running and UPSTAGE_API_KEY to be set. Results are written to results.json.
"""

from __future__ import annotations

import argparse
import json
import re
import urllib.error
import urllib.request
from difflib import SequenceMatcher
from pathlib import Path

from quickjs import Context

BASE_DIR = Path(__file__).resolve().parent
ROOT = BASE_DIR.parents[2]
DATASET_PATH = ROOT / "work" / "evaluation" / "extraction-eval" / "dataset.json"
RESULTS_PATH = BASE_DIR / "results.json"


def load_js_parser() -> str:
    html = (ROOT / "work" / "app" / "mvp.html").read_text(encoding="utf-8")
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
        return {"precision": 0.0 if actual else 1.0, "recall": 1.0, "tp": 0, "fp": len(actual), "fn": 0}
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
    return {"precision": round(precision, 4), "recall": round(recall, 4), "tp": strict_tp, "fp": fp, "fn": fn}


def mean(values: list[float]) -> float:
    return round(sum(values) / len(values), 4) if values else 0.0


def aggregate(rows: list[dict]) -> dict:
    def rate(field: str) -> float:
        values = [1.0 for row in rows if row.get("checks", {}).get(field, {}).get("ok") is True]
        return round(len(values) / len(rows), 4) if rows else 0.0

    tp = sum(row.get("checks", {}).get("requests", {}).get("tp", 0) for row in rows)
    fp = sum(row.get("checks", {}).get("requests", {}).get("fp", 0) for row in rows)
    fn = sum(row.get("checks", {}).get("requests", {}).get("fn", 0) for row in rows)
    precision = round(tp / (tp + fp), 4) if tp + fp else 0.0
    recall = round(tp / (tp + fn), 4) if tp + fn else 0.0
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


def rules_case(ctx: Context, case: dict) -> dict:
    payload = json.dumps({"kind": "문자" if case["channel"] == "문자" else "메일", "at": case["at"], "value": case["raw"]}, ensure_ascii=False)
    actual = json.loads(ctx.eval(f"JSON.stringify(__api.parseText({payload}))"))
    expected = case["expect"]
    checks = {}
    for field in ("category", "urgency", "dept", "name"):
        actual_value = actual.get("mailMeta", {}).get(field) if field in ("category", "urgency", "dept") else actual.get(field)
        checks[field] = {"expected": expected.get(field), "actual": actual_value, "ok": actual_value == expected.get(field)}
    request_score = score_requests(actual.get("requests") or [], expected.get("requestSentences") or [])
    checks["requests"] = {**request_score, "ok": request_score["precision"] == 1.0 and request_score["recall"] == 1.0}
    ok = all(item["ok"] for item in checks.values()) and request_score["precision"] == 1.0 and request_score["recall"] == 1.0
    if "due" in expected:
        resolved = [
            ctx.eval(f"JSON.stringify(__api.resolveDue({json.dumps(sentence)}, '2026-12-24'))")
            for sentence in actual.get("requests") or []
        ]
        checks["due"] = {"expected": expected["due"], "actual": next((item for item in resolved if item and expected["due"] in item), None), "ok": any(item and expected["due"] in item for item in resolved)}
        ok = ok and checks["due"]["ok"]
    return {"id": case["id"], "split": case["split"], "checks": checks, "ok": ok}


def solar_case(base_url: str, case: dict) -> dict:
    payload = json.dumps({"text": case["raw"], "kind": "문자" if case["channel"] == "문자" else "메일", "at": case["at"]}, ensure_ascii=False)
    request = Request(base_url.rstrip("/") + "/api/extract", data=payload.encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return {"id": case["id"], "split": case["split"], "ok": False, "error": f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')[:300]}"}
    except Exception as exc:
        return {"id": case["id"], "split": case["split"], "ok": False, "error": str(exc)}
    if not body.get("ok"):
        return {"id": case["id"], "split": case["split"], "ok": False, "error": body.get("error", "Solar 실패")}
    data = body["data"]
    requests = [item.get("text", "") for item in data.get("requests") or [] if item.get("text")]
    commitments = []
    for item in data.get("commitments") or []:
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        commitments.append(f"[선택] {text}" if item.get("optional") else text)
    actual = {
        "mailMeta": {"category": data.get("category"), "urgency": data.get("urgency"), "dept": data.get("dept")},
        "name": data.get("name") or "보낸사람 미확인",
        "requests": requests,
        "commitments": commitments,
        "unanswered": data.get("unanswered") or (" / ".join(requests) if requests else ""),
        "progress": data.get("progress") or ("회신 대기" if requests else "기록 없음"),
    }
    expected = case["expect"]
    checks = {}
    for field in ("category", "urgency", "dept", "name"):
        actual_value = actual.get("mailMeta", {}).get(field) if field in ("category", "urgency", "dept") else actual.get(field)
        checks[field] = {"expected": expected.get(field), "actual": actual_value, "ok": actual_value == expected.get(field)}
    request_score = score_requests(requests, expected.get("requestSentences") or [])
    checks["requests"] = {**request_score, "ok": request_score["precision"] == 1.0 and request_score["recall"] == 1.0}
    ok = all(item["ok"] for item in checks.values()) and request_score["precision"] == 1.0 and request_score["recall"] == 1.0
    return {"id": case["id"], "split": case["split"], "checks": checks, "ok": ok, "raw": data}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--solar", action="store_true", help="also run the local Solar proxy")
    parser.add_argument("--base-url", default="http://127.0.0.1:8765")
    parser.add_argument("--out", default=str(RESULTS_PATH))
    args = parser.parse_args()

    dataset = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    ctx = Context()
    ctx.eval(load_js_parser())
    ctx.eval("globalThis.__api = { parseText, resolveDue, normText, normPhone, normEmail, normDomain };")

    rules = [rules_case(ctx, case) for case in dataset["cases"]]
    solar = [solar_case(args.base_url, case) for case in dataset["cases"]] if args.solar else []

    date_results = []
    for test in dataset["dateTests"]:
        actual = ctx.eval(f"JSON.stringify(__api.resolveDue({json.dumps(test['text'])}, {json.dumps(dataset['baseDate'])}))")
        actual_value = json.loads(actual) if actual not in ("null", "") else None
        date_results.append({"id": test["id"], "expected": test["expected"], "actual": actual_value, "ok": actual_value == test["expected"]})

    normalization_results = []
    for test in dataset["normalizationTests"]:
        actual = ctx.eval(f"JSON.stringify(__api.{test['fn']}({json.dumps(test['value'])}))")
        actual_value = json.loads(actual)
        normalization_results.append({"id": test["id"], "fn": test["fn"], "expected": test["expected"], "actual": actual_value, "ok": actual_value == test["expected"]})

    report = {
        "rules": {
            "cases": rules,
            "summary": {
                "tune": aggregate([row for row in rules if row["split"] == "tune"]),
                "holdout": aggregate([row for row in rules if row["split"] == "holdout"]),
                "all": aggregate(rules),
            },
            "date": {"total": len(date_results), "passed": sum(1 for row in date_results if row["ok"])},
            "normalization": {"total": len(normalization_results), "passed": sum(1 for row in normalization_results if row["ok"])},
        },
        "solar": {"cases": solar, "summary": ({"total": len(solar), "passed": sum(1 for row in solar if row.get("ok"))} if solar else None)},
        "dateTests": date_results,
        "normalizationTests": normalization_results,
    }
    RESULTS_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["rules"]["summary"], ensure_ascii=False, indent=2))
    print(f"date: {report['rules']['date']['passed']}/{report['rules']['date']['total']}")
    print(f"normalization: {report['rules']['normalization']['passed']}/{report['rules']['normalization']['total']}")
    if solar:
        print(f"solar: {report['solar']['summary']}")
    else:
        print("solar: skipped (start the proxy and use --solar, or set UPSTAGE_API_KEY)")
    print(f"wrote {RESULTS_PATH}")


if __name__ == "__main__":
    main()