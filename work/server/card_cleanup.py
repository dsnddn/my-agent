"""card_engine.py의 결과를 받은 뒤, 화면에 보내기 전에 이번 연락에서 생긴 오류를 바로잡는다.

채점에 쓴 엔진과 지시문은 그대로 두기 위해 따로 둔다. Solar를 다시 부르지 않는다.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

import card_engine

# 결과물의 이름이 아니라 주고받는 동작이나 날짜를 뜻하는 말
ACTION_RE = re.compile(r"^(\d.*|받.*|수령|수신|발송|송부|제출|까지|오늘|내일|모레|이번|다음|.요일(까지)?)$")


def _deliverable(text: str) -> set[str]:
    return {word for word in card_engine._key_words(text) if not ACTION_RE.match(word)}


def drop_answered_requests(card: dict) -> dict:
    """같은 연락에서 결과물과 기한이 모두 같은 약속이 생겼으면 그 요청은 이미 답한 것이다."""
    items = card.get("items") or []
    promises = [
        (_deliverable(item.get("text")), item.get("due"))
        for item in items
        if item.get("kind") == "내 약속" and item.get("change") == "추가"
    ]

    def answered(item: dict) -> bool:
        if item.get("kind") != "상대 요청" or item.get("change") != "추가":
            return False
        words = _deliverable(item.get("text"))
        return bool(words) and (words, item.get("due")) in promises

    card["items"] = [item for item in items if not answered(item)]
    return card


# 같은 부탁을 다르게 적을 때 붙는 말
WRAPPER_RE = re.compile(r"^(확인.*|안내.*|요청.*|답변.*|회신.*|알려.*|알리.*|문의.*)$")


def merge_deferred_requests(card: dict, text: str) -> dict:
    """"교육비도 알려 주세요"와 "교육비는 확인해 보겠습니다"가 두 건이 되면 상대의 부탁 한 건으로 합친다."""
    mine, theirs = _squash(_said(text, "나")), _squash(_said(text, "상대"))

    def new_request(item: dict) -> bool:
        return item.get("kind") == "상대 요청" and item.get("change") == "추가" and bool(item.get("quote"))

    def topic(item: dict) -> tuple:
        return {word for word in _deliverable(item.get("text")) if not WRAPPER_RE.match(word)}, item.get("due")

    items = card.get("items") or []
    asked = [topic(item) for item in items if new_request(item) and _squash(item["quote"]) in theirs]
    card["items"] = [
        item for item in items
        if not (new_request(item) and _squash(item["quote"]) in mine and _squash(item["quote"]) not in theirs and topic(item)[0] and topic(item) in asked)
    ]
    return card


def _turns(text: str) -> list[tuple[str, str]]:
    """연락을 (말한 사람, 말) 순서로 나눈다. 같은 사람이 이어서 한 말은 하나로 묶는다."""
    turns: list[tuple[str, str]] = []
    for line in text.splitlines():
        match = re.match(r"\s*(상대|나):\s*(.*)", line)
        if match and not (turns and turns[-1][0] == match.group(1)):
            turns.append((match.group(1), match.group(2)))
        elif turns:
            speaker, said = turns[-1]
            turns[-1] = (speaker, f"{said}\n{match.group(2) if match else line.strip()}")
    return turns


def _said(text: str, speaker: str) -> str:
    return "\n".join(said for who, said in _turns(text) if who == speaker)


# 무엇을 하겠다는 것인지 따로 말하지 않고 부탁을 그대로 받아들인 대답
ACCEPT_RE = re.compile(
    r"^(네|넵|예|넹)?[\s,.!~]*((네|넵|예|알겠습니다|그때까지|그렇게|그날까지|바로|꼭|정리해서|준비해서|작성해서)[\s,.!~]*)*"
    r"(정리|준비|작성|전달|발송|송부|제출|처리)?(해|하)?\s*(보내)?\s*((드리|하|보내)?겠습니다|(드릴|할|보낼)게요)[\s.!~]*$"
)


def accept_requests(card: dict, text: str) -> dict:
    """부탁이 하나뿐인데 내가 '넵 전달드리겠습니다'처럼 받아들였으면 내 약속으로 바꾼다."""
    turns = _turns(text)
    new = [item for item in card.get("items") or [] if item.get("change") == "추가"]
    for index, (speaker, said) in enumerate(turns[:-1]):
        if speaker != "상대":
            continue
        asked = [item for item in new if item.get("quote") and _squash(item["quote"]) in _squash(said)]
        reply = next((line.strip() for line in turns[index + 1][1].splitlines() if line.strip()), "")
        if len(asked) != 1 or asked[0].get("kind") != "상대 요청":
            continue
        if ACCEPT_RE.match(reply) and not re.fullmatch(r"[\s,.!~]*((네|넵|예|넹)[\s,.!~]*)?알겠습니다[\s.!~]*", reply):
            asked[0]["kind"] = "내 약속"
            asked[0]["reason"] = f"상대가 부탁했고 내가 '{reply}'라고 답했습니다."
    return card


# 상대가 받았거나 더 필요 없다고 한 말, 내가 이미 했다고 한 말
RECEIVED_RE = re.compile(r"(?<!못)(?<!못 )(?<!안)(?<!안 )(받았|받아 ?보았|받아 ?봤|잘 봤|잘 보았)|확인했|확인하였|안 ?하셔도|않으셔도|필요 ?없|취소")
I_DID_RE = re.compile(r"(보냈|드렸|전달했|발송했|송부했|제출했|올렸|마쳤|끝냈|완료했|보내 ?드립니다|보내 ?드려요|송부 ?드립니다|전달 ?드립니다|첨부합니다|첨부했)")
SMALL_TALK_RE = re.compile(r"안녕하세요|네|넵|예|알겠습니다|감사합니다|고맙습니다|수고하세요|들어가세요|확인하겠습니다|[\s,.!~]")
NOT_DONE_CHECK = "AI는 끝났다고 봤지만 보냈다는 말이 없어 남겨 두었습니다."


def keep_unproven_done(card: dict, text: str, previous: dict | None) -> dict:
    """근거 없이 완료로 넘어간 일을 할 일로 되돌린다. 상대가 보낸 것을 내가 보낸 것으로 읽는 경우를 막는다."""
    before = {item.get("prev_id"): item for item in (previous or {}).get("items") or []}
    continued = {item.get("from_id") for item in card.get("items") or [] if item.get("change") == "추가"}
    mine = _said(text, "나")
    theirs = _said(text, "상대")
    received = bool(RECEIVED_RE.search(theirs) or card_engine.CANCEL_RE.search(_squash(theirs)))
    done = []
    for item in card.get("done") or []:
        old = before.get(item.get("prev_id"))
        if old is None or item.get("prev_id") in continued:
            done.append(item)
            continue
        # 질문은 답만 해도 끝나지만, 보내기로 한 일은 보냈다는 말이 있어야 끝난다.
        sending = old.get("kind") == "내 약속" or re.search(r"보내|전달|제출|송부|발송", old.get("text") or "")
        proven = received or (I_DID_RE.search(mine) if sending else SMALL_TALK_RE.sub("", mine))
        if proven:
            done.append(item)
        else:
            card.setdefault("items", []).append({**old, "change": "유지", "check": NOT_DONE_CHECK})
    card["done"] = done
    return card


ASK_RE = re.compile(r"(확인|검토|회신|답변|답장|진행|처리)\s*(좀\s*)?(부탁\s*드립니다|부탁\s*드려요|부탁\s*드리겠습니다|해\s*주세요|해\s*주시기 바랍니다)")
MISSED_CHECK = "AI가 빠뜨려 원문에서 찾아 넣었습니다."


def add_missed_ask(card: dict, text: str) -> dict:
    """내가 아직 답하지 않은 마지막 말에 '확인 부탁드립니다' 같은 부탁이 있는데 할 일에 없으면 넣는다."""
    turns = _turns(text)
    items = card.setdefault("items", [])
    if not turns or turns[-1][0] != "상대":
        return card
    for sentence in re.split(r"(?<=니다)[.!]?\s+|(?<=요)[.!?]?\s+|(?<=[.!?])\s+|\n", turns[-1][1]):
        match = ASK_RE.search(sentence)
        if not match:
            continue
        verb = match.group(1)
        quotes = [_squash(item.get("quote")) for item in items if item.get("change") in ("추가", "변경")]
        if any(verb in (item.get("text") or "") for item in items) or any(quote and quote in _squash(sentence) or _squash(sentence) in quote for quote in quotes):
            continue
        target = sentence[: match.start()].strip()
        method = (card.get("last_contact") or {}).get("method") or "연락"
        name = f"{target} {verb}하기" if card_engine._key_words(target) and len(target) <= 20 and not target.startswith("읽고") else f"{method}로 받은 내용 {target + ' ' if target.startswith('읽고') else ''}{verb}하기"
        used = [item.get("prev_id") or 0 for item in items + (card.get("done") or [])]
        contact = card.get("last_contact") or {}
        items.append({
            "prev_id": max(used, default=0) + 1, "from_id": None, "due": None, "due_text": None, "quote": sentence.strip(),
            "check": MISSED_CHECK, "change": "추가", "kind": "상대 요청", "text": name,
            "reason": "상대가 부탁했고 이번 연락에 내 답이 없습니다.", "work": [], "history": [],
            "source_at": contact.get("at"), "source_method": contact.get("method"),
        })
    return card


PLACE_LABEL_RE = re.compile(r"장소|위치|주소")
PLACE_QUOTE_RE = re.compile(r"장소|위치|주소|에서|\d+\s*층|\d+\s*호|회의실|강당|센터|사무실|본사|지사")
DATE_WORD_RE = re.compile(r"\d+\s*(월|일|시)(?![가-힣])|[월화수목금토일]요일")


def drop_misread_facts(card: dict, text: str) -> dict:
    """근거 문장은 원문에 있지만 값의 뜻이 다른 사실을 뺀다. 예: '1월 현장 안전 교육'에서 나온 '교육 장소: 1월 현장'."""
    def misread(fact: dict) -> bool:
        label, colon, value = (fact.get("text") or "").partition(":")
        quote = fact.get("quote") or ""
        if not colon or not quote or _squash(quote) not in _squash(text) or not PLACE_LABEL_RE.search(label):
            return False
        return bool(DATE_WORD_RE.search(value)) or not PLACE_QUOTE_RE.search(quote)

    card["facts"] = [fact for fact in card.get("facts") or [] if not misread(fact)]
    return card


def merge_repeated_items(card: dict, previous: dict | None) -> dict:
    """AI가 이전 할 일을 번호 없이 다시 적어 두 건이 되면 새로 생긴 쪽을 지우고 원래 할 일을 남긴다."""
    before = {item.get("prev_id") for item in (previous or {}).get("items") or []}
    items = card.get("items") or []
    kept = [item for item in items if item.get("prev_id") in before]
    result = []
    for item in items:
        words = _deliverable(item.get("text"))
        twin = next((old for old in kept if item not in kept and item.get("change") == "추가" and words
                     and (_deliverable(old.get("text")), old.get("kind")) == (words, item.get("kind"))
                     and item.get("due") in (None, old.get("due"))), None)
        if twin is None:
            result.append(item)
            continue
        rest = " ".join((twin.get("check") or "").replace(card_engine.OMITTED_CHECK, "").split()).strip(" ;,/·")
        twin["check"] = rest or None
    card["items"] = result
    return card


DETAIL_RE = re.compile(r"(넣|추가|포함|반영|빼|제외)\S*$")


def merge_added_detail(card: dict, previous: dict | None) -> dict:
    """'회의 자료 보내기'가 있는데 '회의 자료에 실적 넣기'가 따로 생기면, 새 일이 아니라 원래 할 일의 내용이 바뀐 것이다."""
    before = {item.get("prev_id") for item in (previous or {}).get("items") or []}
    items = card.get("items") or []
    result = []
    for item in items:
        name = item.get("text") or ""
        target, detail = None, ""
        if item.get("change") == "추가" and item.get("kind") == "내 약속" and not item.get("due") and DETAIL_RE.search(name):
            for old in items:
                if old.get("prev_id") not in before or old.get("change") != "유지" or old.get("kind") != "내 약속":
                    continue
                thing = re.sub(r"^(\d+\s*[월일]\s*)+|\s*\S+기$", "", old.get("text") or "").strip()
                if len(thing) >= 3 and name.startswith(thing):
                    target, detail = old, re.sub(r"^(에서|에는|에|은|는|을|를)?\s*", "", name[len(thing):])
        if target is None or not detail:
            result.append(item)
            continue
        target["history"] = list(target.get("history") or []) + [{key: target.get(key) for key in ("text", "due", "quote", "source_at", "source_method")}]
        target.update({"text": f"{target['text']} ({detail})", "change": "변경"})
        target.update({key: item.get(key) for key in ("quote", "reason", "source_at", "source_method")})
    card["items"] = result
    return card


VAGUE_DUE_RE = re.compile(r"(?:[가-힣0-9]+\s*){1,3}(?:쯤|즈음|무렵)")


def drop_guessed_due(card: dict) -> dict:
    """'다음 주쯤'처럼 날짜를 정하지 않은 말에 AI가 특정 날짜를 붙였으면 그 날짜를 뺀다."""
    for item in card.get("items") or []:
        if item.get("change") not in ("추가", "변경"):
            continue
        match = VAGUE_DUE_RE.search(item.get("due_text") or "")
        if match:
            item["due"] = None
            item["check"] = f"기한을 '{match.group(0).strip()}'으로만 말해 날짜를 정하지 않았어요."
    return card


CONTACT_AT_RE = re.compile(r"^일시:\s*(\d{4}-\d{2}-\d{2})(?:\s+(\d{2}:\d{2}))?", re.M)
WITHIN_DAYS_RE = re.compile(r"(?<!\d)(?<!월)(?<!월 )(\d{1,2})\s*일\s*(?:이내|내(?![가-힣])|내로|내에|안에|안으로)")
WRONG_DUE_CHECK = "기한 계산이 due와 맞지 않아요."


def fix_within_days(card: dict, text: str) -> dict:
    """'3일 내로'는 매달 3일이 아니라 연락한 날부터 3일이다. 기한을 다시 계산하고 엔진이 잘못 붙인 표시를 뗀다."""
    contact = CONTACT_AT_RE.search(text)
    if not contact:
        return card
    for item in card.get("items") or []:
        match = WITHIN_DAYS_RE.search(item.get("due_text") or "")
        if not match or item.get("change") not in ("추가", "변경"):
            continue
        day = datetime.strptime(contact.group(1), "%Y-%m-%d") + timedelta(days=int(match.group(1)))
        item["due"] = f"{day:%Y-%m-%d}" + (item.get("due") or "")[10:]
        item["check"] = (item.get("check") or "").replace(WRONG_DUE_CHECK, "").strip(" ;,/·") or None
    return card


AFTER_TIME = r"(?<!\d)(?:(\d{1,2})\s*시간(?:\s*(?:(\d{1,2})\s*분|(반)))?|(\d{1,3})\s*분)\s*(?:뒤|후|있다가|이따가?|이내|내로|내에|내(?![가-힣])|안에|안으로)"
AFTER_TIME_RE = re.compile(AFTER_TIME)
CALL_BACK_RE = re.compile(AFTER_TIME + r".*?(?:연락|전화|회신|답장)\s*(?:을|를)?\s*(?:다시\s*)?(?:드리겠|하겠|드릴게|할게)")
# '한 시간 30분 뒤', '3시 30분 후', '20~30분 뒤', '회의 끝나고 30분 뒤'는 앞말까지 알아야 하므로 계산하지 않는다.
UNCLEAR_BEFORE_RE = re.compile(r"(?:시간|[\d한두세네섯곱덟홉열]\s*시)\s*(?:하고)?\s*$|[~\-]\s*$|끝나|끝난|마치|마친|도착|시작")


def _after_time(match, text: str) -> str | None:
    """'30분 뒤', '1시간 30분 뒤', '1시간 반 뒤'를 연락한 시각부터 센다. 계산할 수 없으면 None."""
    contact = CONTACT_AT_RE.search(text)
    if not contact or not contact.group(2) or UNCLEAR_BEFORE_RE.search(match.string[: match.start()]):
        return None
    hours, minutes, half, only = match.group(1, 2, 3, 4)
    total = int(only) if only else int(hours) * 60 + (30 if half else int(minutes or 0))
    due = datetime.strptime(" ".join(contact.groups()), "%Y-%m-%d %H:%M") + timedelta(minutes=total)
    return f"{due:%Y-%m-%d %H:%M}"


def fix_after_time(card: dict, text: str) -> dict:
    """'30분 뒤'는 30일이 아니라 연락한 시각부터 30분이다. AI가 날짜로 잘못 읽어도 다시 계산한다."""
    for item in card.get("items") or []:
        match = AFTER_TIME_RE.search(item.get("due_text") or "")
        due = _after_time(match, text) if match and item.get("change") in ("추가", "변경") else None
        if due:
            item["due"] = due
            item["check"] = (item.get("check") or "").replace(WRONG_DUE_CHECK, "").strip(" ;,/·") or None
    return card


def add_missed_call_back(card: dict, text: str) -> dict:
    """내가 '30분 뒤에 연락드리겠습니다'처럼 시간을 정해 약속했는데 할 일에 없으면 원문에서 찾아 넣는다."""
    contact = CONTACT_AT_RE.search(text)
    if not contact or not contact.group(2):
        return card
    items = card.setdefault("items", [])
    asked = ""
    for speaker, said in _turns(text):
        if speaker == "상대":
            asked = said
            continue
        for sentence in re.split(r"(?<=[.!?])\s+|\n", said):
            match = CALL_BACK_RE.search(sentence)
            due = _after_time(match, text) if match and not sentence.rstrip().endswith("?") else None
            if not due:
                continue
            quotes = [_squash(item.get("quote")) for item in items if item.get("change") in ("추가", "변경")]
            if any(quote and (quote in _squash(sentence) or _squash(sentence) in quote) for quote in quotes):
                continue
            used = [item.get("prev_id") or 0 for item in items + (card.get("done") or [])]
            question = " ".join(asked.split())
            items.append({
                "prev_id": max(used, default=0) + 1, "from_id": None, "due": due, "due_text": AFTER_TIME_RE.search(sentence).group(0),
                "quote": sentence.strip(), "check": None, "change": "추가", "kind": "내 약속",
                "text": "확인하고 다시 연락하기" if "확인" in sentence else "다시 연락하기",
                "reason": (f"상대가 '{question}'라고 했고, " if question else "") + "내가 시간을 정해 연락하겠다고 했습니다. AI가 빠뜨려 원문에서 찾아 넣었습니다.",
                "work": [], "history": [], "source_at": contact.group(1), "source_method": (card.get("last_contact") or {}).get("method"),
            })
    return card


def align_reason(card: dict) -> dict:
    """상대의 부탁으로 남은 일인데 이유가 '내 약속으로 추가한다'라고 적혀 있으면 화면의 분류와 맞춘다."""
    for item in card.get("items") or []:
        if item.get("kind") == "상대 요청" and item.get("change") == "추가" and "내 약속" in (item.get("reason") or ""):
            item["reason"] = "상대가 물었고 아직 답하지 않았습니다."
    return card


def _squash(value) -> str:
    return "".join(str(value or "").split())


def tidy(card: dict, text: str, cards: list[dict]) -> dict:
    """앱에서 연락 한 건을 반영할 때 거치는 정리 전체."""
    previous = card_engine._select_card(cards, card) if card.get("name") else None
    drop_answered_requests(card)
    merge_deferred_requests(card, text)
    accept_requests(card, text)
    keep_unproven_done(card, text, previous)
    add_missed_ask(card, text)
    drop_misread_facts(card, text)
    merge_repeated_items(card, previous)
    merge_added_detail(card, previous)
    drop_guessed_due(card)
    fix_within_days(card, text)
    fix_after_time(card, text)
    add_missed_call_back(card, text)
    align_reason(card)
    # 같은 날 여러 번 연락해도 구분되도록 마지막 연락에 시각을 붙인다.
    match = re.search(r"^일시:\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2})", text, re.M)
    if match and card.get("last_contact"):
        card["last_contact"]["at"] = match.group(1)
    return card
