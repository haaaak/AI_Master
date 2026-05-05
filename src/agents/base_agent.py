"""
CommitSense - 전문 리뷰 에이전트 공통 베이스 클래스

각 카테고리별 전문 에이전트가 상속받는 추상 클래스.
RAG 검색 → LLM 호출 → 결과 반환의 공통 흐름을 제공한다.
"""

import os
import logging
from abc import ABC
from pathlib import Path

from langchain_chroma import Chroma
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_openai import ChatOpenAI
from langchain_core.documents import Document
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.output_parsers import StrOutputParser

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent.parent
CHROMA_DIR = str(BASE_DIR / "chroma_db")
COLLECTION_NAME = "commitsense_knowledge"
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"


def _format_docs(docs: list[Document]) -> str:
    """검색된 문서를 LLM 입력용 텍스트로 포맷한다."""
    if not docs:
        return "관련 사내 표준 문서를 찾지 못했습니다."

    parts = []
    for doc in docs:
        meta = doc.metadata
        doc_id = meta.get("id", "UNKNOWN")
        source_type = meta.get("source_type", "unknown")
        status = meta.get("status", "unknown")
        category = meta.get("category", "")
        depends_on = meta.get("depends_on", "")

        part = (
            f"[{doc_id}] ({source_type} / {status}"
            f"{f' / {category}' if category else ''})\n"
            f"{doc.page_content}"
        )
        if depends_on:
            part += f"\n의존성: {depends_on}"
        parts.append(part)

    return "\n\n---\n\n".join(parts)


class BaseReviewAgent(ABC):
    """
    카테고리별 전문 리뷰 에이전트의 공통 베이스 클래스.

    하위 클래스는 다음 클래스 변수를 반드시 정의해야 한다:
        - AGENT_NAME : 에이전트 이름 (로그/리뷰 헤더용)
        - CATEGORY   : RAG 검색 시 필터링할 메타데이터 category 값
        - EMOJI      : 리뷰 섹션 헤더에 사용할 이모지
        - PROMPT     : LLM 시스템 프롬프트 템플릿 (context, pr_diff 변수 포함)
    """

    AGENT_NAME: str = "BaseAgent"
    CATEGORY: str = ""
    EMOJI: str = "🔍"
    PROMPT: str = ""

    def __init__(
        self,
        openai_api_key: str | None = None,
        model_name: str | None = None,
        retriever_k: int = 3,
    ) -> None:
        api_key = openai_api_key or os.environ.get("OPENAI_API_KEY")
        if not api_key:
            raise ValueError("OpenAI API 키가 필요합니다.")

        model = model_name or os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
        self._retriever_k = retriever_k

        embeddings = HuggingFaceEmbeddings(
            model_name=EMBEDDING_MODEL,
            model_kwargs={"device": "cpu"},
            encode_kwargs={"normalize_embeddings": True},
        )

        # vector_store를 보관하여 run 시점에 동적 필터링 가능하도록 한다
        self._vector_store = Chroma(
            collection_name=COLLECTION_NAME,
            embedding_function=embeddings,
            persist_directory=CHROMA_DIR,
        )

        self._llm = ChatOpenAI(model=model, api_key=api_key, temperature=0.2)
        self._prompt_template = ChatPromptTemplate.from_template(self.PROMPT)
        self._parser = StrOutputParser()

    def _build_filter(self, language: str) -> dict | None:
        """
        category(에이전트 전용) + language(PR 언어) 조합 메타데이터 필터를 생성한다.

        - category만 있는 경우: {"category": "..."}
        - language만 있는 경우: {"language": "..."}
        - 둘 다 있는 경우: {"$and": [{"category": "..."}, {"language": "..."}]}
        - 둘 다 없는 경우: None (필터 없음)
        """
        clauses = []
        if self.CATEGORY:
            clauses.append({"category": self.CATEGORY})
        if language:
            clauses.append({"language": language})

        if not clauses:
            return None
        if len(clauses) == 1:
            return clauses[0]
        return {"$and": clauses}

    def run(
        self,
        pr_diff_text: str,
        language: str = "",
    ) -> tuple[str, list[Document]]:
        """
        PR Diff를 받아 카테고리 + 언어 특화 리뷰를 생성한다.

        Args:
            pr_diff_text: PR 변경 코드 텍스트
            language: 감지된 PR 언어 ('java' / 'proC' / 'python' / ...) 또는 ''

        Returns:
            (review_section: str, retrieved_docs: list[Document])
        """
        meta_filter = self._build_filter(language)
        logger.info(
            "[%s] RAG 검색 시작 (category=%s, language=%s)",
            self.AGENT_NAME,
            self.CATEGORY or "전체",
            language or "전체",
        )

        retrieved_docs = self._vector_store.similarity_search(
            pr_diff_text,
            k=self._retriever_k,
            filter=meta_filter,
        )

        # 언어 필터로 검색 결과가 없으면 카테고리만으로 fallback 검색
        if not retrieved_docs and language and self.CATEGORY:
            logger.info(
                "[%s] 언어 필터 검색 결과 없음 → 카테고리만으로 fallback 검색",
                self.AGENT_NAME,
            )
            retrieved_docs = self._vector_store.similarity_search(
                pr_diff_text,
                k=self._retriever_k,
                filter={"category": self.CATEGORY},
            )

        logger.info("[%s] 검색 문서 수: %d", self.AGENT_NAME, len(retrieved_docs))

        context = _format_docs(retrieved_docs)

        logger.info("[%s] LLM 리뷰 생성 중...", self.AGENT_NAME)
        chain = self._prompt_template | self._llm | self._parser
        review_section = chain.invoke({"context": context, "pr_diff": pr_diff_text})
        logger.info("[%s] 리뷰 생성 완료", self.AGENT_NAME)

        return review_section, retrieved_docs
