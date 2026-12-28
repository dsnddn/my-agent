"""Context card engine.

Semantics are delegated to Solar through the injected ``ask`` callable.
Dates, contact resolution, item checks and merging are rule-based.
"""

from __future__ import annotations

import csv
import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, NamedTuple, Sequence

PROMPT_PATH = Path(__file__).with_name("card_prompt.txt")
CONTACTS_PATH = Path.cwd() / "eval" / "contacts.csv"

WEEKDAYS = "월화수목금토일"
DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2}))?")
BRACKET_DATE_RE = re.compile(r"\((\d{1,2})/(\d{1,2})(?:\s*(?:까지|~)\s*(?:(\d{1,2}:\d{2}))?)?\)")
WEEKDAY_RE = re.compile(r"([월화수목금토일])요일")
RELATIVE_RE = re.compile(r"(오늘|내일|모레|이번\s*주|다음\s*주|(\d+)\s*일)")
PHONE_RE = re.compile(r"\d+")


class ParsedCase(NamedTuple):
    cards: list[dict]
    new_contact: str

    @property
    def new_text(self) -> str:
        return self.new_contact


class CardEngineError(ValueError):
    pass


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def _split_case(text: str) -> tuple[str, str]:
    start = text.find("[새 연락]")
    if start == -1:
        return text, ""
    existing = text[:start]
    new = text[start + len("[새 연락]") :]
    if existing.lstrip().startswith("[기존 카드]"):
        existing = existing[existing.find("[기존 카드]") + len("[기존 카드]") :]
    return existing, new


def _parse_name_company(line: str) -> tuple[str, str]:
    line = line.strip()
    company = ""
    match = re.search(r"\(([^)]*)\)\s*$", line)
    if match:
        company = match.group(1).strip()
        line = line[: match.start()].strip()
    title_re = re.compile(r"^(?P<name>.+?)\s+(?P<title>팀장|대리|주임|과장|책임|선임|매니저|대표|사원)$")
    match = title_re.match(line)
    if match:
        return match.group("name").strip(), company
    return line, company


def _parse_datetime(value: str) -> tuple[datetime | None, str]:
    value = (value or "").strip()
    match = DATE_RE.search(value)
    if not match:
        return None, value
    year, month, day = map(int, match.groups()[:3])
    hour = int(match.group(4) or 0)
    minute = int(match.group(5) or 0)
    try:
        parsed = datetime(year, month, day, hour, minute)
    except ValueError:
        return None, value
    return parsed, value[match.end() :].strip()


def _due_from_text(text: str, base_date: date) -> tuple[str | None, str | None, str]:
    """Return (due, due_text, cleaned_text)."""
    match = BRACKET_DATE_RE.search(text)
    if not match:
        return None, None, text
    month, day = int(match.group(1)), int(match.group(2))
    time_part = match.group(3)
    try:
        candidate = date(base_date.year, month, day)
    except ValueError:
        return None, None, text
    # If the month is more than six months ahead of the contact month, use next year.
    if candidate.month - base_date.month > 6:
        try:
            candidate = date(base_date.year + 1, month, day)
        except ValueError:
            return None, None, text
    due_text = match.group(0).strip("()")
    if time_part:
        due_text = f"{month}/{day}까지 {time_part}"
    due = candidate.isoformat() + (f" {time_part}" if time_part else "")
    cleaned = (text[: match.start()] + text[match.end() :]).strip()
    return due, due_text, cleaned


def _parse_existing_cards(existing_text: str, new_date: date) -> list[dict]:
    existing_text = existing_text.strip()
    if not existing_text:
        return []
    # Split into blocks at each "상대:" line.
    parts = re.split(r"(?m)^상대:\s*", existing_text)
    cards: list[dict] = []
    for part in parts:
        if not part.strip():
            continue
        lines = part.splitlines()
        if not lines:
            continue
        header = lines[0].strip()
        name, company = _parse_name_company(header)
        card: dict = {
            "name": name,
            "company": company,
            "status": "기존",
            "guidance": "",
            "last_contact": {"at": "", "method": ""},
            "purpose": None,
            "items": [],
            "done": [],
            "facts": [],
        }
        section: str | None = None
        prev_id = 0
        for raw in lines[1:]:
            line = raw.strip()
            if not line:
                continue
            if line.startswith("마지막 연락:"):
                value = line.split(":", 1)[1].strip()
                parsed, _ = _parse_datetime(value)
                card["last_contact"] = {
                    "at": parsed.date().isoformat() if parsed else "",
                    "method": value,
                }
                continue
            if line.startswith("내가 한 약속:"):
                section = "내 약속"
                continue
            if line.startswith("답하지 않은 요청:"):
                section = "상대 요청"
                continue
            if line.startswith("- 없음"):
                section = None
                continue
            if line.startswith("- "):
                if section is None:
                    continue
                raw_item = line[2:].strip()
                due, due_text, cleaned = _due_from_text(raw_item, new_date)
                prev_id += 1
                card["items"].append(
                    {
                        "prev_id": prev_id,
                        "from_id": None,
                        "due": due,
                        "due_text": due_text,
                        "quote": None,
                        "check": None,
                        "change": "유지",
                        "kind": section,
                        "text": cleaned,
                        "reason": "기존 카드",
                        "work": [],
                        "history": [],
                    }
                )
                continue
            if line.startswith("상대:") or line.startswith("[새 연락]"):
                break
        cards.append(card)
    return cards


def parse_case(text: str) -> ParsedCase:
    """Split a case into existing cards and the new-contact text."""
    existing, new = _split_case(text)
    new_at = None
    for line in new.splitlines():
        if line.strip().startswith("일시:"):
            value = line.split(":", 1)[1]
            parsed, _ = _parse_datetime(value)
            if parsed:
                new_at = parsed.date()
                break
    if new_at is None:
        # Fall back to the latest date in the existing cards or the new text.
        for candidate in (existing, new):
            for match in DATE_RE.finditer(candidate):
                try:
                    new_at = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
                    break
                except ValueError:
                    continue
            if new_at:
                break
    if new_at is None:
        new_at = date.today()
    return ParsedCase(_parse_existing_cards(existing, new_at), new.strip())


def _normalize_phone(value: str) -> str:
    return re.sub(r"\D", "", str(value or ""))


def _load_contacts(contacts: Any) -> list[dict]:
    if isinstance(contacts, (str, Path)):
        with open(contacts, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
    elif isinstance(contacts, Mapping):
        rows = [dict(contacts)]
    else:
        rows = [dict(row) for row in contacts]
    result = []
    for row in rows:
        result.append(
            {
                "name": (row.get("이름") or "").strip(),
                "title": (row.get("직함") or "").strip(),
                "company": (row.get("회사") or "").strip(),
                "personal": _normalize_phone(row.get("개인 번호") or ""),
                "office": _normalize_phone(row.get("사무실 번호") or ""),
                "email": (row.get("메일") or "").strip(),
            }
        )
    return result


def _new_contact_parts(new_contact_text: str) -> dict:
    text = new_contact_text
    if "[새 연락]" in text:
        text = text.split("[새 연락]", 1)[1]
    method = ""
    at = None
    phone = ""
    email = ""
    body_lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("수단:"):
            method = stripped.split(":", 1)[1].strip()
        elif stripped.startswith("일시:"):
            value = stripped.split(":", 1)[1].strip()
            match = DATE_RE.search(value)
            if match:
                try:
                    at = datetime(int(match.group(1)), int(match.group(2)), int(match.group(3)))
                except ValueError:
                    at = None
        elif stripped.startswith("상대 연락처:"):
            value = stripped.split(":", 1)[1].strip()
            if "@" in value:
                email = value.lower()
            else:
                phone = _normalize_phone(value)
        else:
            body_lines.append(line)
    if at is None:
        raise CardEngineError("일시에 YYYY-MM-DD가 없어요.")
    return {"text": text.strip(), "body": "\n".join(body_lines).strip(), "method": method, "at": at, "phone": phone, "email": email}


def _calendar(start: date, days: int = 21) -> str:
    lines = []
    for offset in range(days):
        current = start + timedelta(days=offset)
        lines.append(f"{current.isoformat()} ({WEEKDAYS[current.weekday()]}요일)")
    return "\n".join(lines)


def _schema() -> dict:
    item_props = {
        "prev_id": {"type": ["integer", "null"]},
        "from_id": {"type": ["integer", "null"]},
        "due": {"type": ["string", "null"]},
        "due_text": {"type": ["string", "null"]},
        "quote": {"type": ["string", "null"]},
        "check": {"type": ["string", "null"]},
        "change": {"type": "string", "enum": ["추가", "변경", "완료", "유지"]},
        "kind": {"type": "string", "enum": ["내 약속", "상대 요청"]},
        "text": {"type": "string"},
        "reason": {"type": "string"},
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["speaker_name", "speaker_company", "purpose", "items", "facts"],
        "properties": {
            "speaker_name": {"type": ["string", "null"]},
            "speaker_company": {"type": ["string", "null"]},
            "purpose": {"type": ["string", "null"]},
            "items": {"type": "array", "items": {"$ref": "#/$defs/item"}},
            "facts": {"type": "array", "items": {"$ref": "#/$defs/fact"}},
        },
        "$defs": {
            "item": {
                "type": "object",
                "additionalProperties": False,
                "required": list(item_props),
                "properties": item_props,
            },
            "fact": {
                "type": "object",
                "additionalProperties": False,
                "required": ["text", "quote"],
                "properties": {"text": {"type": "string"}, "quote": {"type": "string"}},
            },
        },
    }


def _normalize_answer(answer: Any) -> dict:
    if isinstance(answer, str):
        answer = json.loads(answer)
    if not isinstance(answer, dict):
        raise ValueError("Solar 답이 JSON 객체가 아니에요.")
    result = {
        "speaker_name": answer.get("speaker_name"),
        "speaker_company": answer.get("speaker_company"),
        "purpose": answer.get("purpose"),
        "items": answer.get("items") or [],
        "facts": answer.get("facts") or [],
    }
    return result


def _weekday_kr(value: date) -> str:
    return WEEKDAYS[value.weekday()] + "요일"


def _relative_due(due_text: str, contact_date: date) -> date | None:
    text = due_text.strip()
    if text in ("오늘", "오늘 날"):
        return contact_date
    if text == "내일":
        return contact_date + timedelta(days=1)
    if text == "모레":
        return contact_date + timedelta(days=2)
    match = re.search(r"이번\s*주\s*([월화수목금토일])요일", text)
    if match:
        target = WEEKDAYS.index(match.group(1))
        # Monday-based week containing the contact date.
        monday = contact_date - timedelta(days=contact_date.weekday())
        return monday + timedelta(days=target)
    match = re.search(r"다음\s*주\s*([월화수목금토일])요일", text)
    if match:
        target = WEEKDAYS.index(match.group(1))
        monday = contact_date - timedelta(days=contact_date.weekday()) + timedelta(days=7)
        return monday + timedelta(days=target)
    match = re.search(r"(\d+)\s*일\s*(?:뒤|후)", text)
    if match:
        return contact_date + timedelta(days=int(match.group(1)))
    # '28일', '1월 5일'은 날짜다. 연락한 날 이후 가장 가까운 날로 본다.
    match = re.search(r"(?:(\d{1,2})\s*월\s*)?(\d{1,2})\s*일", text)
    if match:
        month = int(match.group(1)) if match.group(1) else None
        day = int(match.group(2))
        for offset in range(366):
            current = contact_date + timedelta(days=offset)
            if current.day == day and (month is None or current.month == month):
                return current
    return None


GENERIC_WORDS = (
    "보내", "전달", "제공", "알려", "안내", "회신", "답변", "연락", "확인", "정리", "작성", "준비", "검토",
    "주기", "하기", "관련", "시점", "일정", "자료", "지난", "부탁", "요청", "내용",
)


def _key_words(text: Any) -> list[str]:
    """할 일의 이름에서 '보내기', '자료'처럼 어디에나 나오는 말을 뺀 낱말."""
    words = re.findall(r"[0-9A-Za-z가-힣]+", str(text or ""))
    return [word for word in words if len(word) >= 2 and not word.startswith(GENERIC_WORDS)]


def _fill_time(due: Any, due_text: Any) -> Any:
    """기한 표현에 시각이 있는데 due에 날짜만 있으면 시각을 붙인다."""
    if not isinstance(due, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", due.strip()):
        return due
    match = re.search(r"(오전|오후)?\s*(\d{1,2})시(?:\s*(\d{1,2})분|\s*(반))?", str(due_text or ""))
    if not match:
        return due
    hour = int(match.group(2))
    minute = 30 if match.group(4) else int(match.group(3) or 0)
    if match.group(1) is None and hour < 13:
        return due  # 오전인지 오후인지 알 수 없다.
    if match.group(1) == "오후" and hour < 12:
        hour += 12
    if match.group(1) == "오전" and hour == 12:
        hour = 0
    if hour > 23 or minute > 59:
        return due
    return f"{due.strip()} {hour:02d}:{minute:02d}"


def _object_words(text: Any) -> list[str]:
    """무엇을 보내는 일인지 나타내는 낱말. 보내는 방법과 때, 조사는 뺀다."""
    skip = ("메일", "이메일", "우편", "문자", "메시지", "통화", "전화", "발송", "올해", "내년", "이번", "다음")
    words = []
    for word in _key_words(text):
        if word.startswith(skip):
            continue
        words.append(re.sub(r"(을|를|은|는|도)$", "", word) if len(word) > 2 else word)
    return words


def _receipt_sentence(item: dict, contact_text: str) -> str | None:
    """상대가 이 약속의 결과물을 받았다고 말한 문장을 찾는다."""
    words = _object_words(item.get("text"))
    if not words or item.get("kind") != "내 약속":
        return None
    for line in contact_text.splitlines():
        if not line.strip().startswith("상대:"):
            continue
        for sentence in re.findall(r"[^.?!]+[.?!]?", line.split(":", 1)[1]):
            if "받았" not in sentence or sentence.endswith("?") or re.search(r"(못|안)\s*받았", sentence):
                continue
            if all(word in sentence for word in words):
                return sentence.strip()
    return None


DEFERRED_RE = re.compile(r"확인해보겠|확인하고|확인한뒤|확인후|알아보겠|알아보고|검토해보겠")


def _speaker_text(contact_text: str, speaker: str) -> str:
    """연락에서 한 사람이 한 말만 공백 없이 모은다."""
    lines = []
    current = None
    for line in contact_text.splitlines():
        match = re.match(r"\s*(상대|나):", line)
        if match:
            current = match.group(1)
            line = line[match.end():]
        if current == speaker:
            lines.append(line)
    return _normalize_ws(" ".join(lines))


# '보내겠습니다', '그렇게 할게요'처럼 하겠다고 한 말
PROMISE_END_RE = re.compile(r"(겠습니다|겠어요|게요)$")
NOT_PROMISE_RE = re.compile(r"알겠|모르겠|어렵|힘들|못|좋겠|괜찮겠")


def _sentences(text: str) -> list[str]:
    """말을 문장으로 나눈다. 받아쓴 통화에는 마침표가 없을 수 있어 말끝도 함께 본다."""
    return [part.strip() for part in re.split(r"(?<=[.?!])\s+|\n+|(?<=니다)\s+|(?<=[^필]요)\s+", text.strip()) if part.strip()]


def _accepted(item: dict, contact_text: str, others: Sequence[dict]) -> bool:
    """상대가 부탁한 말 바로 뒤에 내가 그 일을 하겠다고 답했는지 본다. 미룬 답은 받아들인 것이 아니다."""
    quote = _normalize_ws(item.get("quote"))
    if THEIR_PROMISE_RE.search(quote.rstrip(".!~")) and not ASKING_RE.search(quote):
        return False  # 상대가 스스로 하겠다고 한 일이다. '기다리겠습니다'는 내 약속이 아니다.
    turns: list[list[str]] = []
    for line in contact_text.splitlines():
        match = re.match(r"\s*(상대|나):", line)
        if match and not (turns and turns[-1][0] == match.group(1)):
            turns.append([match.group(1), line[match.end():]])
        elif turns:
            turns[-1][1] += "\n" + (line[match.end():] if match else line)
    reply = next((after[1] for turn, after in zip(turns, turns[1:]) if turn[0] == "상대" and quote and quote in _normalize_ws(turn[1])), "")
    named = _object_words(item.get("text"))
    other_names = [word for other in others if other is not item for word in _object_words(other.get("text")) if word not in named]
    sentences = _sentences(reply)
    about = [part for part in sentences if any(word in part for word in named)]
    # 이 일의 이름을 말하지 않았으면, 다른 일의 이름이 들어 있지 않은 대답만 본다.
    about = about or [part for part in sentences if not any(word in part for word in other_names)]
    return any(PROMISE_END_RE.search(_normalize_ws(part).rstrip(".!~")) and not DEFERRED_RE.search(_normalize_ws(part)) and not NOT_PROMISE_RE.search(_normalize_ws(part)) for part in about)


def _apply_speaker_rules(answer: dict, contact_text: str, previous_items: Sequence[dict]) -> None:
    """누가 한 말인지로 '내 약속'과 '상대 요청'을 바로잡고, 근거 없는 완료를 막는다."""
    mine = _speaker_text(contact_text, "나")
    theirs = _speaker_text(contact_text, "상대")
    whole = _normalize_ws(contact_text)
    previous = {item.get("prev_id"): item for item in previous_items if isinstance(item, dict)}
    rows = [item for item in answer.get("items") or [] if isinstance(item, dict)]
    # 완료된 요청이 새 약속으로 이어지면 할 일이 사라지지 않으므로 막지 않는다.
    continued = {item.get("from_id") for item in rows if item.get("change") == "추가" and item.get("from_id") is not None}
    for item in rows:
        # 내가 기한을 말했으면 받아들인 일이다. 근거로 상대의 말을 옮겼어도 내 약속으로 둔다.
        due_text = _normalize_ws(item.get("due_text"))
        promised = bool(due_text) and due_text in mine and due_text not in theirs
        if promised and item.get("change") == "추가" and item.get("kind") == "상대 요청":
            item["kind"] = "내 약속"
        if item.get("change") == "변경" and item.get("prev_id") in previous:
            old = previous[item["prev_id"]]
            # 답을 미뤘던 요청에 내가 기한을 말하면 그때부터 내 약속이다.
            if old.get("kind") == "상대 요청":
                item["kind"] = "내 약속" if promised else "상대 요청"
            receipt = _receipt_sentence(old, contact_text)
            quote = _normalize_ws(item.get("quote"))
            if receipt and not any(word in quote for word in _object_words(old.get("text"))):
                item.update({"change": "완료", "quote": receipt, "reason": "상대가 받았다고 말함"})
        if item.get("change") == "추가" and item.get("kind") == "내 약속" and not promised:
            quote = _normalize_ws(item.get("quote"))
            only_theirs = bool(quote) and quote in theirs and quote not in mine
            deferred = bool(quote) and not item.get("due") and bool(DEFERRED_RE.search(quote))
            if (only_theirs and not _accepted(item, contact_text, rows)) or deferred:
                item["kind"] = "상대 요청"
        if item.get("change") == "완료" and item.get("prev_id") in previous and item["prev_id"] not in continued:
            words = _key_words(previous[item["prev_id"]].get("text"))
            if words and not any(word[:2] in whole for word in words):
                item["change"] = "유지"
                item["check"] = _append_check(item.get("check"), "AI가 완료로 판단했지만 이번 연락에 이 일이 나오지 않아 남겨 두었어요.")
    # 같은 문장에서 나온 새 상대 요청은 한 건만 남긴다.
    kept: list[dict] = []
    by_quote: dict[str, dict] = {}
    for item in rows:
        quote = _normalize_ws(item.get("quote"))
        if item.get("change") == "추가" and item.get("kind") == "상대 요청" and quote:
            first = by_quote.get(quote)
            if first is not None and _same_request(first, item):
                if item.get("check"):
                    first["check"] = _append_check(first.get("check"), item["check"])
                continue
            by_quote.setdefault(quote, item)
        kept.append(item)
    answer["items"] = kept


# 상대가 스스로 하겠다고 한 말. '받을게요', '기다리겠습니다', '부탁드리겠습니다'는 나에게 바라는 말이라 뺀다.
THEIR_PROMISE_RE = re.compile(r"(겠습니다|겠어요|게요|게)$")
ASKING_RE = re.compile(r"주세요|주실|주시|주십시오|부탁|까요|나요|바랍니다|받을|받겠|기다리|[?？]")


# 묻거나 바라는 뜻이 남아 있는 말. 이런 말이 있으면 알려 준 사실로만 보지 않는다.
WISH_RE = re.compile(r"궁금|는지|필요|아직|못|안왔|싶|원합|급합|달라|말씀해|알려줘|보내줘")


def _drop_told_facts(answer: dict, contact_text: str) -> None:
    """AI가 '알아둘 것'에 적은 문장을 요청으로도 적었으면, 묻거나 부탁하는 말이 아닐 때만 요청에서 뺀다."""
    theirs = _speaker_text(contact_text, "상대")
    told = {_normalize_ws(fact.get("quote")) for fact in answer.get("facts") or [] if isinstance(fact, dict)}
    kept = []
    for item in answer.get("items") or []:
        quote = _normalize_ws(item.get("quote")) if isinstance(item, dict) else ""
        repeated = bool(quote) and quote in told and quote in theirs and item.get("change") == "추가" and item.get("kind") == "상대 요청"
        if repeated and re.search(r"다[.!~]*$", quote) and not ASKING_RE.search(quote) and not WISH_RE.search(quote):
            continue
        kept.append(item)
    answer["items"] = kept


def _move_their_promises(answer: dict, contact_text: str) -> None:
    """상대가 하기로 한 일을 나에게 온 요청으로 적었으면 할 일에서 빼고, 알아둘 것에 남긴다."""
    theirs = _speaker_text(contact_text, "상대")
    kept = []
    for item in answer.get("items") or []:
        quote = _normalize_ws(item.get("quote")) if isinstance(item, dict) else ""
        their_promise = (
            bool(quote)
            and item.get("change") == "추가"
            and item.get("kind") == "상대 요청"
            and quote in theirs
            and THEIR_PROMISE_RE.search(quote.rstrip(".!~"))
            and not ASKING_RE.search(quote)
        )
        if not their_promise:
            kept.append(item)
            continue
        facts = answer.setdefault("facts", [])
        if not any(isinstance(fact, dict) and _normalize_ws(fact.get("quote")) == quote for fact in facts):
            facts.append({"text": f"상대가 하기로 한 일: {item['quote'].strip()}", "quote": item["quote"]})
    answer["items"] = kept


# '안 보내 주셔도 돼요', '필요 없습니다', '취소됐어요'처럼 더 하지 않아도 된다는 말
CANCEL_RE = re.compile(r"(?:안|않).{0,8}도(?:돼|되|됩|괜찮)|필요없|필요가없|취소")


def _cancel_sentence(item: dict, contact_text: str, previous_items: Sequence[dict] = ()) -> str | None:
    """상대가 이 일을 하지 않아도 된다고 말한 문장을 찾는다. '수정한 공정표'는 '공정표'라고만 말해도 같은 일로 본다. '24일까지 안 주셔도 됩니다'는 기한을 미룬 말이라 뺀다."""
    words = _object_words(item.get("text"))
    if not words:
        return None
    # 꾸미는 말은 빼고 말할 때가 많다. 같은 이름의 일이 또 있으면 헷갈리므로 낱말이 모두 있어야 한다.
    alike = [other for other in previous_items if isinstance(other, dict) and words[-1] in _object_words(other.get("text"))]
    if len(alike) == 1:
        words = words[-1:]
    elif sum(set(words) <= set(_object_words(other.get("text"))) for other in alike) > 1:
        return None
    for line in contact_text.splitlines():
        if not line.strip().startswith("상대:"):
            continue
        for sentence in re.split(r"(?<=[.?!])\s+|(?<=니다)\s+|(?<=[^필]요)\s+", line.split(":", 1)[1].strip()):
            spoken = _normalize_ws(sentence)
            if "까지" in spoken or spoken.endswith("?") or not CANCEL_RE.search(spoken):
                continue
            if all(word in sentence for word in words):
                return sentence.strip()
    return None


def _correct_unchanged(answer: dict, contact_text: str, previous_items: Sequence[dict]) -> None:
    """AI가 '유지'라고 적었지만 이번 연락에서 취소되었거나 기한이 바뀐 일을 바로잡는다."""
    whole = _normalize_ws(contact_text)
    previous = {item.get("prev_id"): item for item in previous_items if isinstance(item, dict)}
    for item in answer.get("items") or []:
        if not isinstance(item, dict) or item.get("prev_id") not in previous:
            continue
        unexplained = item.get("change") == "완료" and not item.get("quote")
        if item.get("change") != "유지" and not unexplained:
            continue
        old = previous[item["prev_id"]]
        cancelled = _cancel_sentence(old, contact_text, previous_items)
        if cancelled:
            item.update({"change": "완료", "quote": cancelled, "reason": "상대가 하지 않아도 된다고 말함"})
        if item["change"] == "완료":
            continue
        # 새 기한과 근거가 모두 이번 연락에 있을 때만 바뀐 것으로 본다.
        due_text, quote = _normalize_ws(item.get("due_text")), _normalize_ws(item.get("quote"))
        if item.get("due") and item["due"] != old.get("due") and due_text and due_text in whole and quote and quote in whole:
            item["change"] = "변경"


def _same_object(first: Any, second: Any) -> bool:
    """두 할 일이 같은 것을 다루는지 본다. 이름을 알 수 없으면 같다고 본다."""
    one, two = _object_words(first), _object_words(second)
    if not one or not two:
        return True
    return any(word[:2] in _normalize_ws(second) for word in one) or any(word[:2] in _normalize_ws(first) for word in two)


def _split_other_tasks(answer: dict, contact_text: str, previous_items: Sequence[dict]) -> None:
    """이전 할 일의 번호를 잘못 붙인 새 일을 떼어 낸다. 그대로 두면 이전 일이 끝날 때 새 약속도 함께 사라진다."""
    whole = _normalize_ws(contact_text)
    previous = {item.get("prev_id"): item for item in previous_items if isinstance(item, dict)}
    rows = []
    for item in answer.get("items") or []:
        rows.append(item)
        if not isinstance(item, dict) or item.get("prev_id") not in previous or item.get("change") not in {"변경", "추가"}:
            continue
        old = previous[item["prev_id"]]
        others = [row for row in answer["items"] if isinstance(row, dict) and row is not item and row.get("prev_id") == old["prev_id"]]
        if _same_object(old.get("text"), item.get("text")):
            if item["change"] == "추가" and others:
                item["prev_id"], item["from_id"] = None, old["prev_id"]
            else:
                item["change"] = "변경"
            continue
        quote = _normalize_ws(item.get("quote"))
        if item["change"] == "변경" and not (quote and quote in whole):
            continue
        receipt = _receipt_sentence(old, contact_text)
        if not others:
            rows.append({**old, "change": "완료" if receipt else "유지", "quote": receipt, "check": None, "reason": "상대가 받았다고 말함" if receipt else ""})
        item.update({"change": "추가", "prev_id": None})
    answer["items"] = rows


def _drop_unspoken_promises(answer: dict, contact_text: str) -> None:
    """근거 문장이 없는 새 약속은 믿지 않는다. 같은 일을 다룬 항목이 있으면 빼고, 내가 한 말이 없으면 상대 요청으로 둔다."""
    rows = [item for item in answer.get("items") or [] if isinstance(item, dict)]
    mine = _speaker_text(contact_text, "나")
    kept = []
    for item in rows:
        if item.get("change") == "추가" and item.get("kind") == "내 약속" and not _normalize_ws(item.get("quote")):
            if any(other is not item and other.get("change") == "추가" and other.get("quote") and set(_key_words(other.get("text"))) & set(_key_words(item.get("text"))) for other in rows):
                continue
            if not mine:
                item["kind"] = "상대 요청"
            item["check"] = _append_check(item.get("check"), "근거가 된 말을 찾지 못했어요.")
        kept.append(item)
    answer["items"] = kept


def _same_request(first: dict, second: dict) -> bool:
    one, two = set(_key_words(first.get("text"))), set(_key_words(second.get("text")))
    return bool(one & two) or not (one and two)


def _valid_due(value: Any) -> bool:
    if value is None:
        return True
    if not isinstance(value, str):
        return False
    match = DATE_RE.fullmatch(value.strip())
    if not match:
        return False
    try:
        year, month, day = map(int, match.groups()[:3])
        hour = int(match.group(4) or 0)
        minute = int(match.group(5) or 0)
        datetime(year, month, day, hour, minute)
        return True
    except ValueError:
        return False


def _validate_answer(answer: dict, new_text: str, previous_items: Sequence[dict], contact_name: str | None) -> tuple[list[str], list[str]]:
    checks: list[str] = []
    dropped_facts: list[str] = []
    items = answer.get("items") or []
    if not isinstance(items, list):
        items = []
        checks.append("items가 배열이 아니에요.")
    normalized_new = "".join(str(new_text).split())
    previous_ids = {item.get("prev_id") for item in previous_items if isinstance(item, dict)}
    previous_due = {item.get("prev_id"): item.get("due") for item in previous_items if isinstance(item, dict)}
    seen_prev: set[int] = set()
    # 답의 순서와 상관없이 완료된 이전 요청을 먼저 모은다.
    completed_previous_requests: set[int] = {
        item["prev_id"]
        for item in items
        if isinstance(item, dict)
        and item.get("change") == "완료"
        and item.get("kind") == "상대 요청"
        and isinstance(item.get("prev_id"), int)
    }
    for item in items:
        if not isinstance(item, dict):
            checks.append("항목 객체가 아니에요.")
            continue
        prev_id = item.get("prev_id")
        change = item.get("change")
        if isinstance(prev_id, int):
            if prev_id in seen_prev:
                item["check"] = _append_check(item.get("check"), "prev_id가 중복돼요.")
            seen_prev.add(prev_id)
        if change == "추가" and prev_id is not None:
            item["check"] = _append_check(item.get("check"), "추가 항목에 prev_id가 있어요.")
        if change in {"유지", "변경", "완료"} and prev_id is None:
            item["check"] = _append_check(item.get("check"), "유지/변경/완료 항목에 prev_id가 없어요.")
        if isinstance(prev_id, int) and prev_id not in previous_ids:
            item["check"] = _append_check(item.get("check"), "이전 항목에 없는 prev_id예요.")
        if change not in {"추가", "변경", "완료", "유지"}:
            item["check"] = _append_check(item.get("check"), "change 값이 맞지 않아요.")
        if item.get("kind") not in {"내 약속", "상대 요청"}:
            item["check"] = _append_check(item.get("check"), "kind 값이 맞지 않아요.")
        quote = item.get("quote")
        if change != "유지" and quote is not None and _normalize_ws(quote) not in normalized_new:
            item["check"] = _append_check(item.get("check"), "근거 원문에 없어요.")
        due = item.get("due")
        due_text = item.get("due_text")
        if not _valid_due(due):
            item["check"] = _append_check(item.get("check"), "due 형식이 맞지 않아요.")
        if due_text is not None and due is None:
            item["check"] = _append_check(item.get("check"), "기한 표현이 있는데 due가 없어요.")
        if isinstance(due, str) and _valid_due(due):
            match = DATE_RE.fullmatch(due.strip())
            if match:
                try:
                    due_date = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
                    if due_date < _new_contact_date(new_text):
                        item["check"] = _append_check(item.get("check"), "기한이 연락한 날보다 앞서요.")
                    if due_text:
                        weekday_match = WEEKDAY_RE.search(due_text)
                        if weekday_match:
                            expected_weekday = WEEKDAYS.index(weekday_match.group(1))
                            if due_date.weekday() != expected_weekday:
                                item["check"] = _append_check(item.get("check"), "요일 표현이 due와 맞지 않아요.")
                        relative = _relative_due(due_text, _new_contact_date(new_text))
                        # 내용만 바뀌고 기한은 그대로면 다시 계산할 것이 없다.
                        same_due = change == "변경" and due == previous_due.get(prev_id)
                        if not same_due and relative is not None and relative != due_date:
                            item["check"] = _append_check(item.get("check"), "기한 계산이 due와 맞지 않아요.")
                except ValueError:
                    pass
        from_id = item.get("from_id")
        if from_id is not None:
            if not isinstance(from_id, int):
                item["check"] = _append_check(item.get("check"), "from_id 형식이 맞지 않아요.")
            elif from_id not in completed_previous_requests:
                # 잘못 이어진 번호만 버린다. 할 일 자체는 맞으므로 '확인 필요'로 띄우지 않는다.
                item["from_id"] = None
    for fact in answer.get("facts") or []:
        if not isinstance(fact, dict):
            dropped_facts.append("사실 항목이 객체가 아니에요.")
            continue
        quote = fact.get("quote")
        if quote is not None and _normalize_ws(quote) not in normalized_new:
            dropped_facts.append("근거 원문에 없는 사실: " + str(fact.get("text", "")))
    speaker_name = answer.get("speaker_name")
    if contact_name and speaker_name and _normalize_ws(contact_name) != _normalize_ws(speaker_name):
        checks.append("본문의 이름과 연락처의 이름이 달라요.")
    return checks, dropped_facts


def _append_check(existing: Any, addition: str) -> str:
    parts = [str(existing)] if existing else []
    if addition and addition not in parts:
        parts.append(str(addition))
    return " ".join(parts) if parts else None


def _new_contact_date(new_text: str) -> date:
    match = DATE_RE.search(new_text)
    if not match:
        raise CardEngineError("일시에 YYYY-MM-DD가 없어요.")
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError as exc:
        raise CardEngineError("일시의 날짜가 올바르지 않아요.") from exc


def _select_card(card_list: Any, contact: dict | None) -> dict | None:
    if contact is None or not contact.get("name"):
        return None
    if isinstance(card_list, (str, Path)):
        with open(card_list, encoding="utf-8-sig") as f:
            cards = json.load(f)
    else:
        cards = list(card_list)
    matches = [card for card in cards if card.get("name") == contact["name"] and card.get("company") == contact["company"]]
    if not matches:
        return None
    matches.sort(key=lambda card: str(card.get("last_contact", {}).get("at", "")), reverse=True)
    return matches[0]


def _normalize_item(item: dict) -> dict:
    result = {
        "prev_id": item.get("prev_id"),
        "from_id": item.get("from_id"),
        "due": item.get("due"),
        "due_text": item.get("due_text"),
        "quote": item.get("quote"),
        "check": item.get("check"),
        "change": item.get("change") or "유지",
        "kind": item.get("kind") or "내 약속",
        "text": item.get("text") or "",
        "reason": item.get("reason") or "",
        "work": list(item.get("work") or []),
        "history": list(item.get("history") or []),
    }
    for field in ("source_at", "source_method", "done_quote", "done_reason", "done_at", "done_method"):
        if item.get(field) is not None:
            result[field] = item[field]
    return result


OMITTED_CHECK = "AI가 빠뜨린 항목"


def _carried_check(check: Any) -> str | None:
    """이번 답에 다시 나온 항목이면 지난번에 붙인 '빠뜨린 항목' 표시는 뗀다."""
    text = str(check or "").replace(OMITTED_CHECK, "")
    return " ".join(text.split()).strip(" ;,/·") or None


def _merge_items(
    previous_items: Sequence[dict],
    answer_items: Sequence[dict],
    reserved_ids: set[int] | None = None,
    source_at: str | None = None,
    source_method: str | None = None,
) -> tuple[list[dict], list[dict]]:
    previous_by_id = {item.get("prev_id"): _normalize_item(item) for item in previous_items if isinstance(item, dict) and isinstance(item.get("prev_id"), int)}
    done_by_id = {item.get("prev_id"): _normalize_item(item) for item in previous_items if isinstance(item, dict) and isinstance(item.get("prev_id"), int) and item.get("_done")}
    used_ids = set(previous_by_id) | set(done_by_id) | set(reserved_ids or set())
    answer_by_id = {item.get("prev_id"): item for item in answer_items if isinstance(item, dict) and isinstance(item.get("prev_id"), int)}
    merged_items: list[dict] = []
    merged_done: list[dict] = []
    # Previous items missing from the answer are restored.
    for prev_id, prev in previous_by_id.items():
        if prev_id not in answer_by_id:
            restored = dict(prev)
            restored["check"] = _append_check(restored.get("check"), OMITTED_CHECK)
            restored["change"] = "유지"
            merged_items.append(restored)
    # Answer items.
    for answer in answer_items:
        if not isinstance(answer, dict):
            continue
        prev_id = answer.get("prev_id")
        change = answer.get("change") or "추가"
        if isinstance(prev_id, int) and prev_id in previous_by_id:
            previous = previous_by_id[prev_id]
            if change == "완료":
                item = dict(previous)
                item["check"] = answer.get("check")
                item["change"] = "완료"
                item["done_quote"] = answer.get("quote")
                item["done_reason"] = answer.get("reason")
                item["done_at"] = source_at
                item["done_method"] = source_method
                merged_done.append(item)
                used_ids.add(prev_id)
                continue
            if change == "유지":
                item = dict(previous)
                carried = _carried_check(previous.get("check"))
                item["check"] = _append_check(answer.get("check"), carried) if carried else answer.get("check")
                item["change"] = "유지"
                merged_items.append(item)
                continue
            if change == "변경":
                history = list(previous.get("history") or [])
                history.append(
                    {
                        "text": previous.get("text"),
                        "due": previous.get("due"),
                        "quote": previous.get("quote"),
                        "source_at": previous.get("source_at"),
                        "source_method": previous.get("source_method"),
                    }
                )
                item = dict(previous)
                item.update(
                    {
                        "due": answer.get("due", previous.get("due")),
                        "due_text": answer.get("due_text", previous.get("due_text")),
                        "quote": answer.get("quote", previous.get("quote")),
                        "check": answer.get("check"),
                        "change": "변경",
                        "kind": answer.get("kind") if previous.get("kind") == "상대 요청" else previous.get("kind"),
                        "text": answer.get("text", previous.get("text")),
                        "reason": answer.get("reason", previous.get("reason")),
                        "source_at": source_at,
                        "source_method": source_method,
                    }
                )
                item["history"] = history
                item["work"] = list(previous.get("work") or [])
                merged_items.append(item)
                continue
        # New item.
        new_id = max(used_ids, default=0) + 1
        while new_id in used_ids:
            new_id += 1
        used_ids.add(new_id)
        item = {
            "prev_id": new_id,
            "from_id": answer.get("from_id"),
            "due": answer.get("due"),
            "due_text": answer.get("due_text"),
            "quote": answer.get("quote"),
            "check": answer.get("check"),
            "change": "추가",
            "kind": answer.get("kind") or "내 약속",
            "text": answer.get("text") or "",
            "reason": answer.get("reason") or "",
            "work": [],
            "history": [],
            "source_at": source_at,
            "source_method": source_method,
        }
        merged_items.append(item)
    return merged_items, merged_done


def make_card(new_contact_text: str, card_list: Any, contacts: Any, ask: Callable[..., tuple]) -> dict:
    """Build one merged context card for a new contact.

    ``ask`` is called as ``ask(system, user, schema, name)`` and must return
    ``(answer, model, tokens)`` where ``answer`` is the parsed Solar JSON.
    """
    parts = _new_contact_parts(new_contact_text)
    if parts["at"] is None:
        raise CardEngineError("일시에 YYYY-MM-DD가 없어요.")
    calendar = _calendar(parts["at"].date())
    contacts_rows = _load_contacts(contacts)
    phone = parts["phone"]
    email = parts["email"]
    matches = [
        c for c in contacts_rows
        if (phone and phone in (c["personal"], c["office"])) or (email and c["email"].lower() == email)
    ]
    contact = None
    no_name = False
    company_only = ""
    if len(matches) == 1:
        contact = matches[0]
    elif len(matches) > 1:
        named = [c for c in matches if c["name"] and c["name"] in parts["body"]]
        if len(named) == 1:
            contact = named[0]
        else:
            company_only = matches[0]["company"]
            # 연락처에는 없지만 전에 이름을 밝혀 카드가 있는 사람이면 그 카드를 잇는다.
            known = [] if isinstance(card_list, (str, Path)) else [
                c for c in card_list if c.get("company") == company_only and c.get("name") and c["name"] in _speaker_text(parts["text"], "상대")
            ]
            if not named and len(known) == 1:
                contact = {"name": known[0]["name"], "company": company_only}
            else:
                no_name = True
    # If the contact is not found, Solar supplies the speaker name.
    previous_cards: list[dict] = []
    previous_items: list[dict] = []
    existing_done: list[dict] = []
    existing_facts: list[dict] = []
    if contact is not None:
        card = _select_card(card_list, contact)
        if card is not None:
            previous_cards = [card]
            previous_items = list(card.get("items") or [])
            existing_done = list(card.get("done") or [])
            existing_facts = list(card.get("facts") or [])
    previous_lines = "없음"
    if previous_items:
        previous_lines = "\n".join(
            f"{item.get('prev_id')} | {item.get('kind')} | {item.get('text')} | {item.get('due') or '없음'}"
            for item in previous_items
        )
    prompt = PROMPT_PATH.read_text(encoding="utf-8-sig")
    user = f"[새 연락]\n{parts['text']}\n\n[이전 항목]\n{previous_lines}\n\n[달력]\n{calendar}"
    schema = _schema()
    raw = ask(prompt, user, schema, "contact_extraction")
    if isinstance(raw, tuple):
        answer = raw[0]
    elif isinstance(raw, str):
        answer = json.loads(raw)
    else:
        answer = raw
    answer = _normalize_answer(answer)
    for item in answer.get("items") or []:
        if isinstance(item, dict):
            item["due"] = _fill_time(item.get("due"), item.get("due_text"))
    _split_other_tasks(answer, parts["text"], previous_items)
    _correct_unchanged(answer, parts["text"], previous_items)
    _drop_unspoken_promises(answer, parts["text"])
    _apply_speaker_rules(answer, parts["text"], previous_items)
    _move_their_promises(answer, parts["text"])
    _drop_told_facts(answer, parts["text"])
    checks, dropped_facts = _validate_answer(answer, parts["text"], previous_items, contact["name"] if contact else None)
    spoken_name = str(answer.get("speaker_name") or "").strip()
    if no_name and spoken_name and spoken_name != company_only and _normalize_ws(spoken_name) in _speaker_text(parts["text"], "상대") and spoken_name not in {c["name"] for c in matches}:
        name, company, status = spoken_name, company_only, "새 연락처"
        same_number = ", ".join(c["name"] for c in matches)
        guidance = f"연락처에 없는 이름이에요. 같은 번호를 쓰는 사람({same_number})의 카드와 합치지 않았어요."
    elif no_name:
        name, company, status = "", company_only, "이름 미확인"
        guidance = f"연락처로 여러 사람이 확인되어 이름을 정하지 못했어요. 회사: {company_only}"
    elif contact is None:
        speaker_name = answer.get("speaker_name")
        speaker_company = answer.get("speaker_company")
        if speaker_name:
            name, company, status = speaker_name, speaker_company or "", "새 연락처"
        else:
            name, company, status = "", speaker_company or "", "확인 필요"
        guidance = "상대를 정하지 못했어요. 기존 카드와 합치지 않았어요."
    else:
        name, company, status = contact["name"], contact["company"], "기존"
        guidance = ""
    items, new_done = _merge_items(
        previous_items,
        answer.get("items") or [],
        {item.get("prev_id") for item in existing_done if isinstance(item.get("prev_id"), int)},
        parts["at"].date().isoformat(),
        parts["method"],
    )
    for item in items:
        if item.get("change") == "추가":
            continue
        receipt = _receipt_sentence(item, parts["text"])
        if receipt:
            item["check"] = _append_check(item.get("check"), f"상대가 받았다고 말했어요. 끝난 일인지 확인해 주세요: {receipt}")
    done = list(existing_done) + new_done
    facts = list(existing_facts)
    for fact in answer.get("facts") or []:
        if not isinstance(fact, dict):
            continue
        quote = fact.get("quote")
        if quote is not None and _normalize_ws(quote) not in _normalize_ws(parts["text"]):
            continue
        spoken = _normalize_ws(quote)
        if spoken and spoken in _speaker_text(parts["text"], "나") and spoken not in _speaker_text(parts["text"], "상대"):
            continue  # 내가 한 말은 '상대가 알려 준 것'이 아니다.
        facts.append({"text": str(fact.get("text") or ""), "quote": str(quote or "")})
    for item in items:
        from_id = item.get("from_id")
        if not isinstance(from_id, int):
            continue
        source = next((p for p in previous_items if p.get("prev_id") == from_id), None)
        if source is None:
            source = next((p for p in existing_done if p.get("prev_id") == from_id), None)
        if source is not None and not item.get("work"):
            item["work"] = list(source.get("work") or [])
    if dropped_facts:
        guidance = (guidance + " " if guidance else "") + "근거가 원문에 없는 사실은 뺐어요."
    card = {
        "name": name,
        "company": company,
        "status": status,
        "guidance": guidance.strip(),
        "last_contact": {"at": parts["at"].date().isoformat(), "method": parts["method"]},
        "purpose": answer.get("purpose"),
        "items": items,
        "done": done,
        "facts": facts,
    }
    if checks:
        card["guidance"] = (card["guidance"] + " " if card["guidance"] else "") + " ".join(checks)
    return card


def _normalize_ws(value: str) -> str:
    return "".join(str(value or "").split())