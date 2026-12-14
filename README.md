# AI 기반 영어 문법 오개념 분석 및 학습 재참여 지원 — 1차 스프린트 MVP

인사이트팀 구현 전 설계안(2026.12.07)의 **1차 스프린트 범위만** 구현한 로컬 시연용 웹 서비스입니다.
반복해서 틀리는 문법 개념을 찾아(F1) 검수 자료에 근거한 해설을 주고(F2), 같은 개념의 다른 문장으로 다시 확인하고(F3), 고정 일정으로 짧게 복습하게(F4) 합니다.

## 실행

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # OPENAI_API_KEY 입력 (없어도 실행됨)
uvicorn app.main:app --reload
```

브라우저에서 http://127.0.0.1:8000 을 열고 학습자 ID와 수준(초급/중급)을 입력하면 바로 시작합니다. 로그인은 없습니다.

- **API 키가 없을 때**: 채점·태그 분석·동형 문항·복습은 모두 동작하고, 해설만 “AI 해설 미연결” 오류 상태와 관련 검수 자료 목록을 보여 줍니다. 검색은 로컬 n-gram 임베딩으로 대신합니다.
- **API 키가 있을 때**: 해설은 OpenAI `gpt-5-mini`로 만들고, 검색은 `text-embedding-3-small` 임베딩과 FAISS로 합니다(`EMBEDDING_BACKEND=local`로 바꿀 수 있음).
- **시연 날짜**: 상단의 “시연 날짜”를 +1일, +3일, +7일로 바꾸면 그 시각을 기준으로 기록하고 복습 기한을 판정합니다. D4 시연용입니다.

테스트: `pytest -q` (설계안의 D1~D4 시나리오와 API 예외 처리를 확인하며, 가짜 LLM을 써서 키가 필요 없습니다)

## 구성

| 설계 ID | 기능 | 위치 |
|---|---|---|
| C1/F1 | 채점, 선택지별 태그 누적, 서로 다른 문항에서 같은 태그 오답 2회 → 반복 후보 → 확인 질문으로 유지/해제 | `app/learning.py` `record_attempt` |
| C2/F2 | 검수 자료 FAISS 검색 → GPT-5 mini 수준별 해설 → ①출처 ID ②인용문 원문 일치 ③LLM 의미 판정 → 실패 시 `needs_review` | `app/retrieval.py`, `app/rag.py` |
| C3/F3 | 검수 동형 문항 조회(정답 정보 제외), 서버 채점, 평가 문항 누출 방지 | `app/learning.py` `next_questions` |
| C4/F4 | 오답 후 당일 복습, 성공 시 1·2·4일 간격(정상 진행 0·1·3·7일), 실패 시 당일 재등록, 하루 최대 3문제, 문항 부족 시 연습 문항 재사용(평가 집계 제외) | `app/learning.py` `due_reviews` |
| 공통 | 실행 기록, 응답 지연, 토큰·비용 집계(`run_logs`), 해설 캐시(문항/선택/수준/자료 버전/모델) | `app/rag.py`, `GET /stats` |
| 화면 | 학습(사전 진단·동형 연습·사후 평가·확인 질문), 설명(출처·보류 상태·직접 질문), 복습·기록 | `static/` (HTML/CSS/JavaScript) |

정답·태그·일정은 서버 코드와 SQLite가 결정합니다. LLM은 근거 기반 해설 생성과 의미 판정에만 쓰며, 자율 에이전트 없이 규칙 기반으로 호출합니다.

## API

| 메서드 | 경로 | 입력 | 출력 / 예외 |
|---|---|---|---|
| POST | `/users` | `user_id`, `level`(beginner/intermediate) | 등록·수준 변경 |
| POST | `/attempts` | `user_id`, `question_id`, `choice_id`, `attempt_id`, `purpose`, `elapsed_ms`, `now`(선택) | 정오답, 태그, 반복 후보, 확인 질문 가능 여부, 복습 일정. 잘못된 ID 404/422, 같은 `attempt_id` 재전송은 기존 결과 반환, DB 오류 롤백 |
| POST | `/ask` | `user_id`, `attempt_id` 또는 `question`, `level`, `mode`(rag/no_rag) | `status`(ok/needs_review/error), 해설, 예문, 출처 인용, 검색 근거·점수, 지연·비용 |
| GET | `/questions` | `user_id`, `purpose`, `tag` | 아직 풀지 않은 검수 문항(정답 제외). 없으면 `available=false` |
| GET | `/reviews` | `user_id`, `now`(선택) | 기한 도래 문항 최대 3개, 예정 일정. 없으면 안내 메시지 |
| GET | `/users/{id}/summary` | | 개념별 상태, 사전·사후 정답, 복습 단계, 최근 기록 |
| GET | `/users/{id}/dashboard` | `now`(선택) | 복습·기록 화면 통계: 총 풀이 수·정답률, 평균 풀이 시간, 취약 개념·반복 오답 횟수, 개념별 사전·사후 정답률, 오늘의 복습 완료율·남은 문항 |
| GET | `/users/{id}/assessment` | `purpose`(pre/post) | 평가 완료 화면: 점수·정답 수, 사전·사후 정답률, 개선 정도(%p), 개념별 변화, 남은 취약 개념 |
| GET | `/health`, `/stats` | | 모델·임베딩·자료 버전 / 상태별 건수·평균 지연·비용 |

`purpose` 값: `pre`(사전 평가), `post`(사후 평가), `confirm`(확인 질문), `practice`(동형 연습), `review`(복습).

## 콘텐츠 (초안, 팀 검수 필요)

- `app/content/tags.json`: 태그 4개 (T01 특정 과거 시점 vs 현재완료, T02 since/for, T03 3인칭 단수 수일치, T04 조동사 뒤 동사원형)
- `app/content/questions.json`: 태그당 사전 2, 사후 2, 확인 1, 지연 복습 1 = **평가용 24문항**, 그리고 동형 연습용으로 태그당 2문항(**8문항**)을 더했습니다. 모든 오답 선택지에 태그가 1개씩 붙어 있고, 서버 시작 시 이 규칙을 검사합니다.
- `app/content/grammar_docs.json`: 태그당 3개, 총 12개의 검수 문법 자료 초안입니다(`version: draft-0.1`). 해설은 이 문장을 그대로 인용해야만 확정됩니다. 자료를 고치면 `version`을 올려 캐시를 무효화하세요.

설계안대로 2인 독립 태깅과 불일치 조정을 거친 뒤 문항 DB를 고정해 주세요.

## 평가 보조

`python -m scripts.eval_m2 --cases 20` (API 키 필요): 같은 문항·오답·수준·모델로 RAG 사용과 미사용 해설을 만들어, 방식을 가린 채점용 CSV(`eval_out/m2_blind.csv`)와 매핑 파일을 만듭니다. M2 정확성·연관성(각 0~2점)과 출처(0~2점, 별도)를 채점하는 데 씁니다.

## 1차 범위 밖 (2차 설계만)

ML 복습 시점·접속 예측(`/predict`), 생성형 AI 문항 자동 생성, 수준·관심사 개인화, 회화·음성, 맞춤 알림, 구독·할인·일시정지는 구현하지 않았습니다. 1차 기록(`attempts`, `reviews`)은 2차 학습 데이터로 쓸 수 있게 시각·풀이 시간·정오답·단계를 모두 저장합니다.

## 알아 둘 점

- 비용 단가(`PRICE_*`)는 기본값이며, 실제 사용 전 OpenAI 가격표로 확인하고 `PRICE_BASIS_DATE`에 기준일을 적어 주세요.
- 검색 점수 기준(`MIN_SCORE_OPENAI=0.30`, `MIN_SCORE_LOCAL=0.13`)은 초기값입니다. 평가셋으로 조정해 주세요.
- 자동 검증은 정확성을 보장하지 않습니다. 근거 없는 질의 테스트와 사람 검수를 함께 하세요.
