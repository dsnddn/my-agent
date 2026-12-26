"""통합 맥락 목업 평가 하네스.

실행: python3 evaluate_context.py
"""

import json
from pathlib import Path

from context_mock import build_all

SCHEMA = json.loads(Path(__file__).with_name("context-schema.json").read_text(encoding="utf-8"))


def record(record_id, channel, at, name, company, topic, purpose, commitments, requests,
           decisions=None, cautions=None, unresolved=None, unknown=None, progress=None):
    case_key = topic
    return {
        "id": record_id,
        "channel": channel,
        "at": at,
        "counterpart": {"name": name, "company": company},
        "case": {"topic": topic, "key": case_key},
        "purpose": purpose,
        "commitments": commitments,
        "requests": requests,
        "decisions": decisions or [],
        "cautions": cautions or [],
        "unresolved": unresolved or [],
        "unknown": unknown or [],
        "progress": progress or [],
    }


def commitment(text, status="active", who="me", due_text=None, from_=None, to=None):
    return {"text": text, "who": who, "status": status, "due_text": due_text, "from": from_, "to": to}


def request(text, status="open", from_=None, to=None):
    return {"text": text, "status": status, "from": from_, "to": to}


def _resolve_ref(ref, root):
    if not ref.startswith("#/"):
        raise ValueError(f"unsupported ref: {ref}")
    node = root
    for part in ref[2:].split("/"):
        node = node[part.replace("~1", "/").replace("~0", "~")]
    return node


def _validate_type(value, type_spec, path, errors):
    types = type_spec if isinstance(type_spec, list) else [type_spec]
    ok = False
    for expected in types:
        if expected == "object" and isinstance(value, dict):
            ok = True
        elif expected == "array" and isinstance(value, list):
            ok = True
        elif expected == "string" and isinstance(value, str):
            ok = True
        elif expected == "boolean" and isinstance(value, bool):
            ok = True
        elif expected == "null" and value is None:
            ok = True
        elif expected == "integer" and isinstance(value, int) and not isinstance(value, bool):
            ok = True
        elif expected == "number" and isinstance(value, (int, float)) and not isinstance(value, bool):
            ok = True
    if not ok:
        errors.append(f"{path}: expected type {type_spec}, got {type(value).__name__}")


def validate_schema(instance, schema, root=None, path="$"):
    if root is None:
        root = schema
    errors = []
    if "$ref" in schema:
        return validate_schema(instance, _resolve_ref(schema["$ref"], root), root, path)
    if "const" in schema and instance != schema["const"]:
        errors.append(f"{path}: expected const {schema['const']!r}, got {instance!r}")
    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: {instance!r} not in enum {schema['enum']!r}")
    if "type" in schema:
        _validate_type(instance, schema["type"], path, errors)
    if isinstance(instance, dict):
        for key in schema.get("required", []):
            if key not in instance:
                errors.append(f"{path}.{key}: required")
        properties = schema.get("properties", {})
        for key, value in instance.items():
            if key in properties:
                errors.extend(validate_schema(value, properties[key], root, f"{path}.{key}"))
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}: additional property {key!r} not allowed")
    if isinstance(instance, list) and "items" in schema:
        for index, value in enumerate(instance):
            errors.extend(validate_schema(value, schema["items"], root, f"{path}[{index}]"))
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: {instance} < minimum {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{path}: {instance} > maximum {schema['maximum']}")
    return errors


def _id_values(value):
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    return list(value)


def validate_contract(context):
    errors = []
    records = context.get("records") or []
    ids = [record.get("id") for record in records]
    if len(ids) != len(set(ids)):
        errors.append("duplicate record ids")
    id_set = set(ids)

    def check_source(value, label):
        for source_id in _id_values(value):
            if source_id not in id_set:
                errors.append(f"{label}: unknown record id {source_id!r}")

    for item in context.get("commitments", []):
        check_source(item.get("source_record_ids", []), f"commitment {item.get('text')!r}")
    for item in context.get("requests", []):
        check_source(item.get("source_record_ids", []), f"request {item.get('text')!r}")
    for item in context.get("progress", []):
        if item.get("source_record_id") not in id_set:
            errors.append(f"progress: unknown record id {item.get('source_record_id')!r}")
    for item in context.get("related_context", []):
        if item.get("record_id") not in id_set:
            errors.append(f"related_context: unknown record id {item.get('record_id')!r}")
    for item in context.get("evidence", []):
        check_source([item.get("source_record_id")], f"evidence {item.get('kind')!r}")
    check_source(context.get("summary", {}).get("source_record_ids", []), "summary")

    participant_pairs = {
        (item.get("name"), item.get("company"))
        for item in context.get("participants", [])
    }
    record_pairs = {
        (record.get("counterpart", {}).get("name"), record.get("counterpart", {}).get("company"))
        for record in records
    }
    missing = participant_pairs - record_pairs
    if missing:
        errors.append(f"participants missing from records: {sorted(missing, key=repr)}")
    if len(participant_pairs) != len(context.get("participants", [])):
        errors.append("duplicate participants")

    times = [record.get("at") for record in records]
    if times != sorted(times):
        errors.append("records are not sorted by at")

    cases = {
        (record.get("case", {}).get("key"), record.get("case", {}).get("topic"))
        for record in records
    }
    expected_case = (context.get("case", {}).get("key"), context.get("case", {}).get("topic"))
    if records and cases != {expected_case}:
        errors.append(f"records case mismatch: {cases!r} != {expected_case!r}")

    for item in context.get("related_context", []):
        pair = (item.get("counterpart", {}).get("name"), item.get("counterpart", {}).get("company"))
        if pair not in participant_pairs:
            errors.append(f"related_context counterpart not in participants: {pair!r}")

    return errors


def _self_test():
    if not FIXTURES:
        return False
    contexts = build_all(FIXTURES[0]["records"])
    if not contexts:
        return False
    base = contexts[0]

    missing_schema = json.loads(json.dumps(base))
    del missing_schema["participants"]
    schema_errors = validate_schema(missing_schema, SCHEMA)
    if not schema_errors:
        print("schema self-test: FAIL")
        return False

    bad_contract = json.loads(json.dumps(base))
    if bad_contract.get("evidence"):
        bad_contract["evidence"][0]["source_record_id"] = "missing"
    if not any("unknown record id" in error for error in validate_contract(bad_contract)):
        print("contract self-test: FAIL")
        return False

    if not base.get("commitments"):
        print("schema self-test: FAIL (no commitments to mutate)")
        return False

    bad_status = json.loads(json.dumps(base))
    bad_status["commitments"][0]["status"] = "완료"
    if not any("'완료'" in error for error in validate_schema(bad_status, SCHEMA)):
        print("schema self-test: FAIL (commitment status '완료')")
        return False

    with_memo = json.loads(json.dumps(base))
    with_memo["commitments"][0]["메모"] = "메모 필드 확인"
    if not any("additional property '메모'" in error for error in validate_schema(with_memo, SCHEMA)):
        print("schema self-test: FAIL (commitment extra field '메모')")
        return False

    print("self-test: PASS")
    return True


FIXTURES = [
    {
        "name": "같은 사람/건, 후속 기록에서 요청 해결",
        "records": [
            record(
                "r1", "sms", "2026-12-21T14:35:00", "김하늘", "한빛물류", "배송 일정",
                "배송 일정 재확인",
                [commitment("내일 오전 9시까지 연락드리겠습니다", due_text="내일 오전 9시")],
                [request("배송 일정 확인", "open"), request("담당자 연결 요청", "open"), request("환불 절차 문의", "unknown")],
            ),
            record(
                "r2", "email", "2026-12-21T14:40:00", "김하늘", "한빛물류", "배송 일정",
                "배송 일정 관련 메일",
                [commitment("내일 오후 5시까지 회신드리겠습니다", due_text="내일 오후 5시")],
                [request("배송 일정 확인", "open"), request("담당자 연결 요청", "answered")],
            ),
        ],
        "checks": {
            "record_count": 2,
            "commitment_texts": {
                "내일 오전 9시까지 연락드리겠습니다": "active",
                "내일 오후 5시까지 회신드리겠습니다": "active",
            },
            "request_status": {
                "배송 일정 확인": "open",
                "담당자 연결 요청": "answered",
                "환불 절차 문의": "unknown",
            },
            "resolved_updates": {"담당자 연결 요청"},
            "open_request_texts": {"배송 일정 확인"},
            "unknown_texts": {"환불 절차 문의"},
        },
    },
    {
        "name": "새 사람/건",
        "records": [
            record(
                "r3", "call", "2026-12-22T09:10:00", "박서준", "다온테크", "환불",
                "환불 절차 문의",
                [commitment("내일 오전 10시까지 회신드리겠습니다", due_text="내일 오전 10시")],
                [request("환불 절차 문의", "open"), request("교환 요청", "open")],
            ),
        ],
        "checks": {
            "record_count": 1,
            "commitment_texts": {"내일 오전 10시까지 회신드리겠습니다": "active"},
            "request_status": {"환불 절차 문의": "open", "교환 요청": "open"},
            "resolved_updates": set(),
            "open_request_texts": {"환불 절차 문의", "교환 요청"},
            "unknown_texts": set(),
        },
    },
    {
        "name": "같은 사람, 다른 건 분리",
        "records": [
            record(
                "r4", "sms", "2026-12-22T10:00:00", "김하늘", "한빛물류", "환불",
                "환불 절차 문의",
                [], [request("환불 절차 문의", "open")],
            ),
            record(
                "r5", "sms", "2026-12-22T10:10:00", "김하늘", "한빛물류", "배송 일정",
                "배송 일정 확인",
                [], [request("배송 일정 확인", "open")],
            ),
        ],
        "expected_groups": 2,
        "checks": {
            "record_count": 1,
            "commitment_texts": {},
            "request_status": {"환불 절차 문의": "open"},
            "resolved_updates": set(),
            "open_request_texts": {"환불 절차 문의"},
            "unknown_texts": set(),
        },
    },
    {
        "name": "건/프로젝트 중심 + a→b 연락 정보",
        "records": [
            record(
                "r8", "sms", "2026-12-23T09:00:00", "김테스트", "테스트물류", "프로젝트 A",
                "a와 확인: 견적 일정",
                [],
                [{"text": "견적서 일정 확인 요청", "status": "open", "from": "김테스트", "to": "테스트물류"}],
                progress=[{"text": "일정 확인 완료", "status": "done"}],
            ),
            record(
                "r9", "email", "2026-12-23T10:00:00", "이테스트", "다른물류", "프로젝트 A",
                "b와 통화: a 확인 후 견적 전달",
                [],
                [{"text": "견적서 전달", "status": "open", "from": "이테스트", "to": "테스트물류"}],
                progress=[{"text": "a 확인 후 전달 준비", "status": "active"}],
            ),
        ],
        "checks": {
            "record_count": 2,
            "commitment_texts": {},
            "request_status": {"견적서 일정 확인 요청": "open", "견적서 전달": "open"},
            "resolved_updates": set(),
            "open_request_texts": {"견적서 일정 확인 요청", "견적서 전달"},
            "unknown_texts": set(),
            "participant_names": {"김테스트", "이테스트"},
            "related_record_ids": {"r9"},
            "progress_texts": {"일정 확인 완료", "a 확인 후 전달 준비"},
            "summary_contains": "프로젝트 A",
        },
    },
    {
        "name": "같은 문구라도 방향이 다르면 분리",
        "records": [
            record(
                "r10", "sms", "2026-12-24T09:00:00", "김테스트", "테스트물류", "프로젝트 B",
                "A에서 B로 요청",
                [],
                [request("견적서 전달 요청", "open", from_="김테스트", to="테스트물류")],
            ),
            record(
                "r11", "sms", "2026-12-24T10:00:00", "이테스트", "다른물류", "프로젝트 B",
                "B에서 A로 요청",
                [],
                [request("견적서 전달 요청", "open", from_="이테스트", to="김테스트")],
            ),
        ],
        "checks": {
            "record_count": 2,
            "commitment_texts": {},
            "request_count": 2,
            "request_pairs": {
                ("견적서 전달 요청", "김테스트", "테스트물류"): "open",
                ("견적서 전달 요청", "이테스트", "김테스트"): "open",
            },
            "resolved_updates": set(),
            "open_request_texts": {"견적서 전달 요청"},
            "unknown_texts": set(),
        },
    },
    {
        "name": "진행 상태 전이와 내 말 포함",
        "records": [
            record(
                "r12", "call", "2026-12-25T09:00:00", "김테스트", "테스트물류", "프로젝트 C",
                "a 진행 상황",
                [],
                [request("a 프로젝트 얼마나 진행됐나요?", "open", from_="김테스트", to="me")],
                progress=[{"text": "a 프로젝트 60% 진행", "status": "active", "who": "me"}],
            ),
            record(
                "r13", "call", "2026-12-25T10:00:00", "이테스트", "다른물류", "프로젝트 C",
                "b 진행 상황",
                [],
                [request("a 프로젝트 많이 진행됐나요?", "open", from_="이테스트", to="me")],
                progress=[{"text": "a 프로젝트 80% 진행", "status": "active", "who": "me"}],
            ),
        ],
        "checks": {
            "record_count": 2,
            "commitment_texts": {},
            "request_count": 2,
            "request_pairs": {
                ("a 프로젝트 얼마나 진행됐나요?", "김테스트", "me"): "open",
                ("a 프로젝트 많이 진행됐나요?", "이테스트", "me"): "open",
            },
            "resolved_updates": set(),
            "open_request_texts": {"a 프로젝트 얼마나 진행됐나요?", "a 프로젝트 많이 진행됐나요?"},
            "unknown_texts": set(),
            "participant_names": {"김테스트", "이테스트"},
            "progress_count": 2,
            "progress_texts": {"a 프로젝트 60% 진행", "a 프로젝트 80% 진행"},
            "latest_progress_text": "a 프로젝트 80% 진행",
            "latest_progress_status": "active",
            "summary_contains": "프로젝트 C",
        },
    },
    {
        "name": "다자/양방향 연락 참조",
        "records": [
            record(
                "r14", "sms", "2026-12-26T09:00:00", "김테스트", "테스트물류", "프로젝트 D",
                "a에서 b로 요청",
                [],
                [request("견적서 전달 요청", "open", from_="김테스트", to="이테스트")],
            ),
            record(
                "r15", "sms", "2026-12-26T10:00:00", "이테스트", "다른물류", "프로젝트 D",
                "b에서 a로 요청",
                [],
                [request("견적서 전달 요청", "open", from_="이테스트", to="김테스트")],
            ),
            record(
                "r16", "email", "2026-12-26T11:00:00", "박서준", "다온테크", "프로젝트 D",
                "c 추가",
                [],
                [request("추가 자료 요청", "open", from_="박서준", to="김테스트")],
                progress=[{"text": "c 자료 확인", "status": "active"}],
            ),
        ],
        "checks": {
            "record_count": 3,
            "commitment_texts": {},
            "request_count": 3,
            "request_pairs": {
                ("견적서 전달 요청", "김테스트", "이테스트"): "open",
                ("견적서 전달 요청", "이테스트", "김테스트"): "open",
                ("추가 자료 요청", "박서준", "김테스트"): "open",
            },
            "resolved_updates": set(),
            "open_request_texts": {"견적서 전달 요청", "추가 자료 요청"},
            "unknown_texts": set(),
            "participant_names": {"김테스트", "이테스트", "박서준"},
            "related_record_ids": {"r15", "r16"},
            "progress_texts": {"c 자료 확인"},
            "summary_contains": "프로젝트 D",
        },
    },
    {
        "name": "질문/약속 경계와 검토 플래그",
        "records": [
            record(
                "r17", "email", "2026-12-27T09:00:00", "김테스트", "테스트물류", "프로젝트 E",
                "질문/약속 구분",
                [commitment("변경 가능한가요?", who="me", from_="김테스트", to="me")],
                [],
            ),
            record(
                "r18", "email", "2026-12-27T10:00:00", "김테스트", "테스트물류", "프로젝트 E",
                "질문은 요청",
                [],
                [request("변경 가능한가요?", "open", from_="김테스트", to="me")],
            ),
        ],
        "checks": {
            "record_count": 2,
            "commitment_count": 1,
            "request_count": 1,
            "commitment_texts": {"변경 가능한가요?": "active"},
            "request_status": {"변경 가능한가요?": "open"},
            "needs_review_commitments": {"변경 가능한가요?"},
            "resolved_updates": set(),
            "open_request_texts": {"변경 가능한가요?"},
            "unknown_texts": set(),
        },
    },
    {
        "name": "기록 0건",
        "records": [],
        "expected_groups": 0,
        "checks": {},
    },
    {
        "name": "기록 1건",
        "records": [
            record(
                "r19", "sms", "2026-12-28T09:00:00", "김테스트", "테스트물류", "경계 F",
                "한 건",
                [commitment("내일 회신", who="me")],
                [request("일정 확인", "open")],
                progress=[{"text": "일정 확인 완료", "status": "done"}],
            ),
        ],
        "checks": {
            "record_count": 1,
            "commitment_count": 1,
            "request_count": 1,
            "progress_count": 1,
            "commitment_texts": {"내일 회신": "active"},
            "request_status": {"일정 확인": "open"},
            "latest_progress_text": "일정 확인 완료",
            "latest_progress_status": "done",
            "summary_contains": "경계 F",
        },
    },
    {
        "name": "시간 순서와 중복 항목",
        "records": [
            record(
                "r20", "sms", "2026-12-28T12:00:00", "김테스트", "테스트물류", "경계 G",
                "나중 기록",
                [],
                [request("중복 요청"), request("중복 요청")],
            ),
            record(
                "r21", "sms", "2026-12-28T08:00:00", "김테스트", "테스트물류", "경계 G",
                "이전 기록",
                [],
                [request("이전 요청")],
            ),
        ],
        "checks": {
            "record_count": 2,
            "record_order": ["r21", "r20"],
            "commitment_count": 0,
            "request_count": 2,
            "request_status": {"중복 요청": "open", "이전 요청": "open"},
            "resolved_updates": set(),
            "open_request_texts": {"중복 요청", "이전 요청"},
            "unknown_texts": set(),
        },
    },
    {
        "name": "빈/null/누락 필드",
        "records": [
            record(
                "r22", "email", "2026-12-28T14:00:00", "이테스트", "다른물류", "경계 H",
                None, [], [], progress=None,
            ),
        ],
        "checks": {
            "record_count": 1,
            "commitment_count": 0,
            "request_count": 0,
            "progress_count": 0,
            "purpose_is_none": True,
            "summary_contains": "경계 H",
        },
    },
    {
        "name": "상태 충돌/모호 (unknown/변경)",
        "records": [
            record(
                "r23", "sms", "2026-12-29T09:00:00", "김하늘", "한빛물류", "배송 일정",
                "배송 일정 재확인",
                [commitment("내일 회신", status="active")],
                [request("배송 일정 확인", status="open")],
            ),
            record(
                "r24", "sms", "2026-12-29T10:00:00", "김하늘", "한빛물류", "배송 일정",
                "배송 일정 재확인",
                [commitment("내일 회신", status="unknown")],
                [request("배송 일정 확인", status="unknown")],
            ),
        ],
        "checks": {
            "record_count": 2,
            "commitment_texts": {"내일 회신": "unknown"},
            "request_status": {"배송 일정 확인": "unknown"},
            "resolved_updates": set(),
            "open_request_texts": set(),
            "unknown_texts": {"배송 일정 확인"},
        },
    },
    ]

def validate_basic(context):
    errors = []
    required = [
        "schema_version", "counterpart", "participants", "case", "records",
        "commitments", "requests", "decisions", "cautions", "unresolved", "updates",
        "progress", "summary", "related_context", "open_items", "unknown", "evidence",
    ]
    for key in required:
        if key not in context:
            errors.append(f"missing {key}")
    if errors:
        return errors
    if context["schema_version"] != "0.2":
        errors.append("schema_version")
    if not isinstance(context["records"], list) or not context["records"]:
        errors.append("records")
    if not isinstance(context["commitments"], list):
        errors.append("commitments")
    if not isinstance(context["requests"], list):
        errors.append("requests")
    if not isinstance(context["participants"], list):
        errors.append("participants")
    if not isinstance(context["progress"], list):
        errors.append("progress")
    if not isinstance(context["summary"], dict):
        errors.append("summary")
    if not isinstance(context["related_context"], list):
        errors.append("related_context")
    for key in ("decisions", "cautions", "unresolved", "updates", "open_items", "unknown", "evidence"):
        if not isinstance(context[key], list):
            errors.append(key)
    return errors


def run_fixture(fixture):
    contexts = build_all(fixture["records"])
    errors = []

    if "expected_groups" in fixture:
        if len(contexts) != fixture["expected_groups"]:
            errors.append(f"groups {len(contexts)} != {fixture['expected_groups']}")
        return errors

    if len(contexts) != 1:
        errors.append(f"contexts {len(contexts)} != 1")
        return errors

    context = contexts[0]
    errors.extend(validate_basic(context))
    errors.extend(f"schema: {error}" for error in validate_schema(context, SCHEMA))
    errors.extend(f"contract: {error}" for error in validate_contract(context))

    checks = fixture["checks"]
    if len(context["records"]) != checks["record_count"]:
        errors.append(f"record_count {len(context['records'])} != {checks['record_count']}")

    if "record_order" in checks:
        actual_order = [item["id"] for item in context["records"]]
        if actual_order != checks["record_order"]:
            errors.append(f"record order {actual_order} != {checks['record_order']}")

    if "purpose_is_none" in checks:
        actual_purpose = context["records"][0].get("purpose") if context["records"] else "missing"
        expected_none = checks["purpose_is_none"]
        if (actual_purpose is None) != expected_none:
            errors.append(f"first purpose none={actual_purpose is None} != expected {expected_none}")

    actual_commitments = {item["text"]: item["status"] for item in context["commitments"]}
    for text, status in checks.get("commitment_texts", {}).items():
        if actual_commitments.get(text) != status:
            errors.append(f"commitment {text}: {actual_commitments.get(text)} != {status}")

    actual_requests = {item["text"]: item["status"] for item in context["requests"]}
    for text, status in checks.get("request_status", {}).items():
        if actual_requests.get(text) != status:
            errors.append(f"request {text}: {actual_requests.get(text)} != {status}")

    resolved = {update["target"] for update in context["updates"] if update["type"] == "resolved"}
    if not checks.get("resolved_updates", set()).issubset(resolved):
        errors.append(f"resolved missing {checks['resolved_updates'] - resolved}")

    open_requests = {item["text"] for item in context["requests"] if item["status"] == "open"}
    if not checks.get("open_request_texts", set()).issubset(open_requests):
        errors.append(f"open requests missing {checks['open_request_texts'] - open_requests}")

    unknown_texts = set(context["unknown"])
    if not checks.get("unknown_texts", set()).issubset(unknown_texts):
        errors.append(f"unknown missing {checks['unknown_texts'] - unknown_texts}")

    if "participant_names" in checks:
        actual_participants = {item.get("name") for item in context["participants"]}
        if not checks["participant_names"].issubset(actual_participants):
            errors.append(f"participants missing {checks['participant_names'] - actual_participants}")

    if "related_record_ids" in checks:
        actual_related = {item.get("record_id") for item in context["related_context"]}
        if not checks["related_record_ids"].issubset(actual_related):
            errors.append(f"related missing {checks['related_record_ids'] - actual_related}")

    if "progress_texts" in checks:
        actual_progress = {item.get("text") for item in context["progress"]}
        if not checks["progress_texts"].issubset(actual_progress):
            errors.append(f"progress missing {checks['progress_texts'] - actual_progress}")

    if "request_count" in checks and len(context["requests"]) != checks["request_count"]:
        errors.append(f"request_count {len(context['requests'])} != {checks['request_count']}")

    if "commitment_count" in checks and len(context["commitments"]) != checks["commitment_count"]:
        errors.append(f"commitment_count {len(context['commitments'])} != {checks['commitment_count']}")

    if "needs_review_commitments" in checks:
        actual_review = {
            item["text"] for item in context["commitments"] if item.get("needs_review")
        }
        if not checks["needs_review_commitments"].issubset(actual_review):
            errors.append(f"needs review missing {checks['needs_review_commitments'] - actual_review}")

    if "request_pairs" in checks:
        actual_pairs = {
            (item.get("text"), item.get("from"), item.get("to")): item.get("status")
            for item in context["requests"]
        }
        for pair, status in checks["request_pairs"].items():
            if actual_pairs.get(pair) != status:
                errors.append(f"request pair {pair}: {actual_pairs.get(pair)} != {status}")

    if "progress_count" in checks and len(context["progress"]) != checks["progress_count"]:
        errors.append(f"progress_count {len(context['progress'])} != {checks['progress_count']}")

    if "latest_progress_text" in checks:
        actual_latest = context["progress"][-1].get("text") if context["progress"] else None
        if actual_latest != checks["latest_progress_text"]:
            errors.append(f"latest progress {actual_latest!r} != {checks['latest_progress_text']!r}")

    if "latest_progress_status" in checks:
        actual_status = context["progress"][-1].get("status") if context["progress"] else None
        if actual_status != checks["latest_progress_status"]:
            errors.append(f"latest progress status {actual_status!r} != {checks['latest_progress_status']!r}")

    if "summary_contains" in checks:
        summary_text = context["summary"].get("text", "")
        if checks["summary_contains"] not in summary_text:
            errors.append(f"summary missing {checks['summary_contains']!r}")

    return errors


def main():
    failures = 0
    print("fixture | result | failures")
    print("--- | --- | ---")
    for fixture in FIXTURES:
        errors = run_fixture(fixture)
        status = "PASS" if not errors else "FAIL"
        if errors:
            failures += 1
        print(f"{fixture['name']} | {status} | {len(errors)}")
        for error in errors:
            print(f"  - {error}")
    if not _self_test():
        failures += 1
    print(f"\n{len(FIXTURES) - failures}/{len(FIXTURES)} fixtures passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
