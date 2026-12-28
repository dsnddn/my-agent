#!/usr/bin/env python3
"""Small Solar extraction proxy for the context-card prototype.

Serves work/app and exposes POST /api/extract. The app keeps all deterministic
normalization, validation and merge rules; this service only calls Solar and
returns the structured extraction.
"""

from __future__ import annotations

import argparse
import copy
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import card_cleanup
import card_engine
import card_trace
import work_folder
import work_memo

APP_DIR = Path(__file__).resolve().parents[1] / "app"
FOLDER_DIR = Path(__file__).resolve().parents[1] / "folder"
DEFAULT_BASE_URL = "https://api.upstage.ai/v1"
DEFAULT_MODEL = "solar-pro-4"


def _load_contacts():
    path = Path(__file__).resolve().parents[2] / "eval" / "contacts.csv"
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))

CATEGORIES = ["주문", "배송", "환불", "불만", "상품", "해당없음", "기타"]
URGENCIES = ["긴급", "보통", "낮음"]
DEPARTMENTS = ["재무팀", "물류팀", "고객지원팀", "상품팀", "해당없음"]

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "category",
        "urgency",
        "dept",
        "name",
        "company",
        "case",
        "purpose",
        "requests",
        "commitments",
        "unanswered",
        "progress",
        "ambiguity",
    ],
    "properties": {
        "category": {"type": "string", "enum": CATEGORIES},
        "urgency": {"type": "string", "enum": URGENCIES},
        "dept": {"type": "string", "enum": DEPARTMENTS},
        "name": {"type": ["string", "null"]},
        "company": {"type": ["string", "null"]},
        "case": {"type": ["string", "null"]},
        "purpose": {"type": "string"},
        "requests": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["text", "evidence"],
                "properties": {
                    "text": {"type": "string"},
                    "evidence": {"type": "string"},
                },
            },
        },
        "commitments": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["text", "evidence", "optional"],
                "properties": {
                    "text": {"type": "string"},
                    "evidence": {"type": "string"},
                    "optional": {"type": "boolean"},
                },
            },
        },
        "unanswered": {"type": ["string", "null"]},
        "progress": {"type": "string"},
        "ambiguity": {"type": ["string", "null"]},
    },
}

SYSTEM_PROMPT = """너는 한국어 연락/업무 메모의 구조화 추출기야.
입력의 kind(메일/문자), at(ISO), raw text만 보고 아래 JSON 스키마에 맞춰 답해.
설명, 코드펜스, 인사말 없이 JSON만 출력해.

규칙:
- category/dept/urgency는 스키마의 enum 중 하나만 골라. 확실하지 않으면 기타/해당없음/보통으로 두되 ambiguity에 이유를 적어.
- name/company/case/unanswered/ambiguity는 원문에 없거나 특정할 수 없으면 null.
- purpose는 원문의 짧은 주제, 없으면 빈 문자열.
- requests/commitments는 원문에 있는 내용만 넣어. 각 항목의 evidence는 원문의 정확한 인용(짧게)이야. 원문에 없으면 빈 문자열.
- commitments의 optional은 [선택] 또는 선택/추천 표현일 때만 true.
- 날짜/시간/전화/이메일을 계산하거나 정규화하지 말고, 원문의 표현을 text/evidence에 그대로 담아. 해석은 앱의 규칙 부분이 해.
- 여러 기록을 합치거나 요약하거나 상태를 추측하지 마. 원문에 없는 내용을 만들지 마.
- 확실하지 않으면 ambiguity에 이유를 적고, 값을 추측하지 마.
- 빈 배열/null도 스키마에 맞춰 반드시 포함해서 출력해."""

USER_PROMPT = """kind: {kind}
at: {at}
원문:
{text}"""


def validate_extraction(data: object) -> dict:
    if not isinstance(data, dict):
        raise ValueError("응답이 JSON 객체가 아니에요.")
    required = SCHEMA["required"]
    missing = [key for key in required if key not in data]
    if missing:
        raise ValueError(f"필수 항목 누락: {', '.join(missing)}")
    extra = sorted(set(data) - set(SCHEMA["properties"]))
    if extra:
        raise ValueError(f"허용되지 않은 항목: {', '.join(extra)}")

    if data["category"] not in CATEGORIES:
        raise ValueError("category 값이 enum에 없어요.")
    if data["urgency"] not in URGENCIES:
        raise ValueError("urgency 값이 enum에 없어요.")
    if data["dept"] not in DEPARTMENTS:
        raise ValueError("dept 값이 enum에 없어요.")

    for key in ("name", "company", "case", "unanswered", "ambiguity"):
        if data[key] is not None and not isinstance(data[key], str):
            raise ValueError(f"{key}는 문자열 또는 null이어야 해요.")
    for key in ("purpose", "progress"):
        if not isinstance(data[key], str):
            raise ValueError(f"{key}는 문자열이어야 해요.")

    for key in ("requests", "commitments"):
        if not isinstance(data[key], list):
            raise ValueError(f"{key}는 배열이어야 해요.")
        for index, item in enumerate(data[key]):
            if not isinstance(item, dict):
                raise ValueError(f"{key}[{index}]가 객체가 아니에요.")
            if set(item) != ({"text", "evidence"} if key == "requests" else {"text", "evidence", "optional"}):
                raise ValueError(f"{key}[{index}]의 항목이 스키마와 달라요.")
            if not isinstance(item["text"], str) or not isinstance(item["evidence"], str):
                raise ValueError(f"{key}[{index}]의 text/evidence는 문자열이어야 해요.")
            if key == "commitments" and not isinstance(item["optional"], bool):
                raise ValueError(f"commitments[{index}].optional은 불리언이어야 해요.")
    return data


def load_api_key():
    key = (os.environ.get("UPSTAGE_API_KEY") or os.environ.get("SOLAR_API_KEY") or "").strip()
    if key:
        return key
    try:
        return (Path.home() / "upstage-key.txt").read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeError):
        return ""


class SolarError(Exception):
    pass


class SolarFormatError(SolarError):
    """Solar가 답했지만 JSON으로 읽을 수 없음."""


def call_solar(system, user, schema, name):
    """JSON으로 읽지 못한 답이면 한 번만 다시 부른다. 그래도 안 되면 오류로 알린다."""
    try:
        return _call_solar_once(system, user, schema, name)
    except SolarFormatError:
        return _call_solar_once(system, user, schema, name)


def stream_solar(system, user, schema, name, on_text):
    """답이 쓰이는 대로 on_text(글자)를 부른다. 이어 받기가 안 되면 on_text(None)으로 비우고 한 번에 받는다."""
    try:
        return _call_solar_once(system, user, schema, name, on_text)
    except SolarError:
        on_text(None)
        return call_solar(system, user, schema, name)


def _read_stream(response, on_text):
    """이어서 오는 조각을 모아 한 번에 받은 답과 같은 모양의 JSON 글자로 돌려준다."""
    parts, usage, finish = [], {}, None
    for raw in response:
        line = raw.decode("utf-8").strip()
        if not line.startswith("data:") or line[5:].strip() == "[DONE]":
            continue
        try:
            chunk = json.loads(line[5:])
        except json.JSONDecodeError:
            continue
        usage = chunk.get("usage") or usage
        for choice in (chunk.get("choices") or [])[:1]:
            finish = choice.get("finish_reason") or finish
            text = (choice.get("delta") or {}).get("content")
            if text:
                parts.append(text)
                on_text(text)
    return json.dumps({"choices": [{"message": {"content": "".join(parts)}, "finish_reason": finish}], "usage": usage})


def _call_solar_once(system, user, schema, name, on_text=None):
    api_key = load_api_key()
    if not api_key:
        raise SolarError("API 키를 찾지 못했어요. UPSTAGE_API_KEY, SOLAR_API_KEY, 또는 사용자 홈의 upstage-key.txt를 확인해 주세요.")
    base_url = os.environ.get("SOLAR_BASE_URL", DEFAULT_BASE_URL).rstrip("/")
    url = base_url + "/chat/completions"
    model = os.environ.get("SOLAR_MODEL", DEFAULT_MODEL)
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": name, "strict": True, "schema": schema},
        },
        "temperature": 0,
    }
    if on_text:
        payload["stream"] = True
        payload["stream_options"] = {"include_usage": True}
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            streamed = on_text and "event-stream" in (response.headers.get("Content-Type") or "")
            body = _read_stream(response, on_text) if streamed else response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        status = exc.code
        if status == 401:
            raise SolarError("키가 올바르지 않아요. API 키를 확인해 주세요.") from None
        if status == 403:
            raise SolarError("크레딧·결제 수단 또는 모델 이용 약관을 확인해 주세요.") from None
        if status == 429:
            raise SolarError("요청이 많거나 한도를 초과했어요. 잠시 후 다시 시도해 주세요.") from None
        raise SolarError(f"Solar 요청이 실패했어요. (HTTP {status})") from None
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", None)
        if isinstance(reason, TimeoutError) or "timed out" in str(reason).lower():
            raise SolarError("Solar 요청이 시간 초과했어요.") from None
        raise SolarError("Solar 서버에 연결하지 못했습니다.") from None
    except TimeoutError:
        raise SolarError("Solar 요청이 시간 초과했어요.") from None
    try:
        outer = json.loads(body)
    except json.JSONDecodeError:
        raise SolarError("Solar 응답을 JSON으로 읽지 못했습니다.") from None
    choices = outer.get("choices") or []
    if not choices:
        raise SolarError("Solar 응답에 선택지가 없어요.")
    first = choices[0] or {}
    message = first.get("message") or {}
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        raise SolarError("Solar 응답에 내용이 없어요.")
    try:
        answer = json.loads(content)
    except json.JSONDecodeError:
        if first.get("finish_reason") == "length":
            raise SolarFormatError("Solar 답이 길어 중간에 끊겼습니다.") from None
        raise SolarFormatError("Solar 응답을 JSON으로 읽지 못했습니다.") from None
    usage = outer.get("usage") or {}
    tokens = usage.get("total_tokens")
    if not isinstance(tokens, int):
        prompt_tokens = usage.get("prompt_tokens")
        completion_tokens = usage.get("completion_tokens")
        if isinstance(prompt_tokens, int) and isinstance(completion_tokens, int):
            tokens = prompt_tokens + completion_tokens
        else:
            tokens = 0
    return answer, model, tokens


def extract_with_solar(text, kind, at):
    system = SYSTEM_PROMPT
    user = USER_PROMPT.format(kind=kind, at=at, text=text)
    answer, model, tokens = call_solar(system, user, SCHEMA, "contact_extraction")
    validate_extraction(answer)
    return {
        "data": answer,
        "model": model,
        "finish_reason": "stop",
        "usage": {"total_tokens": tokens},
    }


def check_solar():
    started = time.monotonic()
    system = "당신은 JSON 응답을 만드는 도우미입니다. 오직 JSON만 출력하세요."
    user = '다음 조건을 만족하는 JSON만 출력하세요. message는 정확히 "확인"이어야 합니다. {"ok": true, "message": "확인"}'
    schema = {
        "type": "object",
        "properties": {
            "ok": {"type": "boolean"},
            "message": {"type": "string"},
        },
        "required": ["ok", "message"],
        "additionalProperties": False,
    }
    try:
        answer, model, tokens = call_solar(system, user, schema, "check")
        elapsed = time.monotonic() - started
        if not isinstance(answer, dict) or answer.get("message") != "확인":
            return False, model, tokens, elapsed, "Solar 응답에 '확인'이 없어요."
        return True, model, tokens, elapsed, None
    except Exception as exc:
        elapsed = time.monotonic() - started
        return False, "", 0, elapsed, str(exc)


class Handler(BaseHTTPRequestHandler):
    server_version = "SolarExtractionProxy/1.0"

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_event(self, payload: dict) -> None:
        """진행 상황을 한 줄에 하나씩 보낸다. 화면을 닫았어도 정리는 끝까지 한다."""
        try:
            self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n")
            self.wfile.flush()
        except OSError:
            pass

    def _serve_file(self, relative: str) -> None:
        relative = relative.lstrip("/") or "mvp.html"
        if relative.endswith("/"):
            relative += "mvp.html"
        target = (APP_DIR / relative).resolve()
        try:
            target.relative_to(APP_DIR.resolve())
        except ValueError:
            self._send_json(403, {"ok": False, "error": "허용되지 않은 경로예요."})
            return
        if not target.is_file():
            self._send_json(404, {"ok": False, "error": "파일을 찾지 못했어요."})
            return
        body = target.read_bytes()
        content_type = "text/html; charset=utf-8"
        if target.suffix == ".js":
            content_type = "text/javascript; charset=utf-8"
        elif target.suffix == ".css":
            content_type = "text/css; charset=utf-8"
        elif target.suffix == ".json":
            content_type = "application/json; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/health":
            self._send_json(200, {"ok": True, "service": "solar-extraction"})
            return
        if path.startswith("/api/"):
            self._send_json(404, {"ok": False, "error": "없는 API 경로예요."})
            return
        self._serve_file(path)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path not in ("/api/extract", "/api/card", "/api/memo", "/api/folder/check", "/api/folder/sync", "/api/folder/open"):
            self._send_json(404, {"ok": False, "error": "없는 API 경로예요."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 1_000_000:
                raise ValueError("요청 본문이 비어 있거나 너무 커요.")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
            return
        if path == "/api/folder/open":
            # 다른 웹페이지가 몰래 파일을 열지 못하도록 이 화면이 보내는 JSON 요청만 받는다.
            if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
                self._send_json(415, {"ok": False, "error": "JSON 요청만 받아요."})
                return
            try:
                work_folder.open_document(FOLDER_DIR, payload.get("name"))
                self._send_json(200, {"ok": True})
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            return
        if path == "/api/folder/check":
            try:
                cards = payload.get("cards") or []
                docs = payload.get("docs") or {}
                if not isinstance(cards, list) or not isinstance(docs, dict):
                    raise ValueError("cards는 배열, docs는 객체여야 해요.")
                result = work_folder.check(cards, docs, _load_contacts(), FOLDER_DIR)
                self._send_json(200, {"ok": True, **result})
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            return
        if path == "/api/folder/sync":
            try:
                cards = payload.get("cards") or []
                docs = payload.get("docs") or {}
                if not isinstance(cards, list) or not isinstance(docs, dict):
                    raise ValueError("cards는 배열, docs는 객체여야 해요.")

                def ask(system, user, schema, name):
                    answer, model, tokens = call_solar(system, user, schema, name)
                    return answer, model, tokens

                result = work_folder.sync(cards, docs, _load_contacts(), ask, FOLDER_DIR)
                self._send_json(200, {"ok": True, **result})
            except Exception as exc:
                self._send_json(502, {"ok": False, "error": str(exc)})
            return
        if path == "/api/extract":
            try:
                text = str(payload.get("text") or "").strip()
                kind = payload.get("kind")
                at = str(payload.get("at") or "")
                if not text:
                    raise ValueError("text가 비어 있어요.")
                if kind not in ("메일", "문자"):
                    raise ValueError("kind는 메일 또는 문자여야 해요.")
                result = extract_with_solar(text, kind, at)
                self._send_json(200, {"ok": True, **result})
            except Exception as exc:
                self._send_json(502, {"ok": False, "error": str(exc)})
            return
        try:
            text = str(payload.get("text") or "").strip()
            cards = payload.get("cards") or []
            if not text:
                raise ValueError("text가 비어 있어요.")
            if not isinstance(cards, list):
                raise ValueError("cards는 배열이어야 해요.")
            state = {"model": "", "tokens": 0, "answer": {}, "seconds": 0}
            url = os.environ.get("SOLAR_BASE_URL", DEFAULT_BASE_URL).rstrip("/") + "/chat/completions"
            live = path == "/api/card" and payload.get("live") is True

            def ask(system, user, schema, name):
                started = time.monotonic()
                if live:
                    before = user.split("[이전 항목]\n", 1)[-1].split("\n\n[달력]", 1)[0]
                    self._send_event({"event": "sent", "url": url, "model": os.environ.get("SOLAR_MODEL", DEFAULT_MODEL), "previous": before.count(" | ") // 3})
                    answer, model, tokens = stream_solar(system, user, schema, name, lambda text: self._send_event({"event": "text", "text": text}))
                else:
                    answer, model, tokens = call_solar(system, user, schema, name)
                state["seconds"] = round(time.monotonic() - started, 1)
                state["answer"] = copy.deepcopy(answer)
                state["model"] = model
                state["tokens"] = tokens
                return answer

            if live:
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
            if path == "/api/card":
                card = card_engine.make_card(text, cards, _load_contacts(), ask)
                card = card_cleanup.tidy(card, text, cards)
                previous = card_engine._select_card(cards, card) if card.get("name") else None
                call = {"url": url, "model": state["model"], "seconds": state["seconds"], "tokens": state["tokens"]}
                result = {
                    "ok": True,
                    "card": card,
                    "trace": card_trace.build(text, state["answer"], card, previous, call),
                    "model": state["model"],
                    "usage": {"total_tokens": state["tokens"]},
                }
                if live:
                    self._send_event({"event": "done", **result})
                else:
                    self._send_json(200, result)
            else:
                result = work_memo.link_memo(text, cards, ask)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "cards": result["cards"],
                        "linked": result["linked"],
                        "unlinked": result["unlinked"],
                        "model": state["model"],
                        "usage": {"total_tokens": state["tokens"]},
                    },
                )
        except Exception as exc:
            if locals().get("live"):
                self._send_event({"event": "done", "ok": False, "error": str(exc)})
            else:
                self._send_json(400, {"ok": False, "error": str(exc)})

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    global APP_DIR
    parser = argparse.ArgumentParser(description="Solar extraction proxy")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--app-dir", default=str(APP_DIR))
    parser.add_argument("--check", action="store_true", help="Solar 연결 확인만 하고 종료")
    args = parser.parse_args()
    if args.check:
        ok, model, tokens, elapsed, error = check_solar()
        result = {
            "ok": ok,
            "model": model,
            "tokens": tokens,
            "elapsed_seconds": round(elapsed, 3),
        }
        if not ok:
            result["error"] = error
        print(json.dumps(result, ensure_ascii=False))
        return
    APP_DIR = Path(args.app_dir).resolve()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Serving {APP_DIR} on http://{args.host}:{args.port}/mvp.html")
    print("Set UPSTAGE_API_KEY before using /api/extract.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()