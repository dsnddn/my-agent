const EXTRACTION_ENDPOINT = "/api/extract";
const EXTRACTION_CATEGORIES = new Set(["주문", "배송", "환불", "불만", "상품", "해당없음", "기타"]);
const EXTRACTION_URGENCIES = new Set(["긴급", "보통", "낮음"]);
const EXTRACTION_DEPARTMENTS = new Set(["재무팀", "물류팀", "고객지원팀", "상품팀", "해당없음"]);

function cleanText(value) {
  return typeof value === "string" ? value.trim() : "";
}

function optionalText(value) {
  return value === null || value === undefined ? "" : cleanText(String(value));
}

function assertExtraction(data) {
  if (!data || typeof data !== "object") throw new Error("Solar 응답 형식이 아니에요.");
  for (const key of ["category", "urgency", "dept", "name", "company", "case", "purpose", "requests", "commitments", "unanswered", "progress", "ambiguity"]) {
    if (!(key in data)) throw new Error(`Solar 응답에 ${key}가 없어요.`);
  }
  if (!EXTRACTION_CATEGORIES.has(data.category)) throw new Error("Solar 분류 값이 허용 목록이 아니에요.");
  if (!EXTRACTION_URGENCIES.has(data.urgency)) throw new Error("Solar 긴급도 값이 허용 목록이 아니에요.");
  if (!EXTRACTION_DEPARTMENTS.has(data.dept)) throw new Error("Solar 담당 값이 허용 목록이 아니에요.");
  if (!Array.isArray(data.requests) || !Array.isArray(data.commitments)) throw new Error("Solar 요청/약속 배열이 아니에요.");
  return data;
}

function buildSolarRecord(data, kind, at, meta) {
  assertExtraction(data);
  const requests = data.requests
    .map((item) => cleanText(item && item.text))
    .filter(Boolean);
  const commitments = data.commitments
    .map((item) => {
      const text = cleanText(item && item.text);
      if (!text) return "";
      return item.optional && !/^\[(선택|추천)\]/.test(text) ? `[선택] ${text}` : text;
    })
    .filter(Boolean);
  const unanswered = optionalText(data.unanswered) || (requests.length ? requests.join(" / ") : "");
  const progress = cleanText(data.progress) || (requests.length ? "회신 대기" : "기록 없음");
  const ambiguity = optionalText(data.ambiguity);

  return {
    id: 0,
    kind: "contact",
    channel: kind === "문자" ? "문자" : "메일",
    at,
    name: optionalText(data.name) || "보낸사람 미확인",
    company: optionalText(data.company),
    case: optionalText(data.case),
    purpose: cleanText(data.purpose),
    commitments,
    requests,
    unanswered,
    progress,
    reviewed: false,
    mailMeta: {
      category: data.category,
      urgency: data.urgency,
      dept: data.dept,
    },
    sourceType: "텍스트",
    llm: {
      provider: "solar",
      model: meta.model || "",
      promptVersion: "1",
      finishReason: meta.finish_reason || "",
      usage: meta.usage || null,
      ambiguity,
      raw: data,
    },
  };
}

async function extractWithSolar(text, kind, at) {
  let response;
  try {
    response = await fetch(EXTRACTION_ENDPOINT, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, kind, at }),
    });
  } catch (error) {
    throw new Error("추출 서버에 연결하지 못했어요. 로컬 서버를 켜 주세요.");
  }
  let payload;
  try {
    payload = await response.json();
  } catch (error) {
    throw new Error("추출 서버 응답을 해석하지 못했어요.");
  }
  if (!response.ok || !payload.ok) {
    throw new Error((payload && payload.error) || `Solar 추출 실패 (${response.status})`);
  }
  return buildSolarRecord(payload.data, kind, at, payload);
}