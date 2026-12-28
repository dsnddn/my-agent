# 통화·메시지가 끝난 뒤 상대별 맥락 카드 정리

통화·문자·메일이 끝나면 AI(Solar)가 상대별 약속, 요청, 기한을 정리해 맥락 카드로 보여 주는 앱입니다. 업무 폴더의 문서도 읽어 할 일의 진행 상황을 카드에 붙입니다.

- **쓰는 사람:** 여러 상대와 업무 연락을 주고받는 사람. 지금은 만든 사람 한 명이 씁니다.
- **최종 앱:** [work/app/demo.html](work/app/demo.html). AI 정리는 아래 서버를 켰을 때만 됩니다.
- **자료:** 연락, 이름, 회사, 번호, 업무 문서는 모두 가상입니다.

## 실행 방법

Python 3이 필요합니다(3.12에서 확인). 서버에 따로 설치할 패키지는 없습니다.

1. Upstage API 키를 환경 변수 `UPSTAGE_API_KEY`에 넣습니다. 키는 이 저장소에 넣지 않습니다.
2. 저장소 맨 위 폴더에서 서버를 켭니다.

   ```
   python work/server/solar_proxy.py
   ```

3. 브라우저에서 http://127.0.0.1:8765/demo.html 을 엽니다. 서버가 켜질 때 출력하는 `mvp.html` 주소는 이전 판입니다.

## 폴더 구성

| 위치 | 내용 |
|---|---|
| `topic.html` | 과제 주제와 범위 |
| `index.html` | 진행 현황판 |
| `work/app/` | 앱 화면 |
| `work/server/` | 서버, AI 지시문, 결과를 다시 검사하는 코드, 단위 시험 |
| `work/folder/` | 시연용 업무 문서(가상) |
| `eval/` | 평가에 쓴 가상 연락과 채점표 |
| `work/evaluation/` | 평가 실행 코드와 초기 평가 기록 |
| `talk/` | 발표 화면 |

## 발표 화면

1. [과제 소개](talk/intro.html)
2. [사용 과정에서 바꾼 곳](talk/change.html)
3. [평가와 개선](talk/eval.html)
4. [로드맵](talk/roadmap.html)

## 아직

- 효과(시간 단축)를 직접 잰 결과
- 만든 사람이 아닌 사람의 채점
- 실제 연락 기록과 휴대폰 자동 연동

## 이전 판

`work/app/mvp.html`, `work/app/index.html`, `work/app/input-2.html`, `context-card-demo.html`, `context-card-demo-presentation.html`, `deck.html`, `handoff.md`, `handoff.html`은 만드는 과정의 기록으로 남겼습니다. 최종 앱이 아닙니다.
