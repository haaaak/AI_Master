"""
CommitSense - AI PR 리뷰 봇 Streamlit UI
"""

import os
import logging

import streamlit as st
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(level=logging.INFO)

# ---------------------------------------------------------------------------
# 페이지 설정
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="CommitSense · AI PR 리뷰 봇",
    page_icon="🤖",
    layout="centered",
)

st.title("🤖 CommitSense")
st.caption("사내 기술 표준 기반 GitHub PR AI 리뷰 봇")
st.divider()

# ---------------------------------------------------------------------------
# 환경변수 검증
# ---------------------------------------------------------------------------
github_token = os.environ.get("GITHUB_ACCESS_TOKEN", "")
openai_key = os.environ.get("OPENAI_API_KEY", "")

if not github_token or not openai_key:
    st.error(
        "⚠️ 환경변수가 설정되지 않았습니다. "
        "`.env` 파일에 `GITHUB_ACCESS_TOKEN`과 `OPENAI_API_KEY`를 설정해주세요."
    )
    with st.expander("`.env` 파일 작성 가이드"):
        st.code(
            "GITHUB_ACCESS_TOKEN=ghp_your_token_here\n"
            "OPENAI_API_KEY=sk-your_openai_key_here\n"
            "OPENAI_MODEL=gpt-4o-mini",
            language="bash",
        )
    st.stop()

# ---------------------------------------------------------------------------
# 탭 구성
# ---------------------------------------------------------------------------
tab_review, tab_kb = st.tabs(["🔍 PR 리뷰", "📚 지식 베이스 관리"])


# ===========================================================================
# 탭 1: PR 리뷰
# ===========================================================================
with tab_review:
    with st.form("review_form"):
        pr_url = st.text_input(
            "GitHub PR URL",
            placeholder="https://github.com/owner/repo/pull/42",
            help="리뷰할 GitHub Pull Request의 전체 URL을 입력하세요.",
        )
        submitted = st.form_submit_button("🚀 AI 리뷰 실행", use_container_width=True)

    if submitted:
        if not pr_url.strip():
            st.warning("GitHub PR URL을 입력해주세요.")
            st.stop()

        from src.github_bot import GitHubReviewBot
        from src.review_agent import ReviewAgent

        review_text: str = ""
        comment_url: str = ""

        # Step 1: PR Diff 추출
        with st.spinner("📥 PR 데이터 추출 중..."):
            try:
                bot = GitHubReviewBot(token=github_token)
                pr_diff = bot.extract_pr_diff(pr_url)
            except ValueError as e:
                st.error(f"❌ URL 파싱 오류: {e}")
                st.stop()
            except Exception as e:
                st.error(f"❌ GitHub API 오류: {e}")
                st.stop()

        st.success(
            f"✅ PR 추출 완료 — **{pr_diff.title}** "
            f"({len(pr_diff.files)}개 파일 변경)"
        )

        # Step 2: RAG 검색 + LLM 리뷰 생성
        with st.spinner("🔍 사내 지식 검색 중..."):
            try:
                agent = ReviewAgent(
                    openai_api_key=openai_key,
                    model_name=os.environ.get("OPENAI_MODEL", "gpt-4o-mini"),
                )
                detected_language = pr_diff.detect_language()
                review_text, retrieved_docs, has_violations = agent.run(
                    pr_diff.to_review_text(),
                    detected_language,
                )
            except ValueError as e:
                st.error(f"❌ 에이전트 초기화 오류: {e}")
                st.stop()
            except Exception as e:
                st.error(f"❌ 리뷰 생성 오류: {e}")
                st.stop()

        st.success(
            f"✅ 리뷰 생성 완료 — "
            f"감지 언어: `{detected_language or '미상'}` · "
            f"사내 표준 문서 {len(retrieved_docs)}건 참조"
        )

        # Step 3: 위반 여부에 따라 Request Changes 또는 Approve
        with st.spinner("💬 GitHub에 리뷰 등록 중..."):
            try:
                if has_violations:
                    comment_url = bot.request_changes(pr_url, review_text)
                    st.warning(
                        f"⚠️ 위반 사항이 발견되어 **Request Changes**로 등록됐습니다. "
                        f"[→ 리뷰 확인]({comment_url})"
                    )
                else:
                    comment_url = bot.approve_pr(pr_url)
                    st.success(
                        f"✅ 위반 없음 — PR이 **Approve** 됐습니다! "
                        f"[→ 리뷰 확인]({comment_url})"
                    )
            except Exception as e:
                st.error(f"❌ 리뷰 등록 오류: {e}")
                st.stop()

        st.divider()

        st.subheader("📋 등록된 리뷰 코멘트")
        st.markdown(review_text)

        if retrieved_docs:
            with st.expander(f"📚 RAG 참조 문서 ({len(retrieved_docs)}건)"):
                for doc in retrieved_docs:
                    meta = doc.metadata
                    st.markdown(
                        f"**`{meta.get('id', 'N/A')}`** "
                        f"| {meta.get('source_type', '')} "
                        f"| 품질: `{meta.get('status', '')}`"
                    )
                    st.caption(doc.page_content[:200] + "...")
                    if meta.get("depends_on"):
                        st.caption(f"의존성: {meta['depends_on']}")
                    st.divider()


# ===========================================================================
# 탭 2: 지식 베이스 관리
# ===========================================================================
with tab_kb:
    from src.ingestion import upsert_document, delete_document, list_documents

    st.subheader("📖 사내 지식 베이스 관리")
    st.caption("RAG 검색에 사용되는 사내 기술 표준 문서를 추가·수정·삭제합니다.")

    # session_state 초기화
    if "edit_doc" not in st.session_state:
        st.session_state["edit_doc"] = None

    # -----------------------------------------------------------------------
    # 문서 추가 / 수정 폼
    # -----------------------------------------------------------------------
    edit_doc = st.session_state["edit_doc"]
    is_edit_mode = edit_doc is not None

    form_title = f"✏️ 문서 수정 중: `{edit_doc['id']}`" if is_edit_mode else "➕ 새 문서 추가"
    with st.expander(form_title, expanded=is_edit_mode):
        source_options = ["confluence", "jira", "pr_history"]
        status_options = ["verified", "legacy"]

        with st.form("kb_upsert_form", clear_on_submit=True):
            col1, col2 = st.columns(2)
            with col1:
                new_id = st.text_input(
                    "문서 ID *",
                    value=edit_doc["id"] if is_edit_mode else "",
                    placeholder="CONF-NEW-001",
                    disabled=is_edit_mode,
                    help="수정 모드에서는 ID를 변경할 수 없습니다." if is_edit_mode else "고유 식별자",
                )
                new_source = st.selectbox(
                    "출처 유형 *",
                    source_options,
                    index=source_options.index(edit_doc["source_type"]) if is_edit_mode and edit_doc["source_type"] in source_options else 0,
                )
                new_lang = st.text_input(
                    "언어 (선택)",
                    value=edit_doc.get("language", "") if is_edit_mode else "",
                    placeholder="java / proC / python ...",
                    help="해당 문서가 적용되는 개발 언어",
                )
            with col2:
                new_status = st.selectbox(
                    "문서 상태 *",
                    status_options,
                    index=status_options.index(edit_doc["status"]) if is_edit_mode and edit_doc["status"] in status_options else 0,
                    help="verified: 현재 유효한 표준 / legacy: 과거 이슈",
                )
                new_depends = st.text_input(
                    "의존성 (선택)",
                    value=edit_doc.get("depends_on", "") if is_edit_mode else "",
                    placeholder="ModuleA,ModuleB",
                    help="관련 모듈을 쉼표(,)로 구분하여 입력",
                )
                new_category = st.text_input(
                    "카테고리 (선택)",
                    value=edit_doc.get("category", "") if is_edit_mode else "",
                    placeholder="코딩스타일 / DB/JDBC / 보안 ...",
                    help="문서 분류 카테고리",
                )
            new_content = st.text_area(
                "문서 내용 *",
                value=edit_doc["content"] if is_edit_mode else "",
                placeholder="표준 또는 이슈 내용을 입력하세요...",
                height=150,
            )

            col_save, col_cancel = st.columns([3, 1])
            with col_save:
                save_btn = st.form_submit_button(
                    "💾 수정 저장" if is_edit_mode else "💾 저장",
                    use_container_width=True,
                )
            with col_cancel:
                cancel_btn = st.form_submit_button("✖ 취소", use_container_width=True)

        if cancel_btn:
            st.session_state["edit_doc"] = None
            st.rerun()

        if save_btn:
            doc_id = edit_doc["id"] if is_edit_mode else new_id.strip()
            if not doc_id or not new_content.strip():
                st.error("문서 ID와 내용은 필수입니다.")
            else:
                depends_list = (
                    [d.strip() for d in new_depends.split(",") if d.strip()]
                    if new_depends.strip()
                    else []
                )
                try:
                    with st.spinner("저장 중..."):
                        upsert_document(
                            {
                                "id": doc_id,
                                "source_type": new_source,
                                "status": new_status,
                                "depends_on": depends_list,
                                "language": new_lang.strip(),
                                "category": new_category.strip(),
                                "content": new_content.strip(),
                            }
                        )
                    st.success(f"✅ 문서 `{doc_id}` {'수정' if is_edit_mode else '저장'} 완료!")
                    st.session_state["edit_doc"] = None
                    st.rerun()
                except Exception as e:
                    st.error(f"❌ 저장 실패: {e}")

    st.divider()

    # -----------------------------------------------------------------------
    # 등록된 문서 목록
    # -----------------------------------------------------------------------
    st.subheader("📋 등록된 문서 목록")

    try:
        with st.spinner("문서 목록 불러오는 중..."):
            docs = list_documents()
    except Exception as e:
        st.error(f"❌ 문서 목록 조회 실패: {e}")
        docs = []

    if not docs:
        st.info("등록된 문서가 없습니다. 위 폼에서 문서를 추가해주세요.")
    else:
        # 검색 및 필터
        search_query = st.text_input(
            "🔎 문서 검색",
            placeholder="ID 또는 내용 키워드로 검색...",
            key="kb_search",
        )
        col_filter1, col_filter2, col_filter3, col_filter4 = st.columns(4)
        with col_filter1:
            filter_lang = st.selectbox(
                "언어 필터",
                ["전체", "java", "proC"],
                key="filter_lang",
            )
        with col_filter2:
            # 선택된 언어에 맞는 카테고리 목록 동적 생성
            all_categories = sorted({d.get("category", "") for d in docs if d.get("category")})
            lang_categories = sorted({
                d.get("category", "") for d in docs
                if d.get("category") and (filter_lang == "전체" or d.get("language") == filter_lang)
            })
            filter_category = st.selectbox(
                "카테고리 필터",
                ["전체"] + lang_categories,
                key="filter_category",
            )
        with col_filter3:
            filter_source = st.selectbox(
                "출처 필터",
                ["전체", "confluence", "jira", "pr_history"],
                key="filter_source",
            )
        with col_filter4:
            filter_status = st.selectbox(
                "상태 필터",
                ["전체", "verified", "legacy"],
                key="filter_status",
            )

        search_lower = search_query.strip().lower()
        filtered = [
            d for d in docs
            if (filter_lang == "전체" or d.get("language", "") == filter_lang)
            and (filter_category == "전체" or d.get("category", "") == filter_category)
            and (filter_source == "전체" or d["source_type"] == filter_source)
            and (filter_status == "전체" or d["status"] == filter_status)
            and (
                not search_lower
                or search_lower in d["id"].lower()
                or search_lower in d["content"].lower()
                or search_lower in d.get("depends_on", "").lower()
            )
        ]

        st.caption(f"총 {len(docs)}개 문서 | 필터 결과: {len(filtered)}개")
        st.divider()

        for doc in filtered:
            status_badge = "🟢" if doc["status"] == "verified" else "🟡"
            with st.container():
                col_info, col_edit, col_del = st.columns([5, 1, 1])
                with col_info:
                    lang_badge = f"`{doc.get('language', '')}`  " if doc.get("language") else ""
                    cat_badge = f"`{doc.get('category', '')}`  " if doc.get("category") else ""
                    st.markdown(
                        f"{status_badge} **`{doc['id']}`** "
                        f"| {lang_badge}{cat_badge}"
                        f"| `{doc['source_type']}` "
                        f"| `{doc['status']}`"
                    )
                    content_preview = doc["content"][:200] + ("..." if len(doc["content"]) > 200 else "")
                    # 검색어 강조 표시
                    if search_lower and search_lower in content_preview.lower():
                        idx = content_preview.lower().find(search_lower)
                        highlighted = (
                            content_preview[:idx]
                            + f"**:orange[{content_preview[idx:idx+len(search_lower)]}]**"
                            + content_preview[idx+len(search_lower):]
                        )
                        st.caption(highlighted)
                    else:
                        st.caption(content_preview)
                    if doc.get("depends_on"):
                        st.caption(f"의존성: `{doc['depends_on']}`")
                with col_edit:
                    if st.button("✏️", key=f"edit_{doc['id']}", help=f"{doc['id']} 수정"):
                        st.session_state["edit_doc"] = doc
                        st.rerun()
                with col_del:
                    if st.button("🗑️", key=f"del_{doc['id']}", help=f"{doc['id']} 삭제"):
                        try:
                            delete_document(doc["id"])
                            if st.session_state.get("edit_doc", {}) and st.session_state["edit_doc"].get("id") == doc["id"]:
                                st.session_state["edit_doc"] = None
                            st.success(f"삭제 완료: `{doc['id']}`")
                            st.rerun()
                        except Exception as e:
                            st.error(f"❌ 삭제 실패: {e}")
                st.divider()
