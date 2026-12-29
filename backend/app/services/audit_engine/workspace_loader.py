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
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

from app.models.project import Project
from app.services.archive import MAX_ARCHIVE_BYTES, ArchiveError, extract_zip
from app.services.git_ssh_service import GitSSHOperations, is_valid_branch_name, run_git_clone
from app.utils.async_utils import prepare_in_thread
from app.utils.git_transport import git_http_client, gitblit_http_remote, validate_git_url
from app.utils.repo_utils import basic_auth_header, bitbucket_git_credentials, parse_repository_url

logger = logging.getLogger(__name__)
_WORKSPACE_ROOT = Path("/tmp/deepaudit")


def _extract_workspace(archive, destination, with_fingerprint, *, cancel_check):
    digest = sha256()
    if with_fingerprint:
        archive.seek(0)
        while chunk := archive.read(1024 * 1024):
            if cancel_check():
                raise asyncio.CancelledError
            digest.update(chunk)
        archive.seek(0)
    with zipfile.ZipFile(archive, "r") as zip_ref:
        extract_zip(zip_ref, destination, cancel_check=cancel_check)
    return digest.hexdigest() if with_fingerprint else None


def workspace_fingerprint(root: Path) -> str:
    """Identify a checkout, or the contents of a directory supplied by a custom loader."""
    if (root / ".git").exists():
        head = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--verify", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout.strip()
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head):
            raise ValueError("Invalid Git HEAD")
        return head
    digest = sha256()
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            content = sha256(os.fsencode(os.readlink(path))).digest()
            kind = b"link"
        elif path.is_file():
            file_hash = sha256()
            with path.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    file_hash.update(chunk)
            content, kind = file_hash.digest(), b"file"
        else:
            continue
        digest.update(kind + b"\0" + os.fsencode(path.relative_to(root)) + b"\0" + content)
    return digest.hexdigest()


def _has_any_file(root: str) -> bool:
    return any(files for _, _, files in os.walk(root))


def validate_branch_name(branch: str) -> bool:
    """Validate Git branch ref safety (prevents path traversal and flag injection)."""
    return bool(branch and len(branch) <= 256 and branch.isascii() and is_valid_branch_name(branch))


async def load_project_workspace(
    project: Project,
    task_id: str,
    *,
    branch_name: str | None = None,
    github_token: str | None = None,
    gitlab_token: str | None = None,
    gitea_token: str | None = None,
    bitbucket_token: str | None = None,
    gitblit_token: str | None = None,
    ssh_private_key: str | None = None,
    cancel_check: Callable[[], bool] | None = None,
    git_clone_fn: Callable[..., subprocess.CompletedProcess] = run_git_clone,
    with_fingerprint: bool = False,
    workspace_id: str | None = None,
) -> str | tuple[str, str]:
    """Materialize a project's ZIP archive or Git repository into an isolated task directory."""

    def check_cancelled() -> None:
        if cancel_check and cancel_check():
            raise asyncio.CancelledError("任务已取消")

    base_path = f"{_WORKSPACE_ROOT}/{workspace_id or task_id}"
    if os.path.exists(base_path):
        shutil.rmtree(base_path)
    os.makedirs(base_path, exist_ok=True)
    check_cancelled()
    fingerprint = None

    if project.source_type == "zip":
        from app.services.zip_storage import open_project_zip

        try:
            check_cancelled()
            async with open_project_zip(project.id, project.owner_id) as archive:
                fingerprint = await prepare_in_thread(
                    _extract_workspace,
                    archive,
                    base_path,
                    with_fingerprint,
                    cancel_check=cancel_check,
                )
            logger.info("Extracted ZIP project %s to %s", project.id, base_path)
        except FileNotFoundError:
            raise RuntimeError(f"项目 ZIP 文件不存在: {project.id}") from None
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("Failed to extract ZIP for project %s: %s", project.id, exc)
            raise RuntimeError(f"无法解压项目文件: {exc}") from exc

    elif project.source_type == "repository" and project.repository_url:
        repo_url = project.repository_url
        repo_type = project.repository_type or "other"
        is_ssh_url = GitSSHOperations.is_ssh_url(repo_url)
        repo_info = None
        origin = ""
        url_credentials = None
        git_env = None
        if repo_url.lower().startswith(("http://", "https://")) and repo_type in (
            "github",
            "gitlab",
            "gitea",
            "bitbucket",
        ):
            repo_info = parse_repository_url(repo_url, repo_type)
        if repo_type == "gitblit" and not is_ssh_url:
            repo_url, git_env = await asyncio.to_thread(
                gitblit_http_remote, repo_url, gitblit_token
            )
        elif not await asyncio.to_thread(validate_git_url, repo_url, repo_type):
            raise RuntimeError("无效或未获授权的仓库 URL")
        if repo_type == "gitblit" and is_ssh_url and not ssh_private_key:
            raise RuntimeError("请先配置 SSH 密钥")
        if repo_info:
            origin = repo_info["server_url"]
            parsed = urlparse(repo_url)
            if parsed.username is not None:
                url_credentials = f"{unquote(parsed.username)}:{unquote(parsed.password or '')}"
            if repo_type == "bitbucket":
                repo_url = f"{origin}/{repo_info['project_path']}.git"
            else:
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

        # Pinned repository audits need the commit of the actual checkout. A branch
        # archive has no Git object database and its ZIP encoding can change.
        if not with_fingerprint and repo_info and repo_type in ("github", "gitlab"):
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

                zip_temp_path: str | None = None
                try:
                    with tempfile.NamedTemporaryFile(
                        prefix="deepaudit-repo-", suffix=".zip", delete=False
                    ) as tmp:
                        zip_temp_path = tmp.name

                    async with git_http_client(timeout=60.0) as client:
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
                    with open(zip_temp_path, "rb") as archive:
                        await prepare_in_thread(
                            _extract_workspace, archive, base_path, False, cancel_check=cancel_check
                        )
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
                git_check = await asyncio.to_thread(
                    subprocess.run, ["git", "--version"], capture_output=True, text=True, timeout=10
                )
                if git_check.returncode != 0:
                    raise RuntimeError("Git 未安装，无法克隆仓库。")
            except FileNotFoundError as exc:
                raise RuntimeError("Git 未安装，无法克隆仓库。") from exc
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("Git 检测超时") from exc

            git_command = ["git", "-c", "http.followRedirects=false"]
            if repo_info:
                credentials = {
                    "github": f"x-access-token:{github_token}" if github_token else None,
                    "gitlab": f"oauth2:{gitlab_token}" if gitlab_token else None,
                    "gitea": f"{gitea_token}:" if gitea_token else None,
                    "bitbucket": bitbucket_git_credentials(bitbucket_token)
                    if bitbucket_token
                    else None,
                }
                credential = credentials[repo_type] or url_credentials
                if credential:
                    git_env = {
                        **os.environ,
                        "DEEPAUDIT_GIT_AUTH": f"Authorization: {basic_auth_header(credential)}",
                    }
                    git_command.append(
                        f"--config-env=http.{origin}/.extraHeader=DEEPAUDIT_GIT_AUTH"
                    )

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
                            [
                                *git_command,
                                "clone",
                                "--depth",
                                "1",
                                "--branch",
                                branch,
                                "--",
                                repo_url,
                                base_path,
                            ],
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
                            [*git_command, "clone", "--depth", "1", "--", repo_url, base_path],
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
                raise RuntimeError("认证失败，请检查仓库凭据配置")
            if "not found" in last_error.lower() or "404" in last_error:
                raise RuntimeError("仓库不存在或无访问权限")
            if "Could not resolve host" in last_error:
                raise RuntimeError("无法解析主机名，请检查网络连接")
            if "Permission denied" in last_error or "403" in last_error:
                raise RuntimeError("无访问权限，请检查仓库权限或 Token")
            if repo_type == "bitbucket":
                # Remote Git errors can echo the Authorization header.
                raise RuntimeError("无法克隆 Bitbucket 仓库，请检查仓库地址、分支和访问权限")
            if repo_type == "gitblit":
                raise RuntimeError("Gitblit 克隆失败，请检查分支、仓库地址与访问权限")
            raise RuntimeError(f"克隆仓库失败: {last_error[:200]}")

    if not os.listdir(base_path):
        raise RuntimeError(f"项目目录为空，可能是克隆/解压失败: {base_path}")

    items = os.listdir(base_path)
    real_items = [item for item in items if item not in {"__MACOSX", ".DS_Store"}]
    if ".git" not in items and len(real_items) == 1:
        single_item = os.path.join(base_path, real_items[0])
        if not os.path.islink(single_item) and os.path.isdir(single_item):
            base_path = single_item

    if not _has_any_file(base_path):
        raise RuntimeError(f"项目目录为空，可能是克隆/解压失败: {base_path}")

    if with_fingerprint:
        return base_path, fingerprint or await asyncio.to_thread(
            workspace_fingerprint, Path(base_path)
        )
    return base_path


def cleanup_workspace(task_id: str) -> None:
    """Remove the temporary workspace directory created for a task."""
    shutil.rmtree(_WORKSPACE_ROOT / task_id, ignore_errors=True)
