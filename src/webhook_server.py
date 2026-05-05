"""
CommitSense - GitHub Webhook 수신 FastAPI 서버

흐름:
  GitHub PR 이벤트 → POST /webhook → 서명 검증 → 이벤트 필터링
  → BackgroundTask(_run_review_pipeline) → GitHubReviewBot + ReviewAgent → PR 코멘트 등록

설계 원칙:
  - GitHub Webhook은 10초 내 응답이 없으면 타임아웃 처리됨.
    → 실제 리뷰 로직은 BackgroundTask + asyncio.to_thread 로 분리해 즉시 202 응답.
  - ReviewAgent(모델 로딩)는 서버 시작 시 1회만 초기화(lifespan).
  - HMAC-SHA256 서명 검증으로 위변조 요청 차단.
"""

import asyncio
import hashlib
import hmac
import logging
import os
from contextlib import asynccontextmanager
from typing import Annotated

from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
)
logger = logging.getLogger("commitsense.webhook")

# ---------------------------------------------------------------------------
# 환경변수
# ---------------------------------------------------------------------------
GITHUB_TOKEN: str = os.environ.get("GITHUB_ACCESS_TOKEN", "")
WEBHOOK_SECRET: str = os.environ.get("GITHUB_WEBHOOK_SECRET", "")

if not GITHUB_TOKEN:
    logger.warning("GITHUB_ACCESS_TOKEN 미설정 - PR 연동 불가")

# ---------------------------------------------------------------------------
# 앱 상태: ReviewAgent는 서버 시작 시 1회만 초기화
# ---------------------------------------------------------------------------
_agent_store: dict = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    """서버 시작 시 ReviewAgent를 사전 초기화하여 모델 로딩 비용을 최소화."""
    logger.info("ReviewAgent 초기화 중 (임베딩 모델 로딩)...")
    try:
        from src.review_agent import ReviewAgent

        agent = await asyncio.to_thread(ReviewAgent)
        _agent_store["agent"] = agent
        logger.info("ReviewAgent 초기화 완료.")
    except Exception as e:
        logger.error("ReviewAgent 초기화 실패: %s", e, exc_info=True)
        _agent_store["agent"] = None
    yield
    _agent_store.clear()


# ---------------------------------------------------------------------------
# FastAPI 앱
# ---------------------------------------------------------------------------
app = FastAPI(
    title="CommitSense Webhook Server",
    description="GitHub PR 이벤트를 수신해 자동으로 AI 리뷰 코멘트를 달아주는 서버",
    version="1.0.0",
    lifespan=lifespan,
)


# ---------------------------------------------------------------------------
# 보안: HMAC-SHA256 서명 검증
# ---------------------------------------------------------------------------
def _verify_signature(payload_bytes: bytes, signature_header: str) -> bool:
    """
    GitHub이 보내는 X-Hub-Signature-256 헤더를 검증한다.
    GITHUB_WEBHOOK_SECRET 미설정 시 경고 후 통과 (개발 환경용).
    """
    if not WEBHOOK_SECRET:
        logger.warning("GITHUB_WEBHOOK_SECRET 미설정 → 서명 검증 생략 (운영 환경에서는 반드시 설정)")
        return True

    if not signature_header or not signature_header.startswith("sha256="):
        return False

    expected_digest = hmac.new(
        WEBHOOK_SECRET.encode("utf-8"),
        payload_bytes,
        hashlib.sha256,
    ).hexdigest()

    received_digest = signature_header.removeprefix("sha256=")
    return hmac.compare_digest(expected_digest, received_digest)


# ---------------------------------------------------------------------------
# 백그라운드 파이프라인: Diff 추출 → RAG 리뷰 → 코멘트 등록
# ---------------------------------------------------------------------------
async def _run_review_pipeline(pr_url: str) -> None:
    """
    GitHub 타임아웃 방지를 위해 BackgroundTask로 실행되는 리뷰 파이프라인.
    블로킹 I/O(PyGithub, ChromaDB, OpenAI)는 모두 asyncio.to_thread로 위임.
    """
    logger.info("[Pipeline] 시작: %s", pr_url)

    from src.github_bot import GitHubReviewBot

    try:
        # Step 1. PR Diff 추출
        logger.info("[Pipeline] PR Diff 추출 중...")
        bot = GitHubReviewBot(token=GITHUB_TOKEN)
        pr_diff = await asyncio.to_thread(bot.extract_pr_diff, pr_url)
        logger.info("[Pipeline] Diff 추출 완료 - '%s' (%d파일)", pr_diff.title, len(pr_diff.files))

        # Step 2. RAG 검색 + LLM 리뷰 생성
        agent = _agent_store.get("agent")
        if agent is None:
            logger.error("[Pipeline] ReviewAgent 미초기화 - 리뷰 건너뜀")
            return

        # 파일 확장자로 PR 주요 언어 감지 → 카테고리+언어 메타데이터 필터링에 사용
        detected_language = pr_diff.detect_language()
        logger.info("[Pipeline] 감지된 언어: %s", detected_language or "미상")

        logger.info("[Pipeline] RAG 기반 리뷰 생성 중...")
        review_text, retrieved_docs, has_violations = await asyncio.to_thread(
            agent.run, pr_diff.to_review_text(), detected_language
        )
        logger.info("[Pipeline] 리뷰 생성 완료 (%d개 사내 문서 참조)", len(retrieved_docs))

        # Step 3. 위반 여부에 따라 Request Changes 또는 Approve 처리
        if has_violations:
            logger.info("[Pipeline] 위반 사항 감지 → Request Changes 등록 중...")
            review_url = await asyncio.to_thread(
                bot.request_changes, pr_url, review_text
            )
            logger.info("[Pipeline] 완료 ✅  Request Changes URL: %s", review_url)
        else:
            logger.info("[Pipeline] 위반 없음 → Approve 처리 중...")
            review_url = await asyncio.to_thread(
                bot.approve_pr, pr_url
            )
            logger.info("[Pipeline] 완료 ✅  Approve URL: %s", review_url)

    except Exception as exc:
        logger.error("[Pipeline] 실패 ❌  %s: %s", type(exc).__name__, exc, exc_info=True)


# ---------------------------------------------------------------------------
# 엔드포인트
# ---------------------------------------------------------------------------

@app.get("/health", summary="헬스체크")
async def health_check() -> dict:
    """서버 상태 및 ReviewAgent 초기화 여부를 반환한다."""
    return {
        "status": "ok",
        "agent_ready": _agent_store.get("agent") is not None,
        "github_token_set": bool(GITHUB_TOKEN),
        "webhook_secret_set": bool(WEBHOOK_SECRET),
    }


@app.post(
    "/webhook",
    status_code=202,
    summary="GitHub Webhook 수신",
    response_description="이벤트 수신 확인 (리뷰는 백그라운드에서 처리됨)",
)
async def github_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_hub_signature_256: Annotated[str, Header()] = "",
    x_github_event: Annotated[str, Header()] = "",
) -> JSONResponse:
    """
    GitHub PR 이벤트를 수신한다.

    - `pull_request` 이벤트의 `opened` / `synchronize` 액션만 처리
    - 처리 대상이면 즉시 202 응답 후 BackgroundTask로 리뷰 파이프라인 실행
    """
    payload_bytes = await request.body()

    # 1. HMAC 서명 검증
    if not _verify_signature(payload_bytes, x_hub_signature_256):
        logger.warning("서명 검증 실패 - 요청 거부")
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    # 2. 이벤트 타입 필터
    if x_github_event != "pull_request":
        logger.debug("이벤트 무시: %s", x_github_event)
        return JSONResponse(
            status_code=200,
            content={"status": "ignored", "reason": f"event '{x_github_event}' is not pull_request"},
        )

    payload: dict = await request.json()
    action: str = payload.get("action", "")

    # 3. 액션 필터 (opened: PR 신규 생성 / synchronize: 새 커밋 푸시)
    if action not in ("opened", "synchronize"):
        logger.debug("액션 무시: %s", action)
        return JSONResponse(
            status_code=200,
            content={"status": "ignored", "reason": f"action '{action}' is not watched"},
        )

    # 4. PR URL 추출
    pr_data: dict = payload.get("pull_request", {})
    pr_url: str = pr_data.get("html_url", "")
    pr_number: int = pr_data.get("number", 0)
    pr_title: str = pr_data.get("title", "")

    if not pr_url:
        raise HTTPException(status_code=400, detail="pull_request.html_url not found in payload")

    logger.info("PR 리뷰 요청 수신 [action=%s] #%d '%s'", action, pr_number, pr_title)

    # 5. 백그라운드에서 리뷰 파이프라인 실행 (즉시 202 반환)
    background_tasks.add_task(_run_review_pipeline, pr_url)

    return JSONResponse(
        status_code=202,
        content={
            "status": "accepted",
            "message": "리뷰 파이프라인이 백그라운드에서 시작됐습니다.",
            "pr_url": pr_url,
            "action": action,
        },
    )


# ---------------------------------------------------------------------------
# 지식 베이스 관리 API
# ---------------------------------------------------------------------------

class KnowledgeDocRequest(BaseModel):
    id: str
    source_type: str
    status: str
    depends_on: list[str] = []
    content: str


@app.get("/knowledge", summary="지식 베이스 문서 목록 조회")
async def get_knowledge() -> dict:
    """ChromaDB에 저장된 모든 사내 지식 문서 목록을 반환한다."""
    from src.ingestion import list_documents
    try:
        docs = await asyncio.to_thread(list_documents)
        return {"status": "ok", "count": len(docs), "documents": docs}
    except Exception as e:
        logger.error("지식 베이스 조회 실패: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/knowledge", status_code=201, summary="지식 베이스 문서 추가/수정")
async def upsert_knowledge(doc: KnowledgeDocRequest) -> dict:
    """
    사내 지식 문서를 ChromaDB에 추가하거나 업데이트(upsert)한다.
    동일한 id가 존재하면 덮어쓰기, 없으면 신규 삽입한다.
    """
    from src.ingestion import upsert_document
    try:
        await asyncio.to_thread(upsert_document, doc.model_dump())
        logger.info("지식 베이스 upsert 완료: %s", doc.id)
        return {"status": "ok", "message": f"문서 '{doc.id}' 저장 완료"}
    except Exception as e:
        logger.error("지식 베이스 upsert 실패: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/knowledge/{doc_id}", summary="지식 베이스 문서 삭제")
async def delete_knowledge(doc_id: str) -> dict:
    """
    ChromaDB에서 특정 id의 사내 지식 문서를 삭제한다.
    """
    from src.ingestion import delete_document
    try:
        await asyncio.to_thread(delete_document, doc_id)
        logger.info("지식 베이스 삭제 완료: %s", doc_id)
        return {"status": "ok", "message": f"문서 '{doc_id}' 삭제 완료"}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error("지식 베이스 삭제 실패: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
