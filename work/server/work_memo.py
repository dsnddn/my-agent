"""업무 메모를 맥락 카드의 항목에 연결하는 모듈."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import card_engine

STATUSES = ("접수", "진행", "완료", "보류")
RELATIVE_WORDS = ("오늘", "내일", "모레", "이번 주", "다음 주")


def _memo_schema() -> dict:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["updates"],
        "properties": {
            "updates": {"type": "array", "items": {"$ref": "#/$defs/update"}},
        },
        "$defs": {
            "update": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "refs",
                    "status",
                    "summary",
                    "next",
                    "next_due",
                    "next_due_text",
                    "quote",
                    "reason",
                ],
                "properties": {
                    "refs": {"type": "array", "items": {"type": "string"}},
                    "status": {"type": "string", "enum": list(STATUSES)},
                    "summary": {"type": "string"},
                    "next": {"type": ["string", "null"]},
                    "next_due": {"type": ["string", "null"]},
                    "next_due_text": {"type": ["string", "null"]},
                    "quote": {"type": "string"},
                    "reason": {"type": "string"},
                },
            }
        },
    }


def _memo_date(memo_text: str) -> datetime:
    match = re.search(r"(?m)^일시:\s*(.+)$", memo_text)
    if not match:
        raise ValueError("메모에 일시:가 없어요.")
    parsed, _ = card_engine._parse_datetime(match.group(1))
    if parsed is None:
        raise ValueError("일시:의 날짜를 읽지 못했어요.")
    return parsed


def _task_list(cards: list[dict], memo_text: str) -> list[dict]:
    matched = [card for card in cards if card.get("name") and card.get("name") in memo_text]
    if not matched:
        matched = [card for card in cards if card.get("company") and card.get("company") in memo_text]
    selected = matched if matched else cards
    tasks: list[dict] = []
    for card_index, card in enumerate(cards, 1):
        if card not in selected:
            continue
        for item in card.get("items") or []:
            if item.get("_done"):
                continue
            prev_id = item.get("prev_id")
            if not isinstance(prev_id, int):
                continue
            ref = f"c{card_index}-i{prev_id}"
            name = card.get("name") or "상대를 정하지 못했어요"
            company = card.get("company") or ""
            kind = item.get("kind") or "내 약속"
            text = item.get("text") or ""
            due = item.get("due") or "없음"
            line = f"{ref} | {name} ({company}) | {kind} | {text} | {due}"
            tasks.append({"ref": ref, "card": card, "item": item, "line": line})
    return tasks


def _open_refs(tasks: list[dict], memo_text: str) -> list[str]:
    """메모에 상대나 회사가 나오면 그쪽의 남은 할 일을 모두 후보로 낸다."""
    refs = []
    for task in tasks:
        names = (task["card"].get("name"), task["card"].get("company"))
        work = task["item"].get("work") or []
        finished = bool(work) and work[-1].get("status") == "완료"
        if not finished and any(name and name in memo_text for name in names):
            refs.append(task["ref"])
    return refs


def _as_answer(raw: Any) -> dict:
    if isinstance(raw, tuple):
        raw = raw[0]
    if isinstance(raw, str):
        raw = json.loads(raw)
    if not isinstance(raw, dict):
        raise ValueError("Solar 답이 JSON 객체가 아니에요.")
    return raw


def _work_entry(update: dict, memo_at: datetime) -> dict:
    return {
        "at": memo_at.isoformat(),
        "status": update.get("status"),
        "summary": update.get("summary"),
        "next": update.get("next"),
        "next_due": update.get("next_due"),
        "next_due_text": update.get("next_due_text"),
        "quote": update.get("quote"),
        "reason": update.get("reason"),
    }


def _check_next_due(next_due: Any, next_due_text: Any, memo_at: datetime) -> str | None:
    if next_due is None:
        if next_due_text:
            return "다음 할 일 날짜의 날짜를 읽지 못했어요."
        return None
    if not isinstance(next_due, str) or not card_engine._valid_due(next_due):
        return "다음 할 일 날짜가 형식이 맞지 않아요."
    due, _ = card_engine._parse_datetime(next_due)
    if due is None:
        return "다음 할 일 날짜를 읽지 못했어요."
    if not next_due_text:
        return None
    relative = card_engine._relative_due(next_due_text, memo_at.date())
    if relative is not None and due.date() != relative:
        return "다음 할 일 날짜가 메모 날짜와 맞지 않아요."
    if next_due_text in RELATIVE_WORDS or re.search(r"\b\d+\s*일\b", next_due_text):
        if relative is None:
            return "다음 할 일 날짜의 날짜 표현을 읽지 못했어요."
    return None


def link_memo(
    memo_text: str,
    card_list: Any,
    ask: Callable[..., Any],
) -> dict:
    """Link a work memo to unfinished card items and return updated cards plus links."""
    if not isinstance(card_list, list):
        raise ValueError("cards는 배열이어야 해요.")
    cards = card_list
    memo_at = _memo_date(memo_text)
    tasks = _task_list(cards, memo_text)
    by_ref = {task["ref"]: task for task in tasks}

    prompt_path = Path(__file__).resolve().with_name("memo_prompt.txt")
    system = prompt_path.read_text(encoding="utf-8")
    lines = [task["line"] for task in tasks] or ["없음"]
    calendar = card_engine._calendar(memo_at.date())
    user = f"[업무 메모]\n{memo_text}\n\n[할 일 목록]\n" + "\n".join(lines) + f"\n\n[달력]\n{calendar}"

    answer = _as_answer(ask(system, user, _memo_schema(), "memo_link"))
    updates = answer.get("updates")
    if not isinstance(updates, list):
        raise ValueError("Solar 답이 updates 배열이 아니에요.")

    linked: list[dict] = []
    unlinked: list[dict] = []
    for update in updates:
        if not isinstance(update, dict):
            unlinked.append({"reason": "답 형식이 올바르지 않아요.", "candidates": [], "update": None})
            continue
        refs = update.get("refs")
        if not isinstance(refs, list):
            refs = []
        quote = update.get("quote") or ""
        normalized_quote = card_engine._normalize_ws(quote)
        normalized_memo = card_engine._normalize_ws(memo_text)
        status = update.get("status")
        if status not in STATUSES:
            unlinked.append({"reason": "상태 값이 올바르지 않아요.", "candidates": refs, "update": update})
            continue
        if len(refs) != 1:
            reason = "후보가 여러 개예요." if len(refs) > 1 else "후보가 없어요."
            unlinked.append({"reason": reason, "candidates": refs, "update": update})
            continue
        task = by_ref.get(refs[0])
        if task is None:
            unlinked.append({"reason": "목록에 없는 번호예요.", "candidates": refs, "update": update})
            continue
        if not normalized_quote or normalized_quote not in normalized_memo:
            unlinked.append({"reason": "근거 문장이 메모에 없어요.", "candidates": refs, "update": update})
            continue

        # Solar가 하나를 골랐어도 할 일의 핵심 낱말이 메모에 없으면 붙이지 않는다.
        if not any(word[:2] in normalized_memo for word in card_engine._key_words(task["item"].get("text"))):
            unlinked.append({"reason": "메모에 어느 할 일인지 드러나는 말이 없어요.", "candidates": _open_refs(tasks, memo_text) or refs, "update": update})
            continue

        item = task["item"]
        work = _work_entry(update, memo_at)
        item.setdefault("work", []).append(work)
        next_due = update.get("next_due")
        next_due_text = update.get("next_due_text")
        check = _check_next_due(next_due, next_due_text, memo_at)
        if check:
            item["check"] = card_engine._append_check(item.get("check"), check)
        linked.append(
            {
                "ref": task["ref"],
                "card_name": task["card"].get("name") or "",
                "card_company": task["card"].get("company") or "",
                "item_id": task["item"].get("prev_id"),
                "status": status,
                "summary": update.get("summary"),
                "next": update.get("next"),
                "next_due": next_due,
                "next_due_text": next_due_text,
                "quote": quote,
                "reason": update.get("reason"),
                "check": item.get("check") or None,
            }
        )

    return {"cards": cards, "linked": linked, "unlinked": _merge_same(unlinked)}


def _merge_same(unlinked: list[dict]) -> list[dict]:
    """Solar가 한 메모를 여러 줄로 나눠도 이유와 후보가 같으면 한 번만 보여 준다."""
    merged: list[dict] = []
    for entry in unlinked:
        if not any(e["reason"] == entry["reason"] and e["candidates"] == entry["candidates"] for e in merged):
            merged.append(entry)
    return merged