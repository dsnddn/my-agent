#!/usr/bin/env python3
"""Run card_engine.make_card over eval/inputs/case-01..10 and save the results."""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "work" / "server"))

import card_engine
import solar_proxy

INPUTS = ROOT / "eval" / "inputs"
CONTACTS = ROOT / "eval" / "contacts.csv"
OUT_CSV = ROOT / "work" / "run5.csv"
OUT_USAGE = ROOT / "work" / "run5-usage.csv"
OUT_CARDS = ROOT / "work" / "run5-cards.json"


def check_connection() -> bool:
    ok, model, tokens, elapsed, error = solar_proxy.check_solar()
    if not ok:
        print("연결 실패:", error or "원인을 알 수 없어요.")
        return False
    print(f"연결 성공: model={model}, tokens={tokens}, elapsed={elapsed:.3f}")
    return True


def format_result(card: dict) -> str:
    name = card.get("name") or ""
    company = card.get("company") or ""
    display_name = name or "상대 미정"
    header = f"{display_name} ({company})"

    promises: list[str] = []
    requests: list[str] = []
    for item in card.get("items") or []:
        text = item.get("text") or ""
        due = item.get("due") or "기한 없음"
        line = f"{text} ({due})"
        check = item.get("check")
        if check:
            line += f" [확인 필요: {check}]"
        kind = item.get("kind")
        if kind == "내 약속":
            promises.append(line)
        elif kind == "상대 요청":
            requests.append(line)

    promise_part = "; ".join(promises) if promises else "없음"
    request_part = "; ".join(requests) if requests else "없음"
    result = f"{header} / {promise_part} / {request_part}"
    guidance = card.get("guidance")
    if guidance:
        result += f" [안내: {guidance}]"
    return result


def run_case(case_id: int) -> tuple[int, str, str, dict, float, dict, str | None]:
    input_path = INPUTS / f"case-{case_id:02d}.txt"
    text = input_path.read_text(encoding="utf-8-sig")
    started = time.perf_counter()
    usage = {"model": "", "tokens": 0}

    def ask(system: str, user: str, schema: dict, name: str):
        answer, model, tokens = solar_proxy.call_solar(system, user, schema, name)
        usage["model"] = model
        usage["tokens"] += tokens
        return answer

    try:
        parsed = card_engine.parse_case(text)
        card = card_engine.make_card(parsed.new_contact, parsed.cards, CONTACTS, ask)
        elapsed = time.perf_counter() - started
        result = format_result(card)
        cards_record = {"id": case_id, "card": card}
        error = None
    except Exception as exc:
        elapsed = time.perf_counter() - started
        result = f"실패: {exc}"
        cards_record = {"id": case_id, "error": str(exc)}
        error = str(exc)
    return case_id, f"eval/inputs/case-{case_id:02d}.txt", result, usage, elapsed, cards_record, error


def write_outputs(rows: list[dict], usage_rows: list[dict], cards_records: list[dict]) -> None:
    with OUT_CSV.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["id", "입력", "결과"])
        writer.writeheader()
        writer.writerows(rows)
    with OUT_USAGE.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["id", "elapsed_seconds", "model", "tokens"])
        writer.writeheader()
        writer.writerows(usage_rows)
    OUT_CARDS.write_text(json.dumps(cards_records, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run card evaluations")
    parser.add_argument("--only", type=int, default=None, help="run only this case number (1-10)")
    args = parser.parse_args()

    if not check_connection():
        return 1

    if args.only is not None:
        if args.only < 1 or args.only > 10:
            print("--only은 1부터 10까지만 지원합니다.")
            return 2
        case_id, input_path, result, usage, elapsed, cards_record, error = run_case(args.only)
        print(f"{case_id}\t{input_path}\t{result}")
        print(f"elapsed_seconds={elapsed:.3f} model={usage['model'] or '-'} tokens={usage['tokens']}")
        if error:
            print(f"error={error}")
        return 0

    rows: list[dict] = []
    usage_rows: list[dict] = []
    cards_records: list[dict] = []
    for case_id in range(1, 11):
        case_id, input_path, result, usage, elapsed, cards_record, error = run_case(case_id)
        rows.append({"id": case_id, "입력": input_path, "결과": result})
        usage_rows.append(
            {
                "id": case_id,
                "elapsed_seconds": round(elapsed, 3),
                "model": usage["model"],
                "tokens": usage["tokens"],
            }
        )
        cards_records.append(cards_record)
        print(f"{case_id}\t{result}")
        if error:
            print(f"error={error}")

    write_outputs(rows, usage_rows, cards_records)
    print(f"저장: {OUT_CSV}")
    print(f"저장: {OUT_USAGE}")
    print(f"저장: {OUT_CARDS}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())