"""업무 폴더의 문서를 맥락 카드의 할 일에 연결하는 모듈."""

from __future__ import annotations

import copy
import hashlib
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import card_engine
import work_memo

READ_LIMIT = 20_000
READ_EXTENSIONS = (".txt", ".md")
PROMPT_NAME = "folder_prompt.txt"
SENT_RE = re.compile(r"(보냈|보내\s*드렸|보냈음|보냈어요|알려\s*드렸|알려\s*드림|알려드렸|전달했|전달드렸|보냄|발송함|발송했|전달함|안내함|안내\s*드렸|안내\s*드림)")
HEDGE_RE = re.compile(r"(아직|예정|필요|않음|안\s*함|못)")


def _normalize(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _digest(text: str) -> str:
    return hashlib.sha256(_normalize(text).encode("utf-8")).hexdigest()


def _format_at(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")


def _iso_at(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).isoformat(timespec="seconds")


def _read_document(path: Path) -> tuple[str | None, str]:
    if path.suffix.lower() not in READ_EXTENSIONS:
        return None, "지원하지 않는 형식이에요."
    try:
        raw = path.read_bytes()[:READ_LIMIT]
    except OSError as exc:
        return None, f"파일을 읽지 못했어요: {exc}"
    for encoding in ("utf-8", "cp949"):
        try:
            return raw.decode(encoding), ""
        except UnicodeDecodeError:
            continue
    return None, "UTF-8과 cp949로 읽지 못했어요."


def _contact_names(contacts: Any) -> set[str]:
    names: set[str] = set()
    for contact in contacts or []:
        if not isinstance(contact, dict):
            continue
        for key in ("이름", "회사", "name", "company"):
            value = contact.get(key)
            if value:
                names.add(str(value).strip())
    return {name for name in names if name}


def _finished_words(cards: Any, name: str) -> set[str]:
    """이 문서가 이미 끝난 일의 자료이면 그 일의 핵심 낱말. 끝난 일의 문서가 남은 다른 일에 붙지 않게 하는 데 쓴다."""
    words: set[str] = set()
    for card in cards or []:
        for item in card.get("done") or []:
            if any(entry.get("source") == name for entry in item.get("work") or []):
                words |= set(card_engine._key_words(item.get("text") or ""))
    return words


def _candidates(cards: Any, contacts: Any, name: str, body: str) -> list[str]:
    haystack = f"{name}\n{body}"
    known = _contact_names(contacts)
    finished = _finished_words(cards, name)
    result: list[str] = []
    seen: set[str] = set()
    for index, card in enumerate(cards or [], 1):
        card_names = {str(card.get("name") or "").strip(), str(card.get("company") or "").strip()}
        card_names.discard("")
        mentioned = {other for other in known if other and other in haystack}
        if mentioned and not (mentioned & card_names):
            continue
        for item in card.get("items") or []:
            if item.get("_done"):
                continue
            prev_id = item.get("prev_id")
            if not isinstance(prev_id, int):
                continue
            words = card_engine._key_words(item.get("text") or "")
            linked = any(entry.get("source") == name for entry in item.get("work") or [])
            if finished and not linked and not finished & set(words):
                continue
            if any(word[:2] in haystack for word in words):
                ref = f"c{index}-i{prev_id}"
                if ref not in seen:
                    seen.add(ref)
                    result.append(ref)
    return result


def _read_folder(folder: Path) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for path in sorted(folder.iterdir()):
        if not path.is_file() or path.is_symlink():
            continue
        if path.name.startswith(".") or path.name.startswith("~$"):
            continue
        text, reason = _read_document(path)
        if text is None:
            found[path.name] = {"name": path.name, "at": _format_at(path.stat().st_mtime), "state": "읽지 못함", "reason": reason, "refs": [], "candidates": []}
            continue
        found[path.name] = {
            "name": path.name,
            "at": _format_at(path.stat().st_mtime),
            "text": text,
            "hash": _digest(text),
            "mtime": path.stat().st_mtime,
        }
    return found


def _bring_to_front(title: str, seconds: float = 4.0) -> None:
    """제목이 title로 시작하는 창을 기다렸다가 다른 창 앞으로 올린다. 브라우저 뒤에 숨지 않게 하려는 것이다."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = []

        def visit(window, _):
            text = ctypes.create_unicode_buffer(300)
            user32.GetWindowTextW(window, text, 300)
            if user32.IsWindowVisible(window) and text.value.lstrip("*").startswith(title):
                found.append(window)
            return True

        user32.EnumWindows(callback(visit), 0)
        if found:
            if user32.IsIconic(found[0]):
                user32.ShowWindow(found[0], 9)  # 최소화되어 있으면 되돌린다.
            for order in (-1, -2):  # 맨 위로 올렸다가 '항상 위'는 바로 푼다.
                user32.SetWindowPos(found[0], order, 0, 0, 0, 0, 0x0043)
            user32.SetForegroundWindow(found[0])
            return
        time.sleep(0.1)


def open_document(folder: Any, name: Any) -> None:
    """업무 폴더에 있는 문서 하나를 이 PC의 메모장으로 연다. 폴더 목록에 있는 이름만 받는다."""
    paths = {path.name: path for path in Path(folder).iterdir() if path.is_file() and not path.is_symlink() and path.suffix.lower() in READ_EXTENSIONS}
    if name not in paths:
        raise ValueError("업무 폴더에 없는 문서예요.")
    if sys.platform != "win32":
        raise ValueError("Windows에서만 문서를 열 수 있어요.")
    subprocess.Popen(["notepad.exe", str(paths[name])])
    threading.Thread(target=_bring_to_front, args=(name,), daemon=True).start()


def check(cards: Any, docs: Any, contacts: Any, folder: Any) -> dict:
    """Solar를 부르지 않고 문서 상태와 정리 전 건수를 돌려준다."""
    folder = Path(folder)
    docs = docs or {}
    found = _read_folder(folder)
    files: list[dict[str, Any]] = []
    for name, info in found.items():
        if "text" not in info:
            files.append(info)
            continue
        candidates = _candidates(cards, contacts, name, info["text"])
        record = docs.get(name) or {}
        refs = list(record.get("refs") or [])
        linked = any(e.get("source") == name for c in cards or [] for i in c.get("items") or [] for e in i.get("work") or [])
        if not candidates and linked:
            files.append({**info, "state": "정리 전", "reason": "이제 관련 없는 문서라 옛 기록을 지워요.", "refs": refs, "candidates": []})
        elif not candidates:
            files.append({**info, "state": "정리됨", "reason": "", "refs": refs, "candidates": []} if _finished_words(cards, name) else {**info, "state": "관련 할 일 없음", "reason": "관련 할 일을 찾지 못했어요.", "refs": refs, "candidates": []})
        elif name not in docs:
            files.append({**info, "state": "정리 전", "reason": "아직 정리하지 않았어요.", "refs": [], "candidates": candidates})
        elif record.get("hash") != info["hash"]:
            files.append({**info, "state": "정리 전", "reason": "문서가 바뀌었어요.", "refs": refs, "candidates": candidates})
        elif any(ref not in refs for ref in candidates):
            files.append({**info, "state": "정리 전", "reason": "새로 살펴볼 할 일이 있어요.", "refs": refs, "candidates": candidates})
        elif record.get("unlinked"):
            files.append({**info, "state": "연결 안 됨", "reason": " / ".join(record["unlinked"]) if isinstance(record["unlinked"], list) else "할 일과 연결되지 않았어요.", "refs": refs, "candidates": candidates})
        else:
            files.append({**info, "state": "정리됨", "reason": "", "refs": refs, "candidates": candidates})
    known = set(found)
    for name, record in docs.items():
        if name in known or not record.get("refs"):
            continue
        files.append({"name": name, "at": record.get("at") or "", "state": "정리 전", "reason": "폴더에서 없어졌어요.", "refs": list(record.get("refs") or []), "candidates": []})
    return {"files": files, "pending": sum(1 for item in files if item["state"] == "정리 전")}


def _has_sent_evidence(quote: str) -> bool:
    return bool(SENT_RE.search(quote or "")) and not HEDGE_RE.search(quote or "")


def _prepare_cards(cards: Any, candidates: list[str]) -> list[dict]:
    allowed = set(candidates)
    prepared = []
    for index, card in enumerate(cards or [], 1):
        copy_card = copy.deepcopy(card)
        copy_card["items"] = [
            copy.deepcopy(item)
            for item in (card.get("items") or [])
            if f"c{index}-i{item.get('prev_id')}" in allowed
        ]
        prepared.append(copy_card)
    return prepared


def _apply_update(card_index: int, item: dict, update: dict, name: str, at: str) -> dict:
    quote = update.get("quote") or ""
    status = update.get("status")
    check = None
    if status == "완료" and not _has_sent_evidence(quote):
        status = "진행"
        check = "완료 근거가 없어요. 보냈거나 알려 준 문장이 확인되어야 해요."
    other_done = any(
        entry.get("status") == "완료" and entry.get("source") not in (None, name)
        for entry in (item.get("work") or [])
    )
    if other_done and status != "완료":
        check = card_engine._append_check(check, "다른 문서로 완료된 뒤라 다시 알려야 하는지 확인해요.")
    previous = next((entry for entry in (item.get("work") or []) if entry.get("source") == name), None)
    entry = {
        "at": at,
        "status": status,
        "summary": update.get("summary"),
        "next": update.get("next"),
        "next_due": update.get("next_due"),
        "next_due_text": update.get("next_due_text"),
        "quote": quote,
        "reason": update.get("reason"),
        "source": name,
        "check": check,
    }
    item["work"] = [entry for entry in (item.get("work") or []) if entry.get("source") != name]
    item["work"].append(entry)
    return {
        "ref": f"c{card_index}-i{item.get('prev_id')}",
        "name": name,
        "at": at,
        "change": "변경" if previous else "연결",
        "status": status,
        "before": previous.get("summary") if previous else None,
        "after": update.get("summary"),
    }


def _reasons(result: dict) -> list[str]:
    """왜 연결하지 못했는지 화면에 보여 줄 문장."""
    reasons = []
    for entry in result.get("unlinked") or []:
        why = (entry.get("update") or {}).get("reason")
        reasons.append(entry["reason"] + (f" ({why})" if why else ""))
    return reasons or ["Solar가 관련된 할 일을 찾지 못했어요."]


def _process(name: str, info: dict, cards: Any, docs: dict, contacts: Any, ask: Callable[..., Any]) -> tuple[list[dict], dict, list[dict], list[dict]]:
    candidates = _candidates(cards, contacts, name, info["text"])
    prepared = _prepare_cards(cards, candidates)
    memo_text = f"일시: {info['at']}\n문서: {name}\n\n{info['text']}"
    result = work_memo.link_memo(memo_text, prepared, ask) if candidates else {}
    new_cards = copy.deepcopy(cards)
    new_docs = copy.deepcopy(docs)
    changes: list[dict] = []
    processed: list[dict] = []
    for update in result.get("linked") or []:
        refs = update.get("refs") or ([update["ref"]] if update.get("ref") else [])
        if not refs:
            continue
        ref = refs[0]
        match = re.fullmatch(r"c(\d+)-i(\d+)", ref)
        if not match:
            continue
        index, item_id = int(match.group(1)), int(match.group(2))
        if index > len(new_cards):
            continue
        card = new_cards[index - 1]
        item = next((entry for entry in (card.get("items") or []) if entry.get("prev_id") == item_id), None)
        if item is None:
            continue
        changes.append(_apply_update(index, item, update, name, _iso_at(info["mtime"])))
    processed.append({"name": name, "at": info["at"], "text": info["text"]})
    relinked = {c["ref"] for c in changes}
    for index, card in enumerate(new_cards, 1):
        for item in card.get("items") or []:
            ref = f"c{index}-i{item.get('prev_id')}"
            for entry in list(item.get("work") or []):
                if entry.get("source") == name and ref not in relinked:
                    item["work"].remove(entry)
                    changes.append({"ref": ref, "name": name, "at": info["at"], "change": "제거", "status": entry.get("status"), "before": entry.get("summary"), "after": None})
    new_docs[name] = {"hash": _digest(info["text"]), "at": info["at"], "refs": candidates, "unlinked": [] if result.get("linked") else _reasons(result)}
    return new_cards, new_docs, changes, processed


def sync(cards: Any, docs: Any, contacts: Any, ask: Callable[..., Any], folder: Any) -> dict:
    cards = copy.deepcopy(cards or [])
    docs = copy.deepcopy(docs or {})
    contacts = contacts or []
    folder = Path(folder)
    prompt_path = Path(__file__).resolve().with_name(PROMPT_NAME)
    folder_prompt = prompt_path.read_text(encoding="utf-8-sig")
    stats = {"calls": 0, "usage": {"total_tokens": 0}, "model": ""}

    def wrapped(system: str, user: str, schema: dict, name: str) -> Any:
        stats["calls"] += 1
        result = ask(folder_prompt, user, schema, name)
        if isinstance(result, tuple):
            answer, used_model, tokens = result
            stats["model"] = used_model or stats["model"]
            stats["usage"]["total_tokens"] += int(tokens or 0)
        else:
            answer = result
        return answer

    changes: list[dict] = []
    processed: list[dict] = []
    errors: list[dict] = []
    while True:
        result = check(cards, docs, contacts, folder)
        pending = [item for item in result["files"] if item["state"] == "정리 전"]
        if not pending:
            break
        info = pending[0]
        if info["name"] not in _read_folder(folder):
            for index, card in enumerate(cards, 1):
                for item in card.get("items") or []:
                    for entry in list(item.get("work") or []):
                        if entry.get("source") == info["name"]:
                            item["work"].remove(entry)
                            changes.append({"ref": f"c{index}-i{item.get('prev_id')}", "name": info["name"], "at": info.get("at") or "", "change": "제거", "status": entry.get("status"), "before": entry.get("summary"), "after": None})
            docs.pop(info["name"], None)
            processed.append({"name": info["name"], "at": info.get("at") or "", "text": ""})
            continue
        try:
            new_cards, new_docs, file_changes, file_processed = _process(info["name"], info, cards, docs, contacts, wrapped)
        except Exception as exc:
            errors.append({"name": info["name"], "error": str(exc)})
            break
        cards, docs = new_cards, new_docs
        changes.extend(file_changes)
        processed.extend(file_processed)
    final = check(cards, docs, contacts, folder)
    return {
        "cards": cards,
        "docs": docs,
        "changes": changes,
        "processed": processed,
        "errors": errors,
        "calls": stats["calls"],
        "model": stats["model"],
        "usage": stats["usage"],
        "files": final["files"],
        "pending": final["pending"],
    }