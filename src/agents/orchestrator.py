"""
CommitSense - 멀티 에이전트 오케스트레이터 (LangGraph 기반)

5개 전문 에이전트(보안/스타일/성능/문서화/테스트)를 병렬 실행한 후,
결과를 하나의 통합 리뷰 코멘트로 합친다.

흐름:
                       ┌──▶ SecurityAgent ──┐
                       ├──▶ StyleAgent ─────┤
    [PR Diff] ─ START ─┼──▶ PerformanceAgent┤──▶ Aggregator ─▶ END
                       ├──▶ DocsAgent ──────┤
                       └──▶ TestAgent ──────┘
"""

import logging
import operator
from typing import Annotated, TypedDict

from langchain_core.documents import Document
from langgraph.graph import StateGraph, START, END

from src.agents.security_agent import SecurityAgent
from src.agents.style_agent import StyleAgent
from src.agents.performance_agent import PerformanceAgent
from src.agents.docs_agent import DocsAgent
from src.agents.test_agent import TestAgent

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 그래프 상태 정의
# ---------------------------------------------------------------------------
class ReviewState(TypedDict):
    """
    LangGraph 노드 간 공유되는 상태.

    각 에이전트가 자신의 결과를 채워넣고, Aggregator가 최종 통합한다.
    리스트 필드는 reducer(operator.add)로 병렬 실행 결과를 누적한다.
    """
    pr_diff: str
    language: str
    sections: Annotated[list[str], operator.add]
    retrieved_docs: Annotated[list[Document], operator.add]
    final_review: str
    has_violations: bool


# ---------------------------------------------------------------------------
# 멀티 에이전트 오케스트레이터
# ---------------------------------------------------------------------------
class MultiAgentOrchestrator:
    """
    5개 전문 에이전트를 병렬 실행하고 결과를 통합하는 LangGraph 워크플로우.

    Usage:
        orchestrator = MultiAgentOrchestrator()
        review_text, retrieved_docs, has_violations = orchestrator.run(pr_diff)
    """

    def __init__(
        self,
        openai_api_key: str | None = None,
        model_name: str | None = None,
    ) -> None:
        kwargs = {"openai_api_key": openai_api_key, "model_name": model_name}

        logger.info("멀티 에이전트 초기화 중...")
        self._security = SecurityAgent(**kwargs)
        self._style = StyleAgent(**kwargs)
        self._performance = PerformanceAgent(**kwargs)
        self._docs = DocsAgent(**kwargs)
        self._test = TestAgent(**kwargs)
        logger.info("5개 전문 에이전트 초기화 완료")

        self._graph = self._build_graph()

    # ------------------------------------------------------------------
    # 노드 정의
    # ------------------------------------------------------------------
    def _security_node(self, state: ReviewState) -> dict:
        section, docs = self._security.run(state["pr_diff"], state.get("language", ""))
        return {"sections": [section], "retrieved_docs": docs}

    def _style_node(self, state: ReviewState) -> dict:
        section, docs = self._style.run(state["pr_diff"], state.get("language", ""))
        return {"sections": [section], "retrieved_docs": docs}

    def _performance_node(self, state: ReviewState) -> dict:
        section, docs = self._performance.run(state["pr_diff"], state.get("language", ""))
        return {"sections": [section], "retrieved_docs": docs}

    def _docs_node(self, state: ReviewState) -> dict:
        section, docs = self._docs.run(state["pr_diff"], state.get("language", ""))
        return {"sections": [section], "retrieved_docs": docs}

    def _test_node(self, state: ReviewState) -> dict:
        section, docs = self._test.run(state["pr_diff"], state.get("language", ""))
        return {"sections": [section], "retrieved_docs": docs}

    def _aggregate_node(self, state: ReviewState) -> dict:
        """
        각 에이전트의 결과 섹션을 하나의 통합 리뷰로 합치고,
        '해당 없음' 외의 내용이 있는 섹션이 있으면 위반으로 판단한다.
        """
        sections = state["sections"]

        header = (
            "### 🤖 CommitSense 멀티 에이전트 리뷰\n\n"
            "> 5개 전문 에이전트(보안/스타일/성능/문서화/테스트)가 카테고리별로 검토했습니다.\n\n"
            "---\n"
        )
        body = "\n\n".join(sections)
        final_review = header + body

        has_violations = self._has_violations(sections)
        logger.info(
            "통합 완료: %d개 섹션 / 위반 여부: %s",
            len(sections),
            "있음" if has_violations else "없음",
        )

        return {"final_review": final_review, "has_violations": has_violations}

    @staticmethod
    def _has_violations(sections: list[str]) -> bool:
        """각 섹션에 '해당 없음' 외의 실제 지적사항이 있는지 검사한다."""
        for section in sections:
            lines = [ln.strip() for ln in section.splitlines() if ln.strip()]
            content_lines = [
                ln for ln in lines
                if not ln.startswith("#")
            ]
            content_text = " ".join(content_lines)
            if content_text and "해당 없음" not in content_text:
                return True
        return False

    # ------------------------------------------------------------------
    # 그래프 빌드
    # ------------------------------------------------------------------
    def _build_graph(self):
        """
        START → (5개 노드 병렬) → aggregate → END 구조의 그래프를 빌드한다.
        """
        graph = StateGraph(ReviewState)

        graph.add_node("security", self._security_node)
        graph.add_node("style", self._style_node)
        graph.add_node("performance", self._performance_node)
        graph.add_node("docs", self._docs_node)
        graph.add_node("test", self._test_node)
        graph.add_node("aggregate", self._aggregate_node)

        # 시작 → 5개 노드를 동시 분기 (병렬 실행)
        for node in ("security", "style", "performance", "docs", "test"):
            graph.add_edge(START, node)
            graph.add_edge(node, "aggregate")

        graph.add_edge("aggregate", END)

        return graph.compile()

    # ------------------------------------------------------------------
    # 실행 진입점
    # ------------------------------------------------------------------
    def run(
        self,
        pr_diff_text: str,
        language: str = "",
    ) -> tuple[str, list[Document], bool]:
        """
        PR Diff를 받아 5개 에이전트를 병렬 실행하고 통합된 리뷰를 반환한다.

        Args:
            pr_diff_text: PR 변경 코드 텍스트
            language: 감지된 PR 언어 (RAG 메타데이터 필터에 사용)

        Returns:
            (final_review: str, retrieved_docs: list, has_violations: bool)
        """
        logger.info(
            "[Orchestrator] 멀티 에이전트 워크플로우 시작 (language=%s)",
            language or "전체",
        )
        initial_state: ReviewState = {
            "pr_diff": pr_diff_text,
            "language": language,
            "sections": [],
            "retrieved_docs": [],
            "final_review": "",
            "has_violations": False,
        }
        final_state = self._graph.invoke(initial_state)
        logger.info("[Orchestrator] 워크플로우 완료")

        return (
            final_state["final_review"],
            final_state["retrieved_docs"],
            final_state["has_violations"],
        )
