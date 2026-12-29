"""
仓库扫描服务 - 支持 GitHub、GitLab、Gitea、Bitbucket 和 Gitblit 仓库扫描
"""

import asyncio
import json
import math
import subprocess
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urljoin, urlparse

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

# isort: split
from app.core.config import settings
from app.core.permissions import ProjectPermission, user_has_project_permission_by_id
from app.models.audit import AuditIssue, AuditTask, source_position
from app.models.project import Project
from app.services.git_ssh_service import (
    CheckoutFile,
    GitSSHOperations,
    is_valid_branch_name,
    read_checkout_files,
    run_git_clone,
    run_git_remote,
    ssh_key_environment,
)
from app.services.llm.service import LLMService, OutputLimitError
from app.services.llm.types import FatalLLMError
from app.utils.async_utils import prepare_in_thread
from app.utils.file_extensions import (
    TEXT_EXTENSIONS as TEXT_EXTENSIONS,
)
from app.utils.file_extensions import (
    get_language_from_path,
    is_text_file,
)
from app.utils.git_transport import git_http_client, gitblit_http_remote, validate_git_url
from app.utils.repo_utils import (
    bitbucket_api_base,
    bitbucket_auth_header,
    parse_repository_url,
    repository_token,
    trusted_repository_origin,
)


def get_analysis_config(user_config: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    获取分析配置参数（优先使用用户配置，然后使用系统配置）

    Returns:
        包含以下字段的字典:
        - max_analyze_files: 最大分析文件数
        - llm_concurrency: LLM 并发数
        - llm_gap_ms: LLM 请求间隔（毫秒）
    """
    other_config = {
        k: v for k, v in (user_config or {}).get("otherConfig", {}).items() if v is not None
    }

    return {
        "max_analyze_files": other_config.get("maxAnalyzeFiles", settings.MAX_ANALYZE_FILES),
        "llm_concurrency": other_config.get("llmConcurrency", settings.LLM_CONCURRENCY),
        "llm_gap_ms": other_config.get("llmGapMs", settings.LLM_GAP_MS),
    }


# 排除的目录和文件模式
EXCLUDE_PATTERNS = [
    "node_modules/",
    "vendor/",
    "dist/",
    "build/",
    ".git/",
    "__pycache__/",
    ".pytest_cache/",
    "coverage/",
    ".nyc_output/",
    ".vscode/",
    ".idea/",
    ".vs/",
    "target/",
    "out/",
    "__MACOSX/",
    ".DS_Store",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    ".min.js",
    ".min.css",
]


def should_exclude(path: str, exclude_patterns: list[str] = None) -> bool:
    """检查是否应该排除该文件"""
    all_patterns = EXCLUDE_PATTERNS + (exclude_patterns or [])
    # 源映射按文件后缀判断，包目录和文件名都可能含有 ".mapper"。
    return path.endswith(".map") or any(pattern in path for pattern in all_patterns)


class TaskControlManager:
    """任务控制管理器 - 用于取消运行中的任务"""

    def __init__(self):
        self._cancel_events: dict[str, asyncio.Event] = {}
        self._active_tasks: set = set()

    def start_task(self, task_id: str):
        self._active_tasks.add(task_id)

    def is_active(self, task_id: str) -> bool:
        return task_id in self._active_tasks

    def cancel_task(self, task_id: str):
        """取消任务"""
        self._cancel_events.setdefault(task_id, asyncio.Event()).set()
        print(f"🛑 任务 {task_id} 已标记为取消")

    def is_cancelled(self, task_id: str) -> bool:
        """检查任务是否被取消"""
        event = self._cancel_events.get(task_id)
        return event is not None and event.is_set()

    async def wait_cancelled(self, task_id: str):
        await self._cancel_events.setdefault(task_id, asyncio.Event()).wait()

    def cleanup_task(self, task_id: str):
        """清理已完成任务的控制状态"""
        self._cancel_events.pop(task_id, None)
        self._active_tasks.discard(task_id)


# 全局任务控制器
task_control = TaskControlManager()


async def github_api(url: str, token: str = None) -> Any:
    """调用GitHub API"""
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    async with git_http_client(timeout=30) as client:
        response = await client.get(url, headers=headers)
        if response.status_code == 403:
            raise Exception("GitHub API 403：请配置 GITHUB_TOKEN 或确认仓库权限/频率限制")
        if response.status_code == 404:
            raise FileNotFoundError("GitHub API 404")
        if response.status_code != 200:
            raise Exception(f"GitHub API {response.status_code}: {url}")
        return response.json()


async def gitea_api(url: str, token: str = None) -> Any:
    """调用Gitea API"""
    trusted_repository_origin(url, "gitea")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"token {token}"

    async with git_http_client(timeout=30) as client:
        response = await client.get(url, headers=headers)
        if response.status_code == 401:
            raise Exception("Gitea API 401：请配置 GITEA_TOKEN 或确认仓库权限")
        if response.status_code == 403:
            raise Exception("Gitea API 403：请确认仓库权限/频率限制")
        if response.status_code == 404:
            raise FileNotFoundError("Gitea API 404")
        if response.status_code != 200:
            raise Exception(f"Gitea API {response.status_code}: {url}")
        return response.json()


async def gitlab_api(url: str, token: str = None) -> Any:
    """调用GitLab API"""
    trusted_repository_origin(url, "gitlab")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["PRIVATE-TOKEN"] = token

    async with git_http_client(timeout=30) as client:
        response = await client.get(url, headers=headers)
        if response.status_code == 401:
            raise Exception("GitLab API 401：请配置 GITLAB_TOKEN 或确认仓库权限")
        if response.status_code == 403:
            raise Exception("GitLab API 403：请确认仓库权限/频率限制")
        if response.status_code == 404:
            raise FileNotFoundError("GitLab API 404")
        if response.status_code != 200:
            raise Exception(f"GitLab API {response.status_code}: {url}")
        return response.json()


class ScanInputError(ValueError):
    """Actionable scanner error suitable for the task owner."""


class ListingTruncatedError(ScanInputError):
    """列表超过页数上限、结果不完整。

    单独的类型让扫描能区分它和"分支不存在"：后者可以降级到其他分支，
    而前者说明分支存在只是太大，换分支会扫描错误的代码。
    """


MAX_LIST_PAGES = 500


async def fetch_all_pages(
    api_func: Callable[..., Awaitable[Any]],
    url: str,
    token: str | None = None,
    per_page_param: str = "per_page",
    per_page: int = 100,
    max_pages: int = MAX_LIST_PAGES,
) -> list[Any]:
    """逐页请求列表接口，直到返回空页（GitHub/GitLab/Gitea 列表接口每次只返回一页）

    达到 max_pages 后仍有数据时抛出异常，而不是返回不完整的列表。
    """
    items: list[Any] = []
    sep = "&" if "?" in url else "?"
    previous = None

    for page in range(1, max_pages + 2):
        try:
            data = await api_func(f"{url}{sep}{per_page_param}={per_page}&page={page}", token)
        except FileNotFoundError as exc:
            if page == 1:
                raise
            raise ListingTruncatedError("无法取得后续分页，列表不完整") from exc
        if not isinstance(data, list) or data == previous:
            raise ListingTruncatedError("分页响应无效，无法取得完整列表")
        if not data:
            return items
        if page > max_pages:
            break
        items.extend(data)
        previous = data

    raise ListingTruncatedError(f"列表超过 {max_pages} 页（每页 {per_page} 条），结果不完整")


def _check_bitbucket_api_url(url: str) -> None:
    base = httpx.URL(bitbucket_api_base())
    try:
        target = httpx.URL(url)
    except httpx.InvalidURL:
        raise ValueError("无效的 Bitbucket API 地址") from None
    if (
        target.scheme != base.scheme
        or target.netloc != base.netloc
        or target.userinfo
        or target.fragment
        or not target.path.startswith(base.path + "/")
    ):
        raise ValueError("Bitbucket API 地址与配置的来源不匹配")


async def bitbucket_api(url: str, token: str | None = None) -> Any:
    _check_bitbucket_api_url(url)
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = bitbucket_auth_header(token)
    async with git_http_client(timeout=30) as client:
        try:
            response = await client.get(url, headers=headers)
        except httpx.RequestError:
            raise ScanInputError("无法连接 Bitbucket API，请检查仓库来源和网络连接") from None
    if response.status_code == 404:
        raise FileNotFoundError("Bitbucket API 404")
    if response.status_code in (401, 403):
        raise RuntimeError(
            f"Bitbucket API {response.status_code}：请检查令牌、仓库权限或请求频率限制"
        )
    if response.status_code != 200:
        raise RuntimeError(f"Bitbucket API {response.status_code}")
    return response.json()


async def _bitbucket_values(url: str, token: str | None) -> list[dict]:
    items = []
    seen = set()
    for _ in range(MAX_LIST_PAGES):
        if url in seen:
            raise ListingTruncatedError("Bitbucket 分页链接重复，列表不完整")
        seen.add(url)
        try:
            page = await bitbucket_api(url, token)
        except FileNotFoundError as exc:
            if len(seen) == 1:
                raise
            raise ListingTruncatedError("无法取得 Bitbucket 后续分页，列表不完整") from exc
        if not isinstance(page, dict) or not isinstance(page.get("values"), list):
            raise ListingTruncatedError("Bitbucket 分页响应无效")
        items.extend(page["values"])
        next_url = page.get("next")
        if next_url is None:
            return items
        if not isinstance(next_url, str) or not next_url.strip():
            raise ListingTruncatedError("Bitbucket 分页链接无效")
        url = urljoin(url, next_url)
        _check_bitbucket_api_url(url)
    raise ListingTruncatedError(f"Bitbucket 列表超过 {MAX_LIST_PAGES} 页，结果不完整")


def _bitbucket_repository_api(repo_url: str) -> str:
    repo = parse_repository_url(repo_url, "bitbucket")
    return f"{repo['base_url']}/repositories/{repo['project_path']}"


async def get_bitbucket_branches(repo_url: str, token: str | None = None) -> list[str]:
    url = f"{_bitbucket_repository_api(repo_url)}/refs/branches?pagelen=100"
    return [branch["name"] for branch in await _bitbucket_values(url, token)]


async def get_bitbucket_files(
    repo_url: str,
    branch: str,
    token: str | None = None,
    exclude_patterns: list[str] | None = None,
) -> list[dict[str, str]]:
    source = f"{_bitbucket_repository_api(repo_url)}/src/{quote(branch, safe='')}/"
    entries = await _bitbucket_values(f"{source}?max_depth=10&pagelen=100", token)
    return [
        {"path": item["path"], "url": source + quote(item["path"])}
        for item in entries
        if item.get("type") == "commit_file"
        and is_text_file(item["path"])
        and not should_exclude(item["path"], exclude_patterns)
    ]


async def fetch_file_content(url: str, headers: dict[str, str] = None) -> str | None:
    """获取文件内容"""
    async with git_http_client(timeout=30) as client:
        try:
            response = await client.get(url, headers=headers or {})
            if response.status_code == 200:
                return response.text
        except Exception as e:
            print(f"获取文件内容失败: {url}, 错误: {e}")
    return None


async def get_github_branches(repo_url: str, token: str = None) -> list[str]:
    """获取GitHub仓库分支列表"""
    repo_info = parse_repository_url(repo_url, "github")
    owner, repo = repo_info["owner"], repo_info["repo"]

    branches_url = f"https://api.github.com/repos/{owner}/{repo}/branches"
    branches_data = await fetch_all_pages(github_api, branches_url, token)

    return [b["name"] for b in branches_data]


async def get_gitea_branches(repo_url: str, token: str = None) -> list[str]:
    """获取Gitea仓库分支列表"""
    repo_info = parse_repository_url(repo_url, "gitea")
    base_url = repo_info["base_url"]  # This is {base}/api/v1
    owner, repo = repo_info["owner"], repo_info["repo"]

    branches_url = f"{base_url}/repos/{owner}/{repo}/branches"
    branches_data = await fetch_all_pages(
        gitea_api, branches_url, token, per_page_param="limit", per_page=50
    )

    return [b["name"] for b in branches_data]


async def get_gitlab_branches(repo_url: str, token: str = None) -> list[str]:
    """获取GitLab仓库分支列表"""
    parsed = urlparse(repo_url)

    extracted_token = token
    if parsed.username:
        if parsed.username == "oauth2" and parsed.password:
            extracted_token = parsed.password
        elif parsed.username and not parsed.password:
            extracted_token = parsed.username

    repo_info = parse_repository_url(repo_url, "gitlab")
    base_url = repo_info["base_url"]
    project_path = quote(repo_info["project_path"], safe="")

    branches_url = f"{base_url}/projects/{project_path}/repository/branches"
    branches_data = await fetch_all_pages(gitlab_api, branches_url, extracted_token)

    return [b["name"] for b in branches_data]


async def get_gitblit_branches(
    repo_url: str, token: str = None, *, ssh_private_key: str = None
) -> list[str]:
    def list_heads():
        command = ["git", "ls-remote", "--heads"]
        if GitSSHOperations.is_ssh_url(repo_url):
            if not ssh_private_key:
                raise ValueError("请先配置 SSH 密钥")
            if not validate_git_url(repo_url, "gitblit"):
                raise ValueError("无效或未获授权的 Gitblit 仓库 URL")
            with ssh_key_environment(ssh_private_key) as env:
                return run_git_remote(command, repo_url, env=env, timeout=30)
        clone_url, env = gitblit_http_remote(repo_url, token)
        return run_git_remote(command, clone_url, env=env, timeout=30)

    try:
        result = await asyncio.to_thread(list_heads)
    except subprocess.TimeoutExpired:
        raise ValueError("读取 Gitblit 分支超时") from None
    if result.returncode:
        raise ValueError("无法读取 Gitblit 分支，请检查仓库地址与访问权限")
    prefix = "refs/heads/"
    refs = (line.partition("\t")[2] for line in result.stdout.splitlines())
    return [ref[len(prefix) :] for ref in refs if ref.startswith(prefix)]


async def get_gitblit_files(
    repo_url: str,
    branch: str,
    token: str = None,
    exclude_patterns: list[str] = None,
    *,
    cancel_check=None,
) -> list[CheckoutFile]:
    if not is_valid_branch_name(branch):
        raise ScanInputError("无效的 Gitblit 分支名")

    def clone_and_read(*, cancel_check):
        clone_url, env = gitblit_http_remote(repo_url, token)
        with tempfile.TemporaryDirectory(prefix="deepaudit_gitblit_") as directory:
            result = run_git_clone(
                ["git", "clone", "--depth", "1", "--branch", branch, "--", clone_url, directory],
                env=env,
                timeout=120,
                cancel_check=cancel_check,
            )
            if result.returncode:
                if "Remote branch" in result.stderr and "not found" in result.stderr:
                    raise FileNotFoundError("Gitblit 分支不存在")
                raise ScanInputError("无法克隆 Gitblit 仓库，请检查仓库地址与访问权限")
            return read_checkout_files(
                directory,
                exclude_patterns,
                max_file_size=settings.MAX_FILE_SIZE_BYTES,
                cancel_check=cancel_check,
            )

    try:
        return await prepare_in_thread(clone_and_read, cancel_check=cancel_check)
    except subprocess.TimeoutExpired:
        raise ScanInputError("克隆 Gitblit 仓库超时") from None


async def get_github_files(
    repo_url: str, branch: str, token: str = None, exclude_patterns: list[str] = None
) -> list[dict[str, str]]:
    """获取GitHub仓库文件列表"""
    # 解析仓库URL
    repo_info = parse_repository_url(repo_url, "github")
    owner, repo = repo_info["owner"], repo_info["repo"]

    # 获取仓库文件树
    tree_base = f"https://api.github.com/repos/{owner}/{repo}/git/trees"
    tree_data = await github_api(f"{tree_base}/{quote(branch, safe='')}?recursive=1", token)
    entries = tree_data["tree"]
    if tree_data.get("truncated"):
        entries = []
        pending = [("", tree_data["sha"])]
        while pending:
            prefix, sha = pending.pop()
            try:
                subtree = await github_api(f"{tree_base}/{quote(sha, safe='')}", token)
            except FileNotFoundError as exc:
                raise ListingTruncatedError("无法取得完整的文件树") from exc
            if subtree.get("truncated"):
                raise ListingTruncatedError(f"GitHub 目录列表不完整: {prefix or '/'}")
            for entry in subtree["tree"]:
                path = prefix + entry["path"]
                if entry["type"] == "tree":
                    if not should_exclude(path + "/", exclude_patterns):
                        pending.append((path + "/", entry["sha"]))
                else:
                    entries.append({**entry, "path": path})

    files = []
    for item in entries:
        if (
            item.get("type") == "blob"
            and is_text_file(item["path"])
            and not should_exclude(item["path"], exclude_patterns)
        ):
            size = item.get("size", 0)
            if size <= settings.MAX_FILE_SIZE_BYTES:
                files.append(
                    {
                        "path": item["path"],
                        "url": f"https://raw.githubusercontent.com/{owner}/{repo}/{quote(branch, safe='')}/{quote(item['path'])}",
                    }
                )

    return files


async def get_gitlab_files(
    repo_url: str, branch: str, token: str = None, exclude_patterns: list[str] = None
) -> list[dict[str, str]]:
    """获取GitLab仓库文件列表"""
    parsed = urlparse(repo_url)

    # 从URL中提取token（如果存在）
    extracted_token = token
    if parsed.username:
        if parsed.username == "oauth2" and parsed.password:
            extracted_token = parsed.password
        elif parsed.username and not parsed.password:
            extracted_token = parsed.username

    # 解析项目路径
    repo_info = parse_repository_url(repo_url, "gitlab")
    base_url = repo_info["base_url"]  # {base}/api/v4
    project_path = quote(repo_info["project_path"], safe="")

    # 获取仓库文件树
    tree_url = (
        f"{base_url}/projects/{project_path}/repository/tree?ref={quote(branch)}&recursive=true"
    )
    tree_data = await fetch_all_pages(gitlab_api, tree_url, extracted_token)

    files = []
    for item in tree_data:
        if (
            item.get("type") == "blob"
            and is_text_file(item["path"])
            and not should_exclude(item["path"], exclude_patterns)
        ):
            files.append(
                {
                    "path": item["path"],
                    "url": f"{base_url}/projects/{project_path}/repository/files/{quote(item['path'], safe='')}/raw?ref={quote(branch)}",
                    "token": extracted_token,
                }
            )

    return files


async def get_gitea_files(
    repo_url: str, branch: str, token: str = None, exclude_patterns: list[str] = None
) -> list[dict[str, str]]:
    """获取Gitea仓库文件列表"""
    repo_info = parse_repository_url(repo_url, "gitea")
    base_url = repo_info["base_url"]
    owner, repo = repo_info["owner"], repo_info["repo"]

    # Gitea tree API: GET /repos/{owner}/{repo}/git/trees/{sha}?recursive=1
    # 可以直接使用分支名作为sha
    tree_base = f"{base_url}/repos/{owner}/{repo}/git/trees"
    tree_data = await gitea_api(f"{tree_base}/{quote(branch, safe='')}?recursive=1", token)
    entries = list(tree_data["tree"] or [])
    if tree_data.get("truncated"):
        tree_url = f"{tree_base}/{quote(tree_data['sha'], safe='')}?recursive=1"
        expected = tree_data["total_count"]
        page = 1
        while tree_data.get("truncated"):
            page += 1
            try:
                tree_data = await gitea_api(f"{tree_url}&page={page}", token)
            except FileNotFoundError as exc:
                raise ListingTruncatedError("无法取得完整的文件树") from exc
            batch = tree_data["tree"]
            if not batch or tree_data.get("page") != page or len(entries) >= expected:
                raise ListingTruncatedError("Gitea 文件树分页不完整")
            entries.extend(batch)
        if len(entries) != expected:
            raise ListingTruncatedError("Gitea 文件树条目数量不一致")

    files = []
    for item in entries:
        # Gitea API returns 'type': 'blob' for files
        if (
            item.get("type") == "blob"
            and is_text_file(item["path"])
            and not should_exclude(item["path"], exclude_patterns)
        ):
            # 使用API raw endpoint: GET /repos/{owner}/{repo}/raw/{filepath}?ref={branch}
            files.append(
                {
                    "path": item["path"],
                    "url": f"{base_url}/repos/{owner}/{repo}/raw/{quote(item['path'])}?ref={quote(branch)}",
                    "token": token,  # 传递token以便fetch_file_content使用
                }
            )

    return files


def record_scan_failure(task, reason):
    try:
        config = json.loads(task.scan_config or "{}")
    except (ValueError, TypeError):
        config = {}
    config = config if isinstance(config, dict) else {}
    task.scan_config = json.dumps({**config, "failure": reason}, ensure_ascii=False)


def scan_quality(result):
    score = result.get("quality_score")
    if score is None:
        return None
    score = float(score)
    if not math.isfinite(score) or not 0 <= score <= 100:
        raise ValueError("无效质量评分")
    return score


async def analyze_scan_file(
    service, content, language, scan_config=None, db=None, *, request=None, user_id=None
):
    """Batch scans supply a paced request with any custom rules already loaded."""

    async def analyze(text):
        if request is not None:
            return await request(text, language)
        if scan_config and (
            scan_config.get("rule_set_id") or scan_config.get("prompt_template_id")
        ):
            extra = {"user_id": user_id} if user_id is not None else {}
            return await service.analyze_code_with_rules(
                text,
                language,
                rule_set_id=scan_config.get("rule_set_id"),
                prompt_template_id=scan_config.get("prompt_template_id"),
                db_session=db,
                **extra,
            )
        return await service.analyze_code(text, language)

    try:
        return await analyze(content)
    except OutputLimitError:
        lines = content.split("\n")
        midpoint = len(lines) // 2
        if not midpoint:
            raise
        # Retry each half once within the user's existing token limit.
        first = await analyze("\n".join(lines[:midpoint]))
        second = await analyze("\n".join(lines[midpoint:]))
        for issue in first["issues"]:
            issue["line"] = source_position(issue.get("line"), midpoint)
        for issue in second["issues"]:
            line = source_position(issue.get("line"), len(lines) - midpoint)
            issue["line"] = line + midpoint if line else None
        scores = [score for part in (first, second) if (score := scan_quality(part)) is not None]
        merged = {"issues": first["issues"] + second["issues"]}
        if scores:
            merged["quality_score"] = sum(scores) / len(scores)
        return merged


MAX_CONSECUTIVE_FAILURES = 5


class _ScanCancelled(Exception):
    pass


@dataclass(frozen=True)
class _ScanTotals:
    files: int = 0
    lines: int = 0
    issues: int = 0
    score_sum: float = 0
    scored_files: int = 0

    def with_file(self, lines, issues, score):
        return _ScanTotals(
            files=self.files + 1,
            lines=self.lines + lines,
            issues=self.issues + issues,
            score_sum=self.score_sum + (score or 0),
            scored_files=self.scored_files + (score is not None),
        )

    def update_task(self, task):
        task.scanned_files = self.files
        task.total_lines = self.lines
        task.issues_count = self.issues
        task.quality_score = self.score_sum / self.scored_files if self.scored_files else 100.0


async def _save_scan_file(db, task, totals, path, lines, result, issue_fields):
    issues = result.get("issues", [])
    for issue in issues:
        line = source_position(issue.get("line"), len(lines))
        db.add(
            AuditIssue(
                task_id=task.id,
                file_path=path,
                line_number=line,
                column_number=source_position(issue.get("column")),
                issue_type=issue.get("type", "maintainability"),
                severity=issue.get("severity", "low"),
                title=issue.get("title", "Issue"),
                suggestion=issue.get("suggestion"),
                status="open",
                **issue_fields(issue, lines, line),
            )
        )
    updated = totals.with_file(len(lines), len(issues), scan_quality(result))
    updated.update_task(task)
    await db.commit()
    return updated


async def run_file_scan(
    db: AsyncSession,
    task: AuditTask,
    files,
    analysis_config,
    service,
    scan_config,
    *,
    load_content,
    analyze_file,
    issue_fields,
    max_consecutive_failures=None,
):
    """Keep a bounded window of file jobs. Only the coordinator commits their results."""
    try:
        concurrency = max(1, min(int(analysis_config.get("llm_concurrency") or 1), 16))
    except (TypeError, ValueError, OverflowError):
        concurrency = 1
    gap = max(0, analysis_config["llm_gap_ms"]) / 1000
    task_id = task.id
    print(
        f"📊 任务 {task_id}: {len(files)} 个文件 (max_analyze_files={analysis_config['max_analyze_files']}, "
        f"llm_concurrency={concurrency}, llm_gap_ms={analysis_config['llm_gap_ms']})"
    )

    analyze = service.analyze_code
    if scan_config.get("rule_set_id") or scan_config.get("prompt_template_id"):
        analyze = await service.prepare_code_analysis(
            db,
            scan_config.get("rule_set_id"),
            scan_config.get("prompt_template_id"),
            user_id=task.created_by,
        )

    db_lock = asyncio.Lock()
    start_lock = asyncio.Lock()
    clock = asyncio.get_running_loop().time
    next_start = 0.0
    fatal_error = None
    stopping = False

    def check_status():
        if stopping or task_control.is_cancelled(task_id) or task.status == "cancelled":
            raise _ScanCancelled
        if fatal_error is not None:
            raise fatal_error

    async def refresh_status(*, for_update=False):
        await db.refresh(task, attribute_names=["status"], with_for_update=for_update)
        check_status()

    async def request(code, language):
        nonlocal next_start
        async with start_lock:
            delay = next_start - clock()
            if delay > 0:
                await asyncio.sleep(delay)
            async with db_lock:
                await refresh_status()
            next_start = clock() + gap
        return await analyze(code, language)

    async def scan_one(file_info):
        nonlocal fatal_error
        async with db_lock:
            await refresh_status()
        content = await load_content(file_info)
        if content is None:
            return None
        if not content.strip():
            print(f"⚠️ 文件内容为空，跳过: {file_info['path']}")
            return None
        try:
            result = await analyze_file(
                service, content, get_language_from_path(file_info["path"]), request=request
            )
        except FatalLLMError as exc:
            fatal_error = exc
            raise
        return content.split("\n"), result

    remaining = iter(files)
    pending = {}
    finished = asyncio.Queue(maxsize=concurrency + 1)
    cancellation = asyncio.create_task(task_control.wait_cancelled(task_id))
    cancellation.add_done_callback(finished.put_nowait)

    def start_next():
        file_info = next(remaining, None)
        if file_info is not None:
            job = asyncio.create_task(scan_one(file_info))
            pending[job] = file_info["path"]
            job.add_done_callback(finished.put_nowait)

    totals = _ScanTotals()
    failed_files = consecutive_failures = 0
    last_error = ""
    try:
        for _ in range(min(concurrency, len(files))):
            start_next()
        while pending:
            job = await finished.get()
            if job is cancellation:
                return
            async with db_lock:
                path = pending.pop(job)
                try:
                    outcome = job.result()
                    await refresh_status(for_update=outcome is not None)
                    if outcome is not None:
                        lines, result = outcome
                        totals = await _save_scan_file(
                            db, task, totals, path, lines, result, issue_fields
                        )
                        consecutive_failures = 0
                        print(f"📈 任务 {task_id}: 进度 {totals.files}/{len(files)} ({path})")
                except (_ScanCancelled, FatalLLMError):
                    raise
                except Exception as exc:
                    await db.rollback()
                    await db.refresh(task)
                    check_status()
                    failed_files += 1
                    last_error = (
                        str(exc) if isinstance(exc, OutputLimitError) else type(exc).__name__
                    )
                    consecutive_failures = (
                        0 if isinstance(exc, OutputLimitError) else consecutive_failures + 1
                    )
                    print(f"❌ 分析文件失败 ({path}): {exc}")
                    if (
                        max_consecutive_failures
                        and consecutive_failures >= max_consecutive_failures
                    ):
                        raise ScanInputError(
                            f"连续 {consecutive_failures} 个文件分析失败，最近一次错误为 {last_error}"
                        ) from exc
                check_status()
                start_next()

        async with db_lock:
            await db.refresh(task, with_for_update=True)
            check_status()
            totals.update_task(task)
            if failed_files:
                record_scan_failure(
                    task, f"{failed_files} 个文件分析失败，最近一次错误为 {last_error}"
                )
                if not totals.files:
                    task.quality_score = 0
            task.status = "failed" if failed_files else "completed"
            task.completed_at = datetime.now(UTC)
            await db.commit()
    except _ScanCancelled:
        return
    except FatalLLMError as exc:
        raise ScanInputError(str(exc)) from exc
    finally:
        # Let any status query finish before cancelling and joining the remaining I/O.
        stopping = True
        cancellation.cancel()
        async with db_lock:
            for job in pending:
                job.cancel()
        await asyncio.gather(cancellation, *pending, return_exceptions=True)


def _repo_issue_fields(issue, lines, line):
    snippet = issue.get("code_snippet")
    if not snippet or len(snippet.strip()) < 5:
        snippet = "\n".join(lines[max(0, line - 3) : line + 2]) if line else ""
    return {
        "message": issue.get("description") or issue.get("title", "Issue"),
        "code_snippet": snippet,
        "ai_explanation": issue.get("ai_explanation"),
    }


async def scan_repo_task(task_id: str, db_session_factory, user_config: dict = None):
    """
    后台仓库扫描任务

    Args:
        task_id: 任务ID
        db_session_factory: 数据库会话工厂
        user_config: 用户配置字典（包含llmConfig和otherConfig）
    """
    async with db_session_factory() as db:
        task = await db.get(AuditTask, task_id, with_for_update=True)
        if not task or task.status != "pending":
            return

        task_control.start_task(task_id)
        try:
            # 1. 更新状态为运行中
            task.status = "running"
            task.started_at = datetime.now(UTC)
            await db.commit()

            # 2. 获取项目信息并重新验证任务创建者的权限
            project = await db.get(Project, task.project_id)
            if not project:
                raise Exception("项目不存在")

            allowed, is_admin = await user_has_project_permission_by_id(
                db, project, task.created_by, ProjectPermission.SCAN
            )
            if not allowed:
                raise ScanInputError("无权扫描此项目")

            expected_target = (
                (user_config or {}).get("scan_config", {}).get("expected_source_target")
            )
            if isinstance(expected_target, dict):
                current_target = {
                    "source_type": getattr(project, "source_type", "repository"),
                    "repository_type": project.repository_type,
                    "repository_url": (project.repository_url or "").strip() or None,
                }
                if current_target != expected_target:
                    raise ScanInputError("项目仓库地址已变更，请重新发起扫描")

            llm_service = LLMService(user_config=user_config or {})

            # 检查项目类型 - 仅支持仓库类型项目
            source_type = getattr(project, "source_type", "repository")
            if source_type == "zip":
                raise Exception("ZIP类型项目请使用ZIP上传扫描接口")

            if not project.repository_url:
                raise Exception("仓库地址不存在")

            repo_url = project.repository_url
            branch = task.branch_name or project.default_branch or "main"
            repo_type = project.repository_type or "other"
            if not await asyncio.to_thread(validate_git_url, repo_url, repo_type):
                raise ScanInputError("无效或未获授权的仓库 URL")

            # 解析任务的排除模式
            import json as json_module

            task_exclude_patterns = []
            if task.exclude_patterns:
                try:
                    task_exclude_patterns = json_module.loads(task.exclude_patterns)
                except Exception:
                    pass

            print(
                f"🚀 开始扫描项目: {task.project_id}, 分支: {branch}, 类型: {repo_type}, 来源: {source_type}"
            )
            if task_exclude_patterns:
                print(f"📋 排除模式: {task_exclude_patterns}")

            # 3. 获取文件列表
            user_other_config = (user_config or {}).get("otherConfig", {})
            token = repository_token(repo_type, user_other_config, is_superuser=is_admin)

            # 获取SSH私钥（如果配置了）
            ssh_private_key = None
            if "sshPrivateKey" in user_other_config:
                from app.core.encryption import decrypt_sensitive_data

                ssh_private_key = decrypt_sensitive_data(user_other_config["sshPrivateKey"])

            files = []

            # 检查是否为SSH URL
            is_ssh_url = GitSSHOperations.is_ssh_url(repo_url)

            if is_ssh_url:
                # 使用SSH方式获取文件
                if not ssh_private_key:
                    raise Exception("仓库使用SSH URL，但未配置SSH密钥。请先生成并配置SSH密钥。")

                print(f"🔐 使用SSH方式访问仓库: {repo_url}")
                try:
                    files_with_content = await prepare_in_thread(
                        GitSSHOperations.get_repo_files_via_ssh,
                        repo_url,
                        ssh_private_key,
                        branch,
                        task_exclude_patterns,
                        max_file_size=settings.MAX_FILE_SIZE_BYTES
                        if repo_type == "gitblit"
                        else None,
                        cancel_check=lambda: task_control.is_cancelled(task_id),
                    )
                    # 转换为统一格式
                    files = [
                        {"path": f["path"], "content": f["content"]} for f in files_with_content
                    ]
                    actual_branch = branch
                    print(f"✅ 通过SSH成功获取 {len(files)} 个文件")
                except Exception as e:
                    raise Exception(f"SSH方式获取仓库文件失败: {str(e)}") from e
            else:
                # 使用API方式获取文件（原有逻辑）
                # 构建分支尝试顺序（分支降级机制）
                branches_to_try = [branch]
                requested_branch = json.loads(task.scan_config or "{}").get("branch_name")
                if not requested_branch:
                    for candidate in (project.default_branch, "main", "master"):
                        if candidate and candidate not in branches_to_try:
                            branches_to_try.append(candidate)

                actual_branch = branch  # 实际使用的分支
                last_error = None

                for try_branch in branches_to_try:
                    try:
                        print(f"🔄 尝试获取分支 {try_branch} 的文件列表...")
                        if repo_type == "github":
                            files = await get_github_files(
                                repo_url, try_branch, token, task_exclude_patterns
                            )
                        elif repo_type == "gitlab":
                            files = await get_gitlab_files(
                                repo_url, try_branch, token, task_exclude_patterns
                            )
                        elif repo_type == "gitea":
                            files = await get_gitea_files(
                                repo_url, try_branch, token, task_exclude_patterns
                            )
                        elif repo_type == "bitbucket":
                            files = await get_bitbucket_files(
                                repo_url, try_branch, token, task_exclude_patterns
                            )
                        elif repo_type == "gitblit":
                            files = await get_gitblit_files(
                                repo_url,
                                try_branch,
                                token,
                                task_exclude_patterns,
                                cancel_check=lambda: task_control.is_cancelled(task_id),
                            )
                        else:
                            raise Exception(
                                "不支持的仓库类型，仅支持 GitHub、GitLab、Gitea、Bitbucket 和 Gitblit 仓库"
                            )

                        if not files:
                            raise ScanInputError(f"分支 {try_branch} 中没有符合扫描条件的文件")
                        actual_branch = try_branch
                        break
                    except ScanInputError:
                        # 分支存在但文件列表不完整：不降级到其他分支，直接让扫描失败
                        raise
                    except Exception as e:
                        last_error = str(e)
                        print(f"⚠️ 获取分支 {try_branch} 失败: {last_error[:100]}")
                        if not isinstance(e, FileNotFoundError):
                            break

                if not files:
                    error_msg = "无法获取仓库文件，所有分支尝试均失败"
                    if last_error:
                        if "404" in last_error or "Not Found" in last_error:
                            error_msg = f"仓库或分支不存在: {branch}"
                        elif "401" in last_error or "403" in last_error:
                            error_msg = "无访问权限，请检查 Token 配置"
                        else:
                            error_msg = f"获取文件失败: {last_error[:100]}"
                    raise ScanInputError(
                        error_msg
                        if "获取文件失败:" not in error_msg
                        else "无法读取仓库，请检查仓库类型、受信任来源与访问权限"
                    )

            task.branch_name = actual_branch
            print(f"✅ 成功获取分支 {actual_branch} 的文件列表")

            # 获取分析配置（优先使用用户配置）
            analysis_config = get_analysis_config(user_config)
            max_analyze_files = analysis_config["max_analyze_files"]
            scan_config = (user_config or {}).get("scan_config", {})

            # 限制文件数量
            # 如果指定了特定文件，则只分析这些文件
            target_files = scan_config.get("file_paths", [])
            if target_files:
                print(f"🎯 指定分析 {len(target_files)} 个文件")
                files = [f for f in files if f["path"] in target_files]
                if not files:
                    raise ScanInputError("分支中未找到选定的文件")
            elif max_analyze_files > 0:
                files = files[:max_analyze_files]

            task.total_files = len(files)
            await db.commit()

            async def load_content(file_info):
                if is_ssh_url or repo_type == "gitblit":
                    content = file_info["content"]
                else:
                    headers = {}
                    file_token = file_info.get("token") or token
                    if repo_type == "gitlab" and file_token:
                        headers["PRIVATE-TOKEN"] = file_token
                    elif repo_type == "gitea" and file_token:
                        headers["Authorization"] = f"token {file_token}"
                    elif repo_type == "github" and token:
                        headers["Authorization"] = f"Bearer {token}"
                    elif repo_type == "bitbucket" and token:
                        _check_bitbucket_api_url(file_info["url"])
                        headers["Authorization"] = bitbucket_auth_header(token)
                    content = await fetch_file_content(file_info["url"], headers)

                if content is None:
                    raise ValueError("无法下载文件")
                limit = settings.MAX_FILE_SIZE_BYTES
                if len(content) > limit or len(content.encode("utf-8")) > limit:
                    print(f"⚠️ 文件太大，跳过: {file_info['path']}")
                    return None
                return content

            await run_file_scan(
                db,
                task,
                files,
                analysis_config,
                llm_service,
                scan_config,
                load_content=load_content,
                analyze_file=analyze_scan_file,
                issue_fields=_repo_issue_fields,
                max_consecutive_failures=MAX_CONSECUTIVE_FAILURES,
            )

        except asyncio.CancelledError:
            if not task_control.is_cancelled(task_id):
                raise
        except Exception as e:
            print(f"❌ 扫描失败: {e}")
            await db.rollback()
            await db.refresh(task, with_for_update=True)
            if task.status == "cancelled" or task_control.is_cancelled(task_id):
                return
            record_scan_failure(
                task, str(e) if isinstance(e, ScanInputError) else f"扫描中止（{type(e).__name__}）"
            )
            task.status = "failed"
            task.completed_at = datetime.now(UTC)
            await db.commit()
        finally:
            task_control.cleanup_task(task_id)
