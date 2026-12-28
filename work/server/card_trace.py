"""연락 한 건을 정리할 때 Solar가 한 판단과 그 뒤 코드가 고친 것을 화면에 보여 줄 모양으로 만든다."""

from __future__ import annotations

import re


def _squash(value) -> str:
    return "".join(str(value or "").split())


def _find(item: dict, rows: list[dict]) -> dict | None:
    """Solar의 답 한 건이 정리된 카드의 어느 할 일이 되었는지 찾는다."""
    if item.get("change") != "추가":
        return next((row for row in rows if row.get("prev_id") == item.get("prev_id")), None)
    new = [row for row in rows if row.get("change") == "추가"]
    return next((row for row in new if row.get("text") == item.get("text")), None) or next(
        (row for row in new if item.get("quote") and row.get("quote") == item.get("quote")), None
    )


def build(text: str, answer: dict, card: dict, previous: dict | None, call: dict) -> dict:
    """answer는 Solar가 보낸 그대로의 답, card는 코드 검사까지 거친 결과다."""
    before = {item.get("prev_id"): item for item in (previous or {}).get("items") or []}
    items, done = card.get("items") or [], card.get("done") or []
    decisions, fixes, matched = [], [], []
    quotes = found = 0
    for item in answer.get("items") or []:
        if not isinstance(item, dict) or item.get("change") == "유지":
            continue
        old = before.get(item.get("prev_id")) or {}
        name = item.get("text") or old.get("text") or ""
        decisions.append({
            "change": item.get("change"), "kind": item.get("kind"), "text": name, "due": item.get("due"),
            "prevDue": old.get("due"), "quote": item.get("quote"), "reason": item.get("reason"),
        })
        if item.get("quote"):
            quotes += 1
            found += _squash(item["quote"]) in _squash(text)
        final = _find(item, items + done)
        if final is None:
            fixes.append(f"따로 올리지 않음: {name}")
            continue
        matched.append(id(final))
        if item.get("change") == "완료":
            if any(final is row for row in items):
                fixes.append(f"끝났다는 말이 없어 남김: {name}")
            continue
        if item.get("due") != final.get("due"):
            fixes.append(f"기한 고침: {name} {item.get('due') or '없음'} → {final.get('due') or '없음'}")
        if item.get("kind") != final.get("kind"):
            fixes.append(f"분류 고침: {name} {item.get('kind')} → {final.get('kind')}")
    for row in items:
        if row.get("change") == "추가" and id(row) not in matched:
            fixes.append(f"원문에서 찾아 넣음: {row.get('text')}")
    return {
        **call,
        "lines": len(re.findall(r"^\s*(?:상대|나):", text, re.M)),
        "previous": len(before),
        "decisions": decisions,
        "quotes": quotes,
        "quotesFound": found,
        "fixes": fixes,
        "answer": answer,
    }
