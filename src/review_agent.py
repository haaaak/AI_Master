"""
CommitSense - PR 리뷰 에이전트 (멀티 에이전트 오케스트레이터 wrapper)

기존 단일 LCEL 체인 → LangGraph 기반 5개 전문 에이전트로 업그레이드.
외부 인터페이스(ReviewAgent.run 반환 시그니처)는 유지하므로,
webhook_server / app.py 등 호출 측 변경이 필요 없다.
"""

import logging

from src.agents.orchestrator import MultiAgentOrchestrator

logger = logging.getLogger(__name__)


class ReviewAgent:
    """
    멀티 에이전트 오케스트레이터를 호출하는 ReviewAgent.

    Usage:
        agent = ReviewAgent()
        review_text, retrieved_docs, has_violations = agent.run(pr_diff_text)
    """

    def __init__(
        self,
        openai_api_key: str | None = None,
        model_name: str | None = None,
        retriever_k: int = 3,  # 호환용 인자 (현재 베이스 클래스 기본값 사용)
    ) -> None:
        logger.info("ReviewAgent: 멀티 에이전트 오케스트레이터 초기화")
        self._orchestrator = MultiAgentOrchestrator(
            openai_api_key=openai_api_key,
            model_name=model_name,
        )
        self._retriever_k = retriever_k

    def run(
        self,
        pr_diff_text: str,
        language: str = "",
    ) -> tuple[str, list, bool]:
        """
        PR Diff를 받아 5개 전문 에이전트의 통합 리뷰를 반환한다.

        Args:
            pr_diff_text: PR 변경 코드 텍스트
            language: PRDiff.detect_language()로 감지한 언어 (선택)

        Returns:
            (review_comment: str, retrieved_docs: list, has_violations: bool)
        """
        return self._orchestrator.run(pr_diff_text, language)
