"""통합 맥락 목업/병합 규칙.

실제 LLM 없이 여러 기록을 같은 사람/건의 통합 맥락으로 묶는 최소 예시예요.
실제 LLM 어댑터를 붙일 때 이 함수의 출력 형식을 그대로 목표로 쓰면 돼요.
"""

from collections import OrderedDict
import re


def _norm(text):
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def _unique(values):
    seen = set()
    out = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            out.append(value)
    return out


def _resolve_status(field, statuses):
    if field == "commitments":
        if "done" in statuses:
            return "done"
        if "active" in statuses and statuses[-1] == "active":
            return "active"
        return "unknown"
    if "answered" in statuses:
        return "answered"
    if "open" in statuses and statuses[-1] == "open":
        return "open"
    return "unknown"


def _needs_review(text):
    return bool(re.search(r"\?|가능한가요|됐나요|어떨까요|할 수 있나요", _norm(text)))


def _clean_commitment(item):
    if isinstance(item, str):
        item = {"text": item, "status": "active", "who": "unknown"}
    return {
        "text": item.get("text", ""),
        "who": item.get("who", "unknown"),
        "from": item.get("from"),
        "to": item.get("to"),
        "due_text": item.get("due_text"),
        "due_date": item.get("due_date"),
        "due_time": item.get("due_time"),
        "status": item.get("status", "unknown"),
        "source_record_ids": _unique(item.get("source_record_ids", [])),
        "needs_review": _needs_review(item.get("text", "")),
        "confidence": item.get("confidence", 0.7),
    }


def _clean_request(item):
    if isinstance(item, str):
        item = {"text": item, "status": "unknown"}
    return {
        "text": item.get("text", ""),
        "status": item.get("status", "unknown"),
        "from": item.get("from"),
        "to": item.get("to"),
        "source_record_ids": _unique(item.get("source_record_ids", [])),
        "confidence": item.get("confidence", 0.7),
    }


def _clean_progress(value, record_id):
    if isinstance(value, dict):
        return {
            "text": value.get("text", ""),
            "status": value.get("status"),
            "who": value.get("who", "unknown"),
            "from": value.get("from"),
            "to": value.get("to"),
            "at": value.get("at"),
            "source_record_id": value.get("source_record_id", record_id),
            "confidence": value.get("confidence", 0.6),
        }
    return {
        "text": str(value or ""),
        "status": "unknown",
        "who": "unknown",
        "from": None,
        "to": None,
        "at": None,
        "source_record_id": record_id,
        "confidence": 0.6,
    }


def _clean_related(value, record_id):
    if isinstance(value, dict):
        return value
    return {
        "counterpart": {"name": record_id, "company": ""},
        "record_id": record_id,
        "at": None,
        "purpose": str(value or ""),
        "note": None,
    }


def _merge_key(item, field):
    parts = [_norm(item.get("text", ""))]
    if field == "commitments":
        parts.extend([
            _norm(item.get("who", "unknown")),
            _norm(item.get("from") or ""),
            _norm(item.get("to") or ""),
        ])
    else:
        parts.extend([
            _norm(item.get("from") or ""),
            _norm(item.get("to") or ""),
        ])
    return " | ".join(parts)


def _merge(records, field, clean):
    groups = OrderedDict()
    for record in records:
        for item in record.get(field, []):
            item = clean(item)
            key = _merge_key(item, field)
            if not key:
                continue
            if key not in groups:
                entry = dict(item)
                entry["source_record_ids"] = [record["id"]]
                entry["status_history"] = [item.get("status", "unknown")]
                entry["first_record_id"] = record["id"]
                entry["last_record_id"] = record["id"]
                groups[key] = entry
            else:
                entry = groups[key]
                if record["id"] not in entry["source_record_ids"]:
                    entry["source_record_ids"].append(record["id"])
                entry["last_record_id"] = record["id"]
                entry["status_history"].append(item.get("status", "unknown"))

    merged = []
    updates = []
    for entry in groups.values():
        statuses = entry["status_history"]
        status = _resolve_status(field, statuses)
        item = {key: value for key, value in entry.items() if key not in ("status_history", "first_record_id", "last_record_id")}
        item["status"] = status
        item["source_record_ids"] = _unique(entry["source_record_ids"])
        item.setdefault("confidence", 0.7)
        merged.append(clean(item))

        if len(entry["source_record_ids"]) == 1:
            update_type = "added"
        elif statuses[0] != statuses[-1]:
            update_type = "resolved" if status in ("answered", "done") else "changed"
        else:
            update_type = "unchanged"
        updates.append({
            "type": update_type,
            "target": entry.get("text", ""),
            "source_record_id": entry["last_record_id"],
            "text": entry.get("text", ""),
        })
    return merged, updates


def build_integrated_context(records):
    if not records:
        raise ValueError("records is empty")

    ordered = sorted(records, key=lambda record: record["at"])
    first_case = ordered[0].get("case") or {"topic": "일반", "key": "일반"}
    case = dict(first_case)
    case.setdefault("owner", None)
    case.setdefault("status", None)
    case.setdefault("next_action", None)
    for record in ordered:
        record_case = record.get("case") or {"topic": "일반", "key": "일반"}
        if (_norm(record_case.get("key") or record_case.get("topic")) != _norm(case.get("key") or case.get("topic"))):
            raise ValueError("records must share one case")

    counterpart = ordered[0].get("counterpart", {})
    participants = []
    seen_participants = set()
    for record in ordered:
        participant = record.get("counterpart", {})
        key = (_norm(participant.get("name")), _norm(participant.get("company")))
        if key not in seen_participants:
            seen_participants.add(key)
            participants.append(participant)

    commitments, commitment_updates = _merge(ordered, "commitments", _clean_commitment)
    requests, request_updates = _merge(ordered, "requests", _clean_request)
    updates = commitment_updates + request_updates

    decisions = _unique([text for record in ordered for text in record.get("decisions", [])])
    cautions = _unique([text for record in ordered for text in record.get("cautions", [])])
    unresolved = _unique([text for record in ordered for text in record.get("unresolved", [])])

    open_items = [request["text"] for request in requests if request["status"] == "open"]
    open_items += [commitment["text"] for commitment in commitments if commitment["status"] == "active"]

    unknown = _unique(
        [text for record in ordered for text in record.get("unknown", [])]
        + [request["text"] for request in requests if request["status"] == "unknown"]
        + [commitment["text"] for commitment in commitments if commitment["status"] == "unknown"]
    )

    progress = []
    for record in ordered:
        for value in record.get("progress", []) or []:
            progress.append(_clean_progress(value, record["id"]))

    related_context = []
    for record in ordered:
        if record.get("counterpart") != counterpart:
            related_context.append({
                "counterpart": record.get("counterpart", {}),
                "record_id": record["id"],
                "at": record.get("at"),
                "purpose": record.get("purpose"),
                "note": record.get("note"),
            })

    evidence = []
    for commitment in commitments:
        evidence.append({
            "quote": commitment.get("text", ""),
            "source_record_id": commitment["source_record_ids"][-1],
            "kind": "commitment",
        })
    for request in requests:
        evidence.append({
            "quote": request["text"],
            "source_record_id": request["source_record_ids"][-1],
            "kind": "request",
        })
    for item in progress:
        evidence.append({
            "quote": item.get("text", ""),
            "source_record_id": item["source_record_id"],
            "kind": "progress",
        })

    latest = ordered[-1]
    latest_progress = progress[-1] if progress else None
    participant_text = " · ".join(
        f"{item.get('name') or '이름 없음'}/{item.get('company') or '회사 없음'}"
        for item in participants
    )
    progress_text = ""
    if latest_progress:
        progress_text = f" · 진행: {latest_progress.get('text') or '기록 없음'} ({latest_progress.get('status') or 'unknown'})"
    summary = {
        "text": f"{case.get('topic') or '일반'} · {participant_text} · 기록 {len(ordered)}건 · 최신 {latest.get('purpose') or '내용 없음'}{progress_text}",
        "source_record_ids": [latest["id"]],
        "confidence": 0.6,
    }

    return {
        "schema_version": "0.2",
        "counterpart": counterpart,
        "participants": participants,
        "case": case,
        "records": [
            {
                "id": record["id"],
                "channel": record["channel"],
                "at": record["at"],
                "purpose": record.get("purpose"),
                "counterpart": record.get("counterpart", {}),
                "case": record.get("case") or {},
                "note": record.get("note"),
            }
            for record in ordered
        ],
        "commitments": commitments,
        "requests": requests,
        "decisions": decisions,
        "cautions": cautions,
        "unresolved": unresolved,
        "updates": updates,
        "progress": progress,
        "summary": summary,
        "related_context": related_context,
        "open_items": _unique(open_items),
        "unknown": _unique(unknown),
        "evidence": evidence,
    }


def build_all(records):
    groups = OrderedDict()
    for record in records:
        case = record.get("case") or {"topic": "일반", "key": "일반"}
        key = _norm(case.get("key") or case.get("topic") or "일반")
        groups.setdefault(key, []).append(record)
    return [build_integrated_context(group) for group in groups.values()]
