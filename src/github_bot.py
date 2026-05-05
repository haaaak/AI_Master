"""
CommitSense - GitHub PR 연동 봇
PyGithub를 사용해 PR Diff 추출 및 리뷰 코멘트 등록을 담당한다.
"""

import re
from dataclasses import dataclass, field
from typing import ClassVar

from github import Github
from github.GithubException import GithubException


@dataclass
class PRDiff:
    """PR 변경사항 데이터 컨테이너."""
    pr_url: str
    title: str
    body: str
    author: str
    base_branch: str
    head_branch: str
    files: list[dict] = field(default_factory=list)

    # ── 파일 확장자 → language 메타데이터 매핑 (클래스 공용 상수) ────────
    _EXTENSION_TO_LANGUAGE: ClassVar[dict[str, str]] = {
        "java": "java",
        "kt": "java",
        "pc": "proC",
        "ec": "proC",
        "c": "proC",
        "h": "proC",
        "py": "python",
        "ts": "typescript",
        "tsx": "react",
        "jsx": "react",
        "js": "javascript",
        "go": "go",
        "rb": "ruby",
    }

    def detect_language(self) -> str:
        """
        변경 파일의 확장자를 기반으로 PR의 주요 개발 언어를 판단한다.

        가장 많이 등장하는 확장자를 기준으로 결정하며, 매핑되지 않은
        확장자는 무시한다. 매칭되는 언어가 전혀 없으면 빈 문자열을 반환한다.

        Returns:
            'java' / 'proC' / 'python' / 'react' / ... 또는 ''(미상)
        """
        from collections import Counter

        counts: Counter[str] = Counter()
        for f in self.files:
            filename: str = f.get("filename", "")
            if "." not in filename:
                continue
            ext = filename.rsplit(".", 1)[-1].lower()
            lang = self._EXTENSION_TO_LANGUAGE.get(ext)
            if lang:
                counts[lang] += 1

        if not counts:
            return ""
        return counts.most_common(1)[0][0]

    def to_review_text(self, max_patch_lines: int = 120) -> str:
        """LLM 입력용 텍스트 포맷으로 변환. 과도한 diff는 잘라낸다."""
        lines = [
            f"## PR 제목: {self.title}",
            f"**작성자**: {self.author} | "
            f"**브랜치**: `{self.head_branch}` → `{self.base_branch}`",
        ]
        if self.body:
            lines += ["", f"**PR 설명**:\n{self.body[:500]}"]

        lines += ["", "---", "### 변경 파일 목록"]
        for f in self.files:
            lines.append(
                f"- `{f['filename']}` ({f['status']}) "
                f"+{f['additions']} / -{f['deletions']}"
            )

        lines += ["", "---", "### 코드 변경 내용 (Diff)"]
        for f in self.files:
            patch = f.get("patch", "")
            if not patch:
                continue
            patch_lines = patch.splitlines()
            truncated = patch_lines[:max_patch_lines]
            suffix = (
                f"\n... (이하 {len(patch_lines) - max_patch_lines}줄 생략)"
                if len(patch_lines) > max_patch_lines
                else ""
            )
            lines += [
                f"\n#### {f['filename']}",
                "```diff",
                "\n".join(truncated) + suffix,
                "```",
            ]

        return "\n".join(lines)


class GitHubReviewBot:
    """
    GitHub PR에서 Diff를 추출하고 리뷰 코멘트를 등록하는 봇.

    Usage:
        bot = GitHubReviewBot(token="ghp_...")
        pr_diff = bot.extract_pr_diff("https://github.com/owner/repo/pull/42")
        comment_url = bot.post_review_comment(pr_diff.pr_url, "리뷰 내용")
    """

    _PR_URL_PATTERN = re.compile(
        r"github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/pull/(?P<number>\d+)"
    )

    def __init__(self, token: str) -> None:
        self._gh = Github(token)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def extract_pr_diff(self, pr_url: str) -> PRDiff:
        """
        PR URL을 파싱해 변경 내용(Diff)과 코드 스니펫을 추출한다.

        Args:
            pr_url: https://github.com/{owner}/{repo}/pull/{number} 형태

        Returns:
            PRDiff 데이터클래스 인스턴스

        Raises:
            ValueError: URL 형식이 맞지 않을 때
            GithubException: GitHub API 호출 실패 시
        """
        owner, repo_name, pr_number = self._parse_url(pr_url)
        repo = self._gh.get_repo(f"{owner}/{repo_name}")
        pr = repo.get_pull(pr_number)

        files: list[dict] = []
        for f in pr.get_files():
            files.append(
                {
                    "filename": f.filename,
                    "status": f.status,
                    "additions": f.additions,
                    "deletions": f.deletions,
                    "patch": f.patch or "",
                }
            )

        return PRDiff(
            pr_url=pr_url,
            title=pr.title,
            body=pr.body or "",
            author=pr.user.login,
            base_branch=pr.base.ref,
            head_branch=pr.head.ref,
            files=files,
        )

    def post_review_comment(self, pr_url: str, review_text: str) -> str:
        """
        AI 리뷰 결과를 PR의 Issue Comment로 등록한다.

        Args:
            pr_url: https://github.com/{owner}/{repo}/pull/{number} 형태
            review_text: 등록할 리뷰 마크다운 텍스트

        Returns:
            등록된 코멘트의 GitHub URL

        Raises:
            GithubException: GitHub API 호출 실패 시
        """
        owner, repo_name, pr_number = self._parse_url(pr_url)
        repo = self._gh.get_repo(f"{owner}/{repo_name}")
        pr = repo.get_pull(pr_number)

        header = (
            "## 🤖 CommitSense AI 코드 리뷰\n\n"
            "> 이 코멘트는 사내 기술 표준 RAG 검색을 기반으로 자동 생성됐습니다.\n\n"
            "---\n\n"
        )
        comment = pr.create_issue_comment(header + review_text)
        return comment.html_url

    def approve_pr(self, pr_url: str) -> str:
        """
        PR을 Approve(승인) 처리한다.

        위반 사항이 없을 때 호출되며, GitHub PR Review API의 APPROVE 이벤트를 사용한다.

        Args:
            pr_url: https://github.com/{owner}/{repo}/pull/{number} 형태

        Returns:
            생성된 리뷰의 GitHub URL

        Raises:
            GithubException: GitHub API 호출 실패 시
        """
        owner, repo_name, pr_number = self._parse_url(pr_url)
        repo = self._gh.get_repo(f"{owner}/{repo_name}")
        pr = repo.get_pull(pr_number)

        review = pr.create_review(
            body=(
                "## ✅ CommitSense AI 리뷰 통과\n\n"
                "> 사내 기술 표준 검토 결과, 표준 위반 사항이 발견되지 않았습니다.\n\n"
                "머지를 승인합니다. 🎉"
            ),
            event="APPROVE",
        )
        return review.html_url

    def request_changes(self, pr_url: str, review_text: str) -> str:
        """
        PR에 Request Changes(변경 요청)를 등록하여 머지를 차단한다.

        위반 사항이 있을 때 호출되며, GitHub PR Review API의 REQUEST_CHANGES 이벤트를 사용한다.
        Approve 전까지 머지 버튼이 비활성화된다.

        Args:
            pr_url: https://github.com/{owner}/{repo}/pull/{number} 형태
            review_text: 리뷰 내용 (위반 사항 포함)

        Returns:
            생성된 리뷰의 GitHub URL

        Raises:
            GithubException: GitHub API 호출 실패 시
        """
        owner, repo_name, pr_number = self._parse_url(pr_url)
        repo = self._gh.get_repo(f"{owner}/{repo_name}")
        pr = repo.get_pull(pr_number)

        header = (
            "## 🤖 CommitSense AI 코드 리뷰 — 변경 요청\n\n"
            "> 사내 기술 표준 검토 결과, 아래 위반 사항이 발견되었습니다. "
            "수정 후 재커밋하면 자동으로 재리뷰됩니다.\n\n"
            "---\n\n"
        )
        review = pr.create_review(
            body=header + review_text,
            event="REQUEST_CHANGES",
        )
        return review.html_url

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _parse_url(self, pr_url: str) -> tuple[str, str, int]:
        match = self._PR_URL_PATTERN.search(pr_url)
        if not match:
            raise ValueError(
                f"올바른 GitHub PR URL 형식이 아닙니다: {pr_url}\n"
                "예시: https://github.com/owner/repo/pull/42"
            )
        return match.group("owner"), match.group("repo"), int(match.group("number"))
