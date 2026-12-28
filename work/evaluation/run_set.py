#!/usr/bin/env python3
"""연락 묶음 하나를 앱과 같은 순서(card_engine, card_cleanup)로 한 번 처리한다. 기대 답은 읽지 않는다.

예: python work/evaluation/run_set.py work/valid2.csv eval/valid2/case-31.txt eval/valid2/case-32.txt
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import run_valid


def main() -> int:
    out = Path(sys.argv[1])
    if out.exists():
        print("이미 실행했습니다:", out)
        return 1
    records = []
    for name in sys.argv[2:]:
        path = Path(name)
        case_id = int(path.stem.split("-")[1])
        records.append(run_valid.run_case(case_id, path))
        print(case_id, records[-1]["result"], flush=True)
    out.with_name(out.stem + "-cards.json").write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    with out.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "입력", "결과"])
        writer.writerows([r["id"], Path(name).as_posix(), r["result"]] for r, name in zip(records, sys.argv[2:]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
