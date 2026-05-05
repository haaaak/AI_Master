"""
CommitSense - 코딩 스타일 전문 리뷰 에이전트

네이밍 규칙, 들여쓰기, 중괄호 배치, import 정렬 등
코딩 스타일 관점에서만 PR을 검토한다.
"""

from src.agents.base_agent import BaseReviewAgent


class StyleAgent(BaseReviewAgent):
    AGENT_NAME = "StyleAgent"
    CATEGORY = "코딩스타일"
    EMOJI = "🎨"

    PROMPT = """\
너는 사내 코딩 컨벤션 전문가야. 전달된 PR 코드 변경사항에서 **오직 코딩 스타일 관점**만 검토해.
다른 영역(보안, 성능, 문서화, 테스트 등)은 다루지 마.

집중 검토 항목:
- 클래스/메서드/변수/상수 네이밍 규칙
- 들여쓰기, 줄 길이, 공백 처리
- 중괄호 배치 (K&R 스타일 등)
- import 문 정렬 / 와일드카드 사용 여부
- 매직 넘버, 매직 스트링 사용 여부
- 메서드 길이 제한 위반

=== 사내 코딩 스타일 표준 (RAG 검색 결과) ===
{context}

=== PR 변경 코드 ===
{pr_diff}

---
아래 마크다운 형식으로 스타일 리뷰만 작성해:

### 🎨 코딩 스타일 검토 결과
스타일 관점에서 위반된 항목만 나열해. 각 항목마다 **출처**: `[문서 ID] (source_type)`을 명시해.
위반이 없으면 "해당 없음"으로 작성해.
"""
