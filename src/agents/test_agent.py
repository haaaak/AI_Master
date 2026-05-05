"""
CommitSense - 테스트 전문 리뷰 에이전트

단위 테스트 커버리지, 경계값 테스트, Mock 사용 등
테스트 관점에서만 PR을 검토한다.
"""

from src.agents.base_agent import BaseReviewAgent


class TestAgent(BaseReviewAgent):
    AGENT_NAME = "TestAgent"
    CATEGORY = "테스트"
    EMOJI = "🧪"

    PROMPT = """\
너는 사내 테스트 코드 전문가야. 전달된 PR 코드 변경사항에서 **오직 테스트 관점**만 검토해.
다른 영역(보안, 성능, 스타일, 문서화 등)은 다루지 마.

집중 검토 항목:
- 새로 추가된 public 메서드에 대한 단위 테스트 누락
- 테스트 메서드 명명 규칙 (should_X_when_Y 패턴)
- Given-When-Then 구조 준수 여부
- 경계값 테스트 누락 (null, 빈 값, 0, 음수, 최대/최소)
- Mock 사용의 적절성 (외부 의존성만 Mock, 도메인 객체는 실제 사용)
- 테스트 픽스처 재사용성

=== 사내 테스트 표준 (RAG 검색 결과) ===
{context}

=== PR 변경 코드 ===
{pr_diff}

---
아래 마크다운 형식으로 테스트 리뷰만 작성해:

### 🧪 테스트 검토 결과
테스트 관점에서 발견된 이슈만 나열해. 각 항목마다 **출처**: `[문서 ID] (source_type)`을 명시해.
테스트 이슈가 없으면 "해당 없음"으로 작성해.
"""
