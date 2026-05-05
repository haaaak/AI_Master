"""
CommitSense - 데이터 적재(Ingestion) 파이프라인
Quality-Aware RAG + GraphRAG(Mock) 개념이 적용된 벡터 DB 적재 스크립트

- Quality-Aware RAG : 'status' 메타데이터(verified / legacy)로 품질 식별
- GraphRAG (Mock)   : 'depends_on' 메타데이터로 코드 간 의존성 그래프 추적
- Category-Aware   : 'language' / 'category' 메타데이터로 언어·분야별 분류
"""

import json
import logging
from pathlib import Path

from langchain_core.documents import Document
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_chroma import Chroma

# ---------------------------------------------------------------------------
# 로깅 설정
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 경로 상수
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
CHROMA_DIR = str(BASE_DIR / "chroma_db")
COLLECTION_NAME = "commitsense_knowledge"
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"


# ---------------------------------------------------------------------------
# Step 1. JSON 로드 → LangChain Document 변환
# ---------------------------------------------------------------------------
def load_documents_from_file(data_path: Path) -> list[Document]:
    """
    단일 JSON 파일을 읽어 LangChain Document 리스트로 변환한다.

    ChromaDB 메타데이터 제약 처리:
    - depends_on (List[str]) → 쉼표 구분 단일 String으로 직렬화
    - 빈 리스트는 빈 문자열("")로 저장
    - language / category 필드는 있으면 포함, 없으면 빈 문자열
    """
    with open(data_path, "r", encoding="utf-8") as f:
        raw_data: list[dict] = json.load(f)

    documents: list[Document] = []
    for item in raw_data:
        depends_on_str: str = ",".join(item.get("depends_on") or [])

        metadata = {
            "id": item["id"],
            "source_type": item["source_type"],
            "status": item["status"],
            "depends_on": depends_on_str,
            # Category-Aware RAG: 언어 및 카테고리 분류
            "language": item.get("language", ""),
            "category": item.get("category", ""),
        }

        doc = Document(page_content=item["content"], metadata=metadata)
        documents.append(doc)

    logger.info("[%s] %d개 문서 로드 완료", data_path.name, len(documents))
    return documents


def load_all_documents() -> list[Document]:
    """
    data/ 폴더 내 모든 JSON 파일을 읽어 통합 Document 리스트를 반환한다.
    파일이 추가될 때마다 자동으로 포함된다.
    """
    json_files = sorted(DATA_DIR.glob("*.json"))
    if not json_files:
        logger.warning("data/ 폴더에 JSON 파일이 없습니다.")
        return []

    all_documents: list[Document] = []
    for json_file in json_files:
        docs = load_documents_from_file(json_file)
        all_documents.extend(docs)

    logger.info("총 %d개의 문서를 %d개 파일에서 로드했습니다.", len(all_documents), len(json_files))
    return all_documents


# ---------------------------------------------------------------------------
# Step 2. Embedding 모델 초기화
# ---------------------------------------------------------------------------
def build_embeddings() -> HuggingFaceEmbeddings:
    """로컬 HuggingFace 임베딩 모델을 초기화한다."""
    logger.info("임베딩 모델 로딩 중: %s", EMBEDDING_MODEL)
    embeddings = HuggingFaceEmbeddings(
        model_name=EMBEDDING_MODEL,
        model_kwargs={"device": "cpu"},
        encode_kwargs={"normalize_embeddings": True},
    )
    logger.info("임베딩 모델 로딩 완료.")
    return embeddings


# ---------------------------------------------------------------------------
# Step 3. 메인 파이프라인 (upsert: 신규 삽입 + 기존 업데이트)
# ---------------------------------------------------------------------------
def run_ingestion() -> None:
    """전체 파이프라인 실행 엔트리포인트."""
    logger.info("========== CommitSense Ingestion Pipeline 시작 ==========")

    # 1. data/ 폴더의 모든 JSON 파일 로드
    documents = load_all_documents()
    if not documents:
        logger.warning("적재할 문서가 없습니다. data/ 폴더를 확인하세요.")
        return

    # 2. 임베딩 모델 초기화
    embeddings = build_embeddings()

    # 3. ChromaDB 초기화 (로컬 영구 저장)
    vector_store = Chroma(
        collection_name=COLLECTION_NAME,
        embedding_function=embeddings,
        persist_directory=CHROMA_DIR,
    )

    ids = [doc.metadata["id"] for doc in documents]

    # 4. 기존 컬렉션에서 중복 id 확인
    existing = vector_store.get(ids=ids)
    existing_ids: set[str] = set(existing["ids"]) if existing and existing["ids"] else set()

    to_add: list[Document] = []
    to_update_docs: list[Document] = []
    to_update_ids: list[str] = []

    for doc in documents:
        doc_id = doc.metadata["id"]
        if doc_id in existing_ids:
            to_update_docs.append(doc)
            to_update_ids.append(doc_id)
        else:
            to_add.append(doc)

    # 5. 신규 문서 삽입
    if to_add:
        add_ids = [d.metadata["id"] for d in to_add]
        vector_store.add_documents(documents=to_add, ids=add_ids)
        logger.info("%d개의 신규 문서를 삽입했습니다.", len(to_add))

    # 6. 기존 문서 업데이트
    if to_update_docs:
        vector_store.update_documents(ids=to_update_ids, documents=to_update_docs)
        logger.info("%d개의 기존 문서를 업데이트했습니다.", len(to_update_docs))

    # 7. 개별 적재 완료 로그
    for doc in documents:
        doc_id = doc.metadata["id"]
        status = doc.metadata["status"]
        lang = doc.metadata.get("language", "")
        category = doc.metadata.get("category", "")
        label = f"{lang}/{category}" if lang or category else status
        logger.info("ID: %s [%s] 적재 완료", doc_id, label)

    logger.info("========== CommitSense Ingestion Pipeline 완료 ==========")
    logger.info("ChromaDB 저장 경로: %s", CHROMA_DIR)


# ---------------------------------------------------------------------------
# 단건 문서 관리 API (지식 베이스 UI / REST API에서 호출)
# ---------------------------------------------------------------------------

def _get_vector_store() -> Chroma:
    """임베딩 모델 + ChromaDB 인스턴스를 반환한다."""
    embeddings = build_embeddings()
    return Chroma(
        collection_name=COLLECTION_NAME,
        embedding_function=embeddings,
        persist_directory=CHROMA_DIR,
    )


def upsert_document(doc_dict: dict) -> None:
    """
    단일 문서를 ChromaDB에 upsert(삽입 또는 업데이트)한다.

    Args:
        doc_dict: id, source_type, status, depends_on(list), content,
                  language(선택), category(선택) 필드를 포함한 dict
    """
    depends_on_str = ",".join(doc_dict.get("depends_on") or [])
    metadata = {
        "id": doc_dict["id"],
        "source_type": doc_dict["source_type"],
        "status": doc_dict["status"],
        "depends_on": depends_on_str,
        "language": doc_dict.get("language", ""),
        "category": doc_dict.get("category", ""),
    }
    doc = Document(page_content=doc_dict["content"], metadata=metadata)
    vector_store = _get_vector_store()

    existing = vector_store.get(ids=[doc_dict["id"]])
    if existing and existing["ids"]:
        vector_store.update_documents(ids=[doc_dict["id"]], documents=[doc])
        logger.info("문서 업데이트 완료: %s", doc_dict["id"])
    else:
        vector_store.add_documents(documents=[doc], ids=[doc_dict["id"]])
        logger.info("문서 신규 삽입 완료: %s", doc_dict["id"])


def delete_document(doc_id: str) -> None:
    """
    ChromaDB에서 특정 id의 문서를 삭제한다.

    Args:
        doc_id: 삭제할 문서의 id

    Raises:
        ValueError: 해당 id의 문서가 존재하지 않을 때
    """
    vector_store = _get_vector_store()
    existing = vector_store.get(ids=[doc_id])
    if not existing or not existing["ids"]:
        raise ValueError(f"존재하지 않는 문서 ID: {doc_id}")
    vector_store.delete(ids=[doc_id])
    logger.info("문서 삭제 완료: %s", doc_id)


def list_documents() -> list[dict]:
    """
    ChromaDB에 저장된 모든 문서 목록을 반환한다.

    Returns:
        각 문서의 id, source_type, status, depends_on, content를 담은 dict 리스트
    """
    vector_store = _get_vector_store()
    result = vector_store.get(include=["metadatas", "documents"])
    docs = []
    for i, doc_id in enumerate(result.get("ids") or []):
        meta = result["metadatas"][i] if result.get("metadatas") else {}
        content = result["documents"][i] if result.get("documents") else ""
        docs.append({
            "id": doc_id,
            "source_type": meta.get("source_type", ""),
            "status": meta.get("status", ""),
            "depends_on": meta.get("depends_on", ""),
            "language": meta.get("language", ""),
            "category": meta.get("category", ""),
            "content": content,
        })
    docs.sort(key=lambda d: d["id"])
    return docs


if __name__ == "__main__":
    run_ingestion()
