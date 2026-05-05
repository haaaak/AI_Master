# CommitSense — AI 기반 GitHub PR 코드 리뷰 봇

> 사내 기술 표준 문서를 벡터 DB에 적재하고, GitHub PR이 열리면 RAG + LLM으로 자동 리뷰 코멘트를 달아주는 플랫폼.

---

## 목차

1. [시스템 개요](#1-시스템-개요)
2. [전체 아키텍처](#2-전체-아키텍처)
3. [사전 요구사항](#3-사전-요구사항)
4. [설치](#4-설치)
5. [환경변수 설정](#5-환경변수-설정)
6. [기능별 사용법](#6-기능별-사용법)
   - 6-1. 데이터 적재 (Ingestion)
   - 6-2. Streamlit UI (수동 리뷰)
   - 6-3. Webhook 서버 (자동 리뷰)
7. [사내 지식 데이터 추가 방법](#7-사내-지식-데이터-추가-방법)
8. [프로젝트 구조](#8-프로젝트-구조)
9. [기술 개념 설명](#9-기술-개념-설명)
10. [문제 해결 (Troubleshooting)](#10-문제-해결-troubleshooting)

---

## 1. 시스템 개요

CommitSense는 두 가지 신기술 개념을 결합한 **AI 코드 리뷰 플랫폼**이다.

| 개념 | 설명 |
|---|---|
| **Quality-Aware RAG** | 사내 문서의 `status` 필드(`verified` / `legacy`)로 문서 품질을 구분하여 검색 결과의 신뢰도를 표시 |
| **GraphRAG (Mock)** | 코드 간 의존성(`depends_on`)을 메타데이터로 저장하여, 레거시 모듈 의존성 위험을 자동으로 경고 |

**지원하는 두 가지 사용 모드:**

- **수동 모드**: Streamlit 웹 UI에서 PR URL을 직접 입력해 즉시 리뷰
- **자동 모드**: GitHub Webhook + FastAPI 서버로 PR 생성 시 자동 리뷰

---

## 2. 전체 아키텍처

```
┌─────────────────────────────────────────────────────────────────┐
│                        CommitSense                              │
│                                                                 │
│  [사내 문서 JSON]                                               │
│       │                                                         │
│       ▼                                                         │
│  src/ingestion.py ──→ ChromaDB (./chroma_db)                   │
│       (벡터 DB 적재)    (로컬 영구 저장)                         │
│                                                                 │
│                                                                 │
│  [수동 모드]          [자동 모드]                                │
│  app.py               src/webhook_server.py                     │
│  (Streamlit UI)       (FastAPI + Webhook)                       │
│       │                       │                                 │
│       └──────────┬────────────┘                                 │
│                  ▼                                              │
│         src/github_bot.py                                       │
│         (PR Diff 추출 / 코멘트 등록)                            │
│                  │                                              │
│                  ▼                                              │
│         src/review_agent.py                                     │
│         ChromaDB 유사도 검색 (k=3)                              │
│         + OpenAI GPT 리뷰 생성                                  │
│                  │                                              │
│                  ▼                                              │
│         GitHub PR 코멘트 자동 등록                              │
└─────────────────────────────────────────────────────────────────┘
```

---

## 3. 사전 요구사항

| 항목 | 버전 | 비고 |
|---|---|---|
| Python | 3.10 이상 | `python3 --version` 으로 확인 |
| GitHub 계정 | - | Personal Access Token 발급 필요 |
| OpenAI 계정 | - | API Key 발급 필요 |
| ngrok | 최신 | Webhook 자동 모드 사용 시만 필요 |

---

## 4. 설치

```bash
# 1. 가상환경 생성 및 활성화
python3 -m venv .venv
source .venv/bin/activate       # macOS/Linux
# .venv\Scripts\activate        # Windows

# 2. 의존성 설치
pip install -r requirements.txt
```

> 첫 설치 시 PyTorch, sentence-transformers 등 대용량 패키지가 포함되어 **수 분** 소요될 수 있다.

---

## 5. 환경변수 설정

### 5-1. `.env` 파일 생성

```bash
cp .env.example .env
```

`.env` 파일을 열어 아래 값들을 채운다.

```bash
# GitHub Personal Access Token
GITHUB_ACCESS_TOKEN=ghp_여기에_토큰_입력

# OpenAI API Key
OPENAI_API_KEY=sk-여기에_키_입력

# 사용할 GPT 모델 (기본값: gpt-4o-mini)
OPENAI_MODEL=gpt-4o-mini

# Webhook 서명 검증용 시크릿 (Webhook 서버 사용 시 필수)
GITHUB_WEBHOOK_SECRET=여기에_시크릿_입력
```

### 5-2. GitHub Personal Access Token 발급

1. GitHub 로그인 → 우측 상단 프로필 → **Settings**
2. 좌측 최하단 **Developer settings** 클릭
3. **Personal access tokens** → **Tokens (classic)** → **Generate new token (classic)**
4. 설정값 입력:
   - **Note**: `CommitSense`
   - **Expiration**: 원하는 기간
   - **Scopes**: `repo` 전체 체크 ✅ (PR 읽기 + 코멘트 쓰기 권한)
5. **Generate token** → 생성된 `ghp_...` 값을 `.env`의 `GITHUB_ACCESS_TOKEN`에 입력

### 5-3. Webhook Secret 생성 (자동 모드 사용 시)

터미널에서 랜덤 시크릿을 생성한다:

```bash
openssl rand -hex 32
```

출력된 값을 `.env`의 `GITHUB_WEBHOOK_SECRET`에 복사해 넣는다.

---

## 6. 기능별 사용법

### 6-1. 데이터 적재 (Ingestion) — 최초 1회 필수

사내 지식 문서를 ChromaDB 벡터 DB에 적재하는 단계다. **모든 기능 사용 전 반드시 먼저 실행해야 한다.**

```bash
python src/ingestion.py
```

**정상 실행 시 출력:**

```
2026-04-30 00:00:00 [INFO] ========== CommitSense Ingestion Pipeline 시작 ==========
2026-04-30 00:00:00 [INFO] 총 22개의 문서를 JSON에서 로드했습니다.
2026-04-30 00:00:00 [INFO] 임베딩 모델 로딩 중: sentence-transformers/all-MiniLM-L6-v2
2026-04-30 00:00:05 [INFO] 임베딩 모델 로딩 완료.
2026-04-30 00:00:06 [INFO] 22개의 신규 문서를 삽입했습니다.
2026-04-30 00:00:06 [INFO] ID: CONF-PROC-001 - Status: verified 적재 완료
...
2026-04-30 00:00:06 [INFO] ========== CommitSense Ingestion Pipeline 완료 ==========
```

> - 최초 실행 시 임베딩 모델(약 90MB)을 HuggingFace Hub에서 자동 다운로드하므로 **네트워크 연결이 필요하다.**
> - 이후 실행은 로컬 캐시에서 즉시 로딩된다.
> - 동일 `id`로 재실행 시 중복 없이 **upsert(덮어쓰기)** 처리된다.
> - 적재된 데이터는 `./chroma_db/` 폴더에 영구 저장된다.

---

### 6-2. Streamlit UI — 수동 리뷰 모드

웹 브라우저에서 PR URL을 입력해 즉시 리뷰를 실행하는 모드다.

#### 실행

```bash
streamlit run app.py
```

브라우저가 자동으로 열리며 `http://localhost:8501` 에서 접속 가능하다.

#### 사용 방법

1. **GitHub PR URL** 입력창에 리뷰할 PR 주소를 붙여넣는다.
   ```
   예시: https://github.com/owner/repo/pull/42
   ```
2. **🚀 AI 리뷰 실행** 버튼을 클릭한다.
3. 화면에 순서대로 진행 상황이 표시된다:
   - `📥 PR 데이터 추출 중...` — GitHub API로 Diff 가져오는 중
   - `🔍 사내 지식 검색 중...` — ChromaDB RAG 검색 + LLM 리뷰 생성 중
   - `💬 GitHub에 코멘트 등록 중...` — PR에 코멘트 달기
4. 완료 시 GitHub 코멘트 링크와 함께 리뷰 내용이 화면에 마크다운으로 렌더링된다.
5. **RAG 참조 문서** 섹션을 펼치면 AI가 참조한 사내 표준 문서를 확인할 수 있다.

#### 출력 예시 (GitHub PR 코멘트)

```markdown
## 🤖 CommitSense AI 코드 리뷰
> 이 코멘트는 사내 기술 표준 RAG 검색을 기반으로 자동 생성됐습니다.

### ✅ 전체 요약
이번 PR은 결제 모듈의 DB 조회 성능을 개선하기 위한 파티션 키 조건 추가 작업입니다.
전반적으로 표준을 준수하고 있으나, 일부 주의사항이 발견됩니다.

### ⚠️ 표준 위반 / 주의 사항
- SELECT 문에 `WITH UR` 격리 수준이 누락되어 있습니다.
  **출처**: `[CONF-DB2-002] (confluence)`

### 💡 개선 제안
단순 조회 쿼리에 `WITH UR`을 추가하세요:
```sql
SELECT ORDER_ID, AMOUNT FROM TB_ORDER_MASTER WITH UR;
```

### 🔗 레거시 의존성 경고
`LegacyDBConnector` 모듈에 대한 강한 의존성이 감지됩니다. 향후 교체 계획을 수립하세요.
```

---

### 6-3. Webhook 서버 — 자동 리뷰 모드

GitHub에서 PR이 열리거나 커밋이 추가되면 **자동으로** 리뷰 파이프라인이 실행되는 모드다.

#### Step 1. FastAPI 서버 실행

```bash
uvicorn src.webhook_server:app --host 0.0.0.0 --port 8000 --reload
```

서버가 정상 시작되면:
- `http://localhost:8000/health` — 서버 상태 확인
- `http://localhost:8000/docs` — Swagger UI (API 문서)

**헬스체크 응답 예시:**
```json
{
  "status": "ok",
  "agent_ready": true,
  "github_token_set": true,
  "webhook_secret_set": true
}
```

> `agent_ready: true` 가 확인되어야 리뷰 파이프라인이 정상 작동한다. (서버 시작 후 임베딩 모델 로딩 완료까지 약 5~10초 소요)

#### Step 2. ngrok으로 외부 URL 생성

GitHub에서 로컬 서버로 요청을 보낼 수 있도록 임시 공개 URL을 생성한다.

```bash
# ngrok 설치 (미설치 시)
brew install ngrok/ngrok/ngrok   # macOS
# 또는 https://ngrok.com/download 에서 직접 다운로드

# 로컬 8000 포트 공개
ngrok http 8000
```

터미널에 아래와 같은 URL이 출력된다:

```
Forwarding   https://abc123def.ngrok-free.app → http://localhost:8000
```

이 `https://...ngrok-free.app` 주소를 복사해둔다.

#### Step 3. GitHub Webhook 등록

1. 리뷰 대상 GitHub 리포지토리 → **Settings** → **Webhooks** → **Add webhook**

2. 아래와 같이 입력한다:

   | 항목 | 입력값 |
   |---|---|
   | **Payload URL** | `https://abc123def.ngrok-free.app/webhook` |
   | **Content type** | `application/json` |
   | **Secret** | `.env`의 `GITHUB_WEBHOOK_SECRET` 값과 동일하게 입력 |
   | **Which events?** | "Let me select individual events" → **Pull requests** 체크 ✅ |

3. **Add webhook** 클릭

4. GitHub이 즉시 `ping` 이벤트를 보내며, 서버 로그에 아래가 출력되면 정상 연결:
   ```
   이벤트 무시: ping
   ```

#### Step 4. 동작 확인

이후 해당 리포지토리에 PR을 열거나 새 커밋을 푸시하면, 서버 로그에 아래가 출력되며 PR에 자동으로 AI 리뷰 코멘트가 등록된다:

```
[Pipeline] 시작: https://github.com/owner/repo/pull/42
[Pipeline] PR Diff 추출 완료 - 'feat: 결제 모듈 개선' (3파일)
[Pipeline] RAG 기반 리뷰 생성 중...
[Pipeline] 리뷰 생성 완료 (3개 사내 문서 참조)
[Pipeline] 완료 ✅  코멘트 URL: https://github.com/.../pull/42#issuecomment-...
```

---

## 7. 사내 지식 데이터 추가 방법

`data/sample_knowledge.json` 파일에 문서를 추가하고 ingestion을 재실행하면 된다.

### JSON 필드 설명

```json
{
  "id": "CONF-SQL-001",
  "source_type": "confluence",
  "status": "verified",
  "depends_on": [],
  "content": "문서 내용을 여기에 입력합니다."
}
```

| 필드 | 필수 | 설명 |
|---|---|---|
| `id` | ✅ | 문서 고유 식별자. 중복 불가. upsert 키로 사용됨. |
| `source_type` | ✅ | 문서 출처 유형. `confluence` / `jira` / `pr_history` 중 선택 |
| `status` | ✅ | 문서 품질. `verified`(표준 준수) 또는 `legacy`(과거 이슈) |
| `depends_on` | ✅ | 관련 모듈/시스템 목록. 없으면 빈 배열 `[]` |
| `content` | ✅ | 실제 문서 내용 (벡터 임베딩 대상) |

### `status` 값의 의미

| 값 | 의미 | 사용 예시 |
|---|---|---|
| `verified` | 현재 유효한 표준 | Confluence 가이드, 승인된 PR 패턴 |
| `legacy` | 과거 이슈/레거시 패턴 | Jira 장애 이력, 임시 처리 로직 |

### 데이터 추가 후 재적재

```bash
python src/ingestion.py
```

기존 데이터는 `id` 기준으로 upsert 처리되므로, **전체 재실행해도 중복이 생기지 않는다.**

---

## 8. 프로젝트 구조

```
AI_Master/
├── .env                        # 실제 환경변수 (git 제외 권장)
├── .env.example                # 환경변수 템플릿
├── app.py                      # Streamlit 수동 리뷰 UI
├── requirements.txt            # Python 의존성
│
├── data/
│   └── sample_knowledge.json  # 사내 지식 데이터셋 (골든 테스트셋)
│
├── src/
│   ├── ingestion.py           # 벡터 DB 데이터 적재 파이프라인
│   ├── github_bot.py          # GitHub API 연동 (Diff 추출 / 코멘트 등록)
│   ├── review_agent.py        # RAG + LLM 리뷰 생성 에이전트
│   └── webhook_server.py      # FastAPI Webhook 자동 리뷰 서버
│
└── chroma_db/                  # ChromaDB 로컬 영구 저장소 (자동 생성)
```

---

## 9. 기술 개념 설명

### Quality-Aware RAG

일반 RAG는 모든 문서를 동등하게 취급하지만, CommitSense는 `status` 메타데이터를 통해 문서의 신뢰도를 구분한다.

- `verified`: 현재 유효한 공식 표준 → 높은 신뢰도로 표시
- `legacy`: 과거 장애 이력이나 임시 처리 로직 → 경고와 함께 표시

### GraphRAG (Mock)

코드 의존성 그래프를 메타데이터(`depends_on` 필드)로 추적하여, PR 변경 코드가 레거시 모듈에 의존하고 있을 경우 자동으로 경고한다. 예를 들어 `LegacyDBConnector`에 의존하는 PR은 해당 사실이 리뷰 코멘트에 명시된다.

### 처리 흐름 (Webhook 서버)

```
GitHub PR 이벤트
      │
      ▼
HMAC-SHA256 서명 검증 (위변조 방지)
      │
      ▼
이벤트 필터: pull_request + (opened | synchronize) 만 통과
      │
      ▼
즉시 202 응답 반환 (GitHub 10초 타임아웃 방지)
      │
      ▼ BackgroundTask (asyncio.to_thread)
PR Diff 추출 → ChromaDB 검색 → GPT 리뷰 생성 → GitHub 코멘트 등록
```

---

## 10. 문제 해결 (Troubleshooting)

### `ModuleNotFoundError: No module named 'langchain.schema'`

LangChain 1.x에서는 `langchain.schema`가 제거됐다. `langchain_core.documents`를 사용해야 한다. 최신 코드에는 이미 적용되어 있으므로 `git pull` 또는 파일을 최신 버전으로 교체한다.

---

### `agent_ready: false` (헬스체크)

임베딩 모델 로딩에 실패한 것이다. 가능한 원인:

- `OPENAI_API_KEY` 미설정: `.env` 파일 확인
- `chroma_db/` 폴더가 없음: `python src/ingestion.py` 먼저 실행
- 네트워크 문제로 모델 다운로드 실패: 재시도

---

### GitHub Webhook 등록 후 `Invalid webhook signature` 오류

`.env`의 `GITHUB_WEBHOOK_SECRET` 값과 GitHub Webhook 설정의 **Secret** 값이 정확히 일치하는지 확인한다. 공백이나 줄바꿈 문자가 포함되지 않도록 주의.

---

### ngrok URL이 바뀌었을 때

ngrok을 재시작하면 URL이 변경된다. GitHub Webhook 설정에서 **Payload URL**을 새 주소로 업데이트해야 한다. 고정 URL이 필요하면 ngrok 유료 플랜의 Custom Domain 기능을 사용한다.

---

### PR 리뷰 결과가 너무 길거나 관련 없는 내용이 나올 때

`src/review_agent.py`의 `retriever_k` 값(기본 3)을 조정하거나, `data/sample_knowledge.json`에 실제 사내 표준 문서를 추가하면 리뷰 품질이 향상된다.
# AI_Master
