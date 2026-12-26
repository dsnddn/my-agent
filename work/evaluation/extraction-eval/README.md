# 원문 추출·정규화 평가 (파일럿)

이 폴더는 `work/app/mvp.html`의 실제 원문 파서(`parseText`/`parseEmail`/`parseSMS`)와 정규화 헬퍼(`resolveDue`, `normText`, `normPhone`, `normEmail`, `normDomain`)를 실행해, 라벨된 원문 세트로 추출 품질과 정규화 커버리지를 확인하는 파일럿 평가예요. 앱 코드는 수정하지 않아요.

## 구성

| 파일 | 역할 |
| --- | --- |
| `dataset.json` | 원문 추출 24건(튜닝 12/홀드아웃 12), 날짜 정규화 20건, 연락처 정규화 12건 |
| `run_eval.py` | 앱 HTML에서 파서 코드를 추출해 quickjs로 실행하고 지표를 계산 |
| `results.json` | 최근 실행의 케이스별/지표별 결과 |
| `report.md` | 결과 요약과 원인/권장 수정 |

## 실행

```bash
cd my-agent
.venv-eval/Scripts/python work/evaluation/extraction-eval/run_eval.py
```

`quickjs`는 평가용 로컬 가상환경 `.venv-eval`에 있어요. 앱에는 의존성을 추가하지 않았어요.

## 평가 방식

- 원문 추출: `parseText`에 원문을 넣고 `mailMeta.category`, `mailMeta.urgency`, `mailMeta.dept`, `name`, `requests`를 기대값과 비교해요. 요청은 문장 단위로 비교하되, 실제 문장이 기대 문장보다 25% 이상 더 많은 내용을 포함하면 엄격한 정탐으로 세지 않아요. 이렇게 해야 제목 줄이 본문 첫 문장과 합쳐져 배경 설명이 요청에 섞여 들어오는 경우를 잡아낼 수 있어요.
- 날짜: `resolveDue(텍스트, 기준일)`의 반환값을 기대 날짜와 비교해요. 기준일은 2026-12-24 목요일이에요.
- 연락처 정규화: `normText`/`normPhone`/`normEmail`/`normDomain`의 반환값을 기대값과 비교해요.
- 커버리지: 원문 입력에서 `company`가 채워지는지, `commitments`가 기본값인지, 기대 기한이 실제로 해석되는지 따로 세요.

## 한계

- 24건은 합성 표본이고 특정 도메인(문구/배송/환불/예약)에 몰려 있어요. 서비스 품질의 최종 증거가 아니라 회귀/원인 파악용 파일럿이에요.
- 요청은 자동 문장 매칭이라 사람의 의미 판단과 다를 수 있어요. 특히 긴 문장과 다중 의도는 오차가 날 수 있어요.
- 사람 블라인드 리뷰와 실제 사용자 라벨은 아직 없어요.
- 이 평가는 원문 파싱과 정규화만 봐요. 기록 병합, 카드 합성, 저장/UI, 연락처 매칭은 포함하지 않아요.