"""Security-hardened workspace loader for ZIP and Git repository projects."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from base64 import b64encode
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote, unquote, urlparse

import httpx

from app.models.project import Project
from app.services.archive import MAX_ARCHIVE_BYTES, ArchiveError, extract_zip
from app.services.git_ssh_service import GitSSHOperations, run_git_clone
from app.utils.async_utils import prepare_in_thread
from app.utils.repo_utils import parse_repository_url

logger = logging.getLogger(__name__)


def validate_git_url(url: str) -> bool:
    """Validate that a Git repository URL uses a safe scheme and contains no shell metacharacters."""
    if not url:
        return False
    parsed = urlparse(url)
    allowed_schemes = {"http", "https", "git", "ssh", "git@"}
    if parsed.scheme and parsed.scheme not in allowed_schemes:
        return False
    dangerous_patterns = [";", "|", "&", "$(", "`", "\n", "\r", "\t"]
    return not any(pattern in url for pattern in dangerous_patterns)


def validate_branch_name(branch: str) -> bool:
    """Validate Git branch ref safety (prevents path traversal and flag injection)."""
    if not branch or len(branch) > 256:
        return False
    if not re.match(r"^[a-zA-Z0-9_\-\./]+$", branch):
        return False
    if ".." in branch or branch.startswith("/") or branch.endswith("/") or branch.startswith("-"):
        return False
    return True


async def load_project_workspace(
    project: Project,
    task_id: str,
    *,
    branch_name: Optional[str] = None,
    github_token: Optional[str] = None,
    gitlab_token: Optional[str] = None,
    gitea_token: Optional[str] = None,
    ssh_private_key: Optional[str] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    git_clone_fn: Callable[..., subprocess.CompletedProcess] = run_git_clone,
) -> str:
    """Materialize a project's ZIP archive or Git repository into an isolated task directory."""

    def check_cancelled() -> None:
        if cancel_check and cancel_check():
            raise asyncio.CancelledError("任务已取消")

    base_path = f"/tmp/deepaudit/{task_id}"
    if os.path.exists(base_path):
        shutil.rmtree(base_path)
    os.makedirs(base_path, exist_ok=True)
    check_cancelled()

    if project.source_type == "zip":
        from app.services.zip_storage import load_project_zip

        zip_path = await load_project_zip(project.id)
        if not zip_path or not os.path.exists(zip_path):
            raise RuntimeError(f"项目 ZIP 文件不存在: {project.id}")
        try:
            check_cancelled()
            with zipfile.ZipFile(zip_path, "r") as zip_ref:
                await prepare_in_thread(extract_zip, zip_ref, base_path)
            logger.info("Extracted ZIP project %s to %s", project.id, base_path)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("Failed to extract ZIP %s: %s", zip_path, exc)
            raise RuntimeError(f"无法解压项目文件: {exc}") from exc

    elif project.source_type == "repository" and project.repository_url:
        repo_url = project.repository_url
        repo_type = project.repository_type or "other"
        if not validate_git_url(repo_url):
            raise RuntimeError("无效的仓库 URL")

        is_ssh_url = GitSSHOperations.is_ssh_url(repo_url)
        repo_info = None
        origin = ""
        url_credentials = None
        if not is_ssh_url and repo_type in ("github", "gitlab", "gitea"):
            repo_info = parse_repository_url(repo_url, repo_type)
            origin = repo_info["server_url"]
            parsed = urlparse(repo_url)
            if parsed.username is not None:
                url_credentials = f"{unquote(parsed.username)}:{unquote(parsed.password or '')}"
            repo_url = parsed._replace(netloc=urlparse(origin).netloc).geturl()

        branches_to_try: list[str] = []
        if branch_name:
            if not validate_branch_name(branch_name):
                raise RuntimeError(f"无效的分支名称: {branch_name}")
            branches_to_try.append(branch_name)
        elif project.default_branch and validate_branch_name(project.default_branch):
            branches_to_try.append(project.default_branch)
        if not branch_name:
            for fallback in ("main", "master"):
                if fallback not in branches_to_try:
                    branches_to_try.append(fallback)

        download_success = False
        last_error = ""

        # Strategy 1: direct archive download (fast, avoids git overhead)
        if repo_info and repo_type in ("github", "gitlab"):
            for branch in branches_to_try:
                check_cancelled()
                if os.path.exists(base_path) and os.listdir(base_path):
                    shutil.rmtree(base_path)
                os.makedirs(base_path, exist_ok=True)

                if repo_type == "github":
                    owner, repo = repo_info["owner"], repo_info["repo"]
                    zip_url = f"https://github.com/{owner}/{repo}/archive/refs/heads/{branch}.zip"
                    headers = {"Authorization": f"token {github_token}"} if github_token else {}
                else:
                    project_path = quote(repo_info["project_path"], safe="")
                    zip_url = f"{origin}/api/v4/projects/{project_path}/repository/archive.zip?sha={branch}"
                    headers = {"PRIVATE-TOKEN": gitlab_token} if gitlab_token else {}

                zip_temp_path: Optional[str] = None
                try:
                    with tempfile.NamedTemporaryFile(
                        prefix="deepaudit-repo-", suffix=".zip", delete=False
                    ) as tmp:
                        zip_temp_path = tmp.name

                    async with httpx.AsyncClient(timeout=60.0, follow_redirects=False) as client:
                        request = client.build_request("GET", zip_url, headers=headers)
                        resp = await client.send(request, stream=True)
                        try:
                            redirect = resp.next_request
                            if (
                                repo_type == "github"
                                and redirect is not None
                                and redirect.url.scheme == "https"
                                and redirect.url.host == "codeload.github.com"
                                and redirect.url.port is None
                                and not redirect.url.userinfo
                            ):
                                await resp.aclose()
                                resp = await client.send(
                                    client.build_request("GET", redirect.url), stream=True
                                )
                            if resp.status_code != 200:
                                last_error = f"HTTP {resp.status_code}"
                                continue
                            received = 0
                            with open(zip_temp_path, "wb") as target:
                                async for chunk in resp.aiter_bytes(64 * 1024):
                                    received += len(chunk)
                                    if received > MAX_ARCHIVE_BYTES:
                                        raise ArchiveError("仓库压缩包超过 500 MB 上限")
                                    target.write(chunk)
                        finally:
                            await resp.aclose()

                    check_cancelled()
                    with zipfile.ZipFile(zip_temp_path, "r") as zip_ref:
                        await prepare_in_thread(extract_zip, zip_ref, base_path)
                    download_success = True
                    break
                except (ArchiveError, asyncio.CancelledError):
                    raise
                except Exception as exc:
                    last_error = str(exc)
                    logger.warning("ZIP archive download failed (branch %s): %s", branch, exc)
                finally:
                    if zip_temp_path:
                        Path(zip_temp_path).unlink(missing_ok=True)

        # Strategy 2: shallow git clone with origin-scoped auth headers
        if not download_success:
            try:
                git_check = subprocess.run(
                    ["git", "--version"], capture_output=True, text=True, timeout=10
                )
                if git_check.returncode != 0:
                    raise RuntimeError("Git 未安装，无法克隆仓库。")
            except FileNotFoundError as exc:
                raise RuntimeError("Git 未安装，无法克隆仓库。") from exc
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("Git 检测超时") from exc

            git_command = ["git"]
            git_env = None
            if repo_info:
                git_command += ["-c", "http.followRedirects=false"]
                credentials = {
                    "github": f"x-access-token:{github_token}" if github_token else None,
                    "gitlab": f"oauth2:{gitlab_token}" if gitlab_token else None,
                    "gitea": f"{gitea_token}:" if gitea_token else None,
                }
                credential = credentials[repo_type] or url_credentials
                if credential:
                    basic = b64encode(credential.encode()).decode("ascii")
                    git_env = {**os.environ, "DEEPAUDIT_GIT_AUTH": f"Authorization: Basic {basic}"}
                    git_command.append(f"--config-env=http.{origin}/.extraHeader=DEEPAUDIT_GIT_AUTH")

            for branch in branches_to_try:
                check_cancelled()
                if os.path.exists(base_path) and os.listdir(base_path):
                    shutil.rmtree(base_path)
                    os.makedirs(base_path, exist_ok=True)
                try:
                    if is_ssh_url and ssh_private_key:
                        res = await prepare_in_thread(
                            GitSSHOperations.clone_repo_with_ssh,
                            repo_url,
                            ssh_private_key,
                            base_path,
                            branch,
                        )
                        if res.get("success"):
                            download_success = True
                            break
                        last_error = res.get("message", "SSH 克隆失败")
                    else:
                        res = await prepare_in_thread(
                            git_clone_fn,
                            [*git_command, "clone", "--depth", "1", "--branch", branch, repo_url, base_path],
                            env=git_env,
                            timeout=120,
                        )
                        if res.returncode == 0:
                            download_success = True
                            break
                        last_error = res.stderr or ""
                except subprocess.TimeoutExpired:
                    last_error = f"克隆分支 {branch} 超时"
                except asyncio.CancelledError:
                    raise

            if not download_success and not branch_name:
                check_cancelled()
                if os.path.exists(base_path) and os.listdir(base_path):
                    shutil.rmtree(base_path)
                    os.makedirs(base_path, exist_ok=True)
                try:
                    if is_ssh_url and ssh_private_key:
                        res = await prepare_in_thread(
                            GitSSHOperations.clone_repo_with_ssh,
                            repo_url,
                            ssh_private_key,
                            base_path,
                        )
                        if res.get("success"):
                            download_success = True
                        else:
                            last_error = res.get("message", "SSH 克隆失败")
                    else:
                        res = await prepare_in_thread(
                            git_clone_fn,
                            [*git_command, "clone", "--depth", "1", repo_url, base_path],
                            env=git_env,
                            timeout=120,
                        )
                        if res.returncode == 0:
                            download_success = True
                        else:
                            last_error = res.stderr or ""
                except subprocess.TimeoutExpired:
                    last_error = "克隆超时"
                except asyncio.CancelledError:
                    raise

        if not download_success:
            if "Authentication failed" in last_error or "401" in last_error:
                raise RuntimeError("认证失败，请检查 GitHub/GitLab Token 配置")
            if "not found" in last_error.lower() or "404" in last_error:
                raise RuntimeError("仓库不存在或无访问权限")
            if "Could not resolve host" in last_error:
                raise RuntimeError("无法解析主机名，请检查网络连接")
            if "Permission denied" in last_error or "403" in last_error:
                raise RuntimeError("无访问权限，请检查仓库权限或 Token")
            raise RuntimeError(f"克隆仓库失败: {last_error[:200]}")

    if not os.listdir(base_path):
        raise RuntimeError(f"项目目录为空，可能是克隆/解压失败: {base_path}")

    items = os.listdir(base_path)
    real_items = [item for item in items if item not in {"__MACOSX", ".DS_Store"}]
    if ".git" not in items and len(real_items) == 1:
        single_item = os.path.join(base_path, real_items[0])
        if not os.path.islink(single_item) and os.path.isdir(single_item):
            base_path = single_item

    return base_path


def cleanup_workspace(task_id: str) -> None:
    """Remove the temporary workspace directory created for a task."""
    shutil.rmtree(Path("/tmp/deepaudit") / task_id, ignore_errors=True)
