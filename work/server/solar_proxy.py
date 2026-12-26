#!/usr/bin/env python3
"""Small Solar extraction proxy for the context-card prototype.

Serves work/app and exposes POST /api/extract. The app keeps all deterministic
normalization, validation and merge rules; this service only calls Solar and
returns the structured extraction.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

APP_DIR = Path(__file__).resolve().parents[1] / "app"
DEFAULT_BASE_URL = "https://api.upstage.ai/v1"
DEFAULT_MODEL = "solar-pro-4"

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


def extract_with_solar(text: str, kind: str, at: str) -> dict:
    api_key = os.environ.get("UPSTAGE_API_KEY") or os.environ.get("SOLAR_API_KEY")
    if not api_key:
        raise RuntimeError("UPSTAGE_API_KEY 환경변수가 없어요.")
    base_url = os.environ.get("SOLAR_BASE_URL", DEFAULT_BASE_URL).rstrip("/")
    if base_url.endswith("/chat/completions"):
        url = base_url
    else:
        url = base_url + "/chat/completions"
    model = os.environ.get("SOLAR_MODEL", DEFAULT_MODEL)

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": USER_PROMPT.format(kind=kind, at=at, text=text),
            },
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "contact_extraction",
                "strict": True,
                "schema": SCHEMA,
            },
        },
        "temperature": 0,
    }
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:1000]
        raise RuntimeError(f"Solar API HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Solar API 연결 실패: {exc.reason}") from exc

    choices = body.get("choices") or []
    if not choices:
        raise RuntimeError("Solar 응답에 선택지가 없어요.")
    message = choices[0].get("message") or {}
    content = message.get("content")
    finish_reason = choices[0].get("finish_reason")
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("Solar 응답이 비어 있어요.")
    if finish_reason and finish_reason != "stop":
        raise RuntimeError(f"Solar 생성이 중단됐어요: {finish_reason}")
    try:
        data = json.loads(content)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Solar 응답을 JSON으로 해석하지 못했어요: {exc}") from exc
    return {
        "data": validate_extraction(data),
        "model": model,
        "finish_reason": finish_reason,
        "usage": body.get("usage"),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "SolarExtractionProxy/1.0"

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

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
        if path != "/api/extract":
            self._send_json(404, {"ok": False, "error": "없는 API 경로예요."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 1_000_000:
                raise ValueError("요청 본문이 비어 있거나 너무 커요.")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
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

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


def main() -> None:
    global APP_DIR
    parser = argparse.ArgumentParser(description="Solar extraction proxy")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--app-dir", default=str(APP_DIR))
    args = parser.parse_args()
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