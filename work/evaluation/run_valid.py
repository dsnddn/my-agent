#!/usr/bin/env python3
"""valid 채점: 고칠 때 쓰지 않은 연락 11~20번을 앱과 같은 순서(card_engine, card_cleanup)로 한 번만 처리한다."""

from __future__ import annotations

import copy
import csv
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "work" / "server"))
sys.path.insert(0, str(ROOT / "work" / "evaluation"))

import card_cleanup
import card_engine
import solar_proxy
from run_card_eval import format_result

CONTACTS = ROOT / "eval" / "contacts.csv"
OUT_CSV = ROOT / "work" / "valid.csv"
OUT_CARDS = ROOT / "work" / "valid-cards.json"


def run_case(case_id: int, path: Path | None = None) -> dict:
    path = path or ROOT / "eval" / "valid" / f"case-{case_id}.txt"
    text = path.read_text(encoding="utf-8-sig")
    record = {"id": case_id, "tokens": 0}

    def ask(system, user, schema, name):
        answer, model, tokens = solar_proxy.call_solar(system, user, schema, name)
        record.update(model=model, tokens=record["tokens"] + tokens, answer=copy.deepcopy(answer))
        return answer

    started = time.perf_counter()
    try:
        parsed = card_engine.parse_case(text)
        card = card_engine.make_card(parsed.new_contact, parsed.cards, CONTACTS, ask)
        record["engine_result"] = format_result(card)
        card = card_cleanup.tidy(card, parsed.new_contact, parsed.cards)
        record.update(result=format_result(card), card=card)
    except Exception as exc:
        record["result"] = f"실패: {exc}"
    record["seconds"] = round(time.perf_counter() - started, 1)
    return record


def main() -> int:
    if OUT_CSV.exists():
        print("이미 실행했습니다. valid는 한 번만 잽니다.")
        return 1
    records = []
    for case_id in range(11, 21):
        records.append(run_case(case_id))
        print(case_id, records[-1]["result"], flush=True)
    OUT_CARDS.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    with OUT_CSV.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "입력", "결과"])
        writer.writerows([r["id"], f"eval/valid/case-{r['id']}.txt", r["result"]] for r in records)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
