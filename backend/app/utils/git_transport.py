"""Parse repository destinations once and bind outbound connections to checked IPs."""

import asyncio
import ipaddress
import os
import re
import socket
from base64 import b64encode
from dataclasses import dataclass
from fnmatch import fnmatchcase
from urllib.parse import unquote, urlsplit

import httpx

from app.core.config import settings
from app.utils.network import public_ip
from app.utils.repo_utils import parse_repository_url, trusted_repository_origin

_BAD_URL = "无效的仓库 URL"
_BLOCKED_HOST = "仓库主机未获授权"
_PORTS = {"http": 80, "https": 443, "ssh": 22, "git": 9418}
_HOST = r"(?:\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+)"
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_UNSAFE = re.compile(r"""[\x00-\x1f\x7f\\'";|&$<>*?{}()`]""")


@dataclass(frozen=True)
class GitTarget:
    scheme: str
    host: str
    port: int
    username: str | None

    def addresses(self) -> list[str]:
        return resolve_git_host(self.host, self.port, ssh=self.scheme == "ssh")


def parse_git_target(url: str, repo_type: str | None = None) -> GitTarget:
    if not isinstance(url, str) or not url or url.startswith("-") or any(c.isspace() for c in url):
        raise ValueError(_BAD_URL)
    if _UNSAFE.search(unquote(url)):
        raise ValueError(_BAD_URL)

    if url.startswith("git@"):
        match = re.fullmatch(rf"git@({_HOST}):([^:-].*)", url)
        if not match:
            raise ValueError(_BAD_URL)
        authority, path = match.groups()
        scheme, username = "ssh", "git"
    else:
        parsed = urlsplit(url)
        scheme, path = parsed.scheme, parsed.path
        if scheme not in _PORTS or not parsed.netloc or parsed.query or parsed.fragment:
            raise ValueError(_BAD_URL)
        userinfo, at, authority = parsed.netloc.rpartition("@")
        username = parsed.username
        if at:
            if any(c.isspace() or c in "/@\\" for c in unquote(userinfo)):
                raise ValueError(_BAD_URL)
            if scheme == "ssh":
                if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", userinfo):
                    raise ValueError(_BAD_URL)
            elif (
                scheme in ("http", "https")
                and repo_type in ("github", "gitlab", "gitea", "bitbucket", "gitblit")
                and re.fullmatch(r"[\w~.%-]+(?::[\w~.%+:=-]+)?", userinfo, re.ASCII)
            ):
                # Existing provider URLs can carry credentials, scoped to their configured origin.
                trusted_repository_origin(url, repo_type)
            else:
                raise ValueError(_BAD_URL)

    if scheme == "ssh" and any(c.isspace() for c in unquote(path)):
        raise ValueError(_BAD_URL)
    match = re.fullmatch(rf"({_HOST})(?::([0-9]+))?", authority)
    if not match:
        raise ValueError(_BAD_URL)
    host = match[1].lower()
    if host.startswith("["):
        host = str(ipaddress.IPv6Address(host[1:-1]))
    port = int(match[2]) if match[2] else _PORTS[scheme]
    if not 1 <= port <= 65535:
        raise ValueError(_BAD_URL)
    return GitTarget(scheme, host, port, username)


def resolve_git_host(host: str, port: int, *, ssh: bool = False) -> list[str]:
    """Check every DNS answer. Only a matching operator exception permits internal addresses."""
    name = host.lower().removesuffix(".")
    rules = settings.GIT_ALLOWED_HOSTS
    if ssh:
        rules += "," + settings.SSH_ALLOWED_HOSTS
    entries = [rule.strip().lower().removesuffix(".") for rule in rules.split(",") if rule.strip()]
    allowed_name = any(fnmatchcase(name, entry) for entry in entries if "/" not in entry)
    networks = []
    for entry in entries:
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            continue  # A hostname or wildcard.
    local_name = False
    try:
        literal = ipaddress.ip_address(name)
    except ValueError:
        if len(name) > 253 or not all(_LABEL.fullmatch(label) for label in name.split(".")):
            raise ValueError(_BAD_URL) from None
        # Some clients interpret shortened, octal or hexadecimal names as IPv4 literals.
        try:
            socket.inet_aton(name)
        except OSError:
            pass
        else:
            raise ValueError(_BAD_URL)
        local_name = "." not in name or name.endswith(
            (".local", ".localhost", ".internal", ".home.arpa", ".lan")
        )
        if local_name and not allowed_name and not networks:
            raise ValueError(_BLOCKED_HOST) from None
        records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        addresses = [ipaddress.ip_address(record[4][0]) for record in records]
        if not addresses:
            raise ValueError(_BLOCKED_HOST) from None
    else:
        addresses = [literal]

    result = []
    for ip in addresses:
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not allowed_name and not any(ip in network for network in networks):
            if local_name:
                raise ValueError(_BLOCKED_HOST)
            public_ip(str(ip), _BLOCKED_HOST)
        result.append(str(ip))
    return list(dict.fromkeys(result))


def validate_git_url(url: str, repo_type: str | None = None) -> bool:
    try:
        target = parse_git_target(url, repo_type)
        if repo_type == "gitblit" and target.scheme != "ssh":
            parse_repository_url(url, repo_type)
        target.addresses()
    except (ValueError, OSError):
        return False
    return True


def gitblit_http_remote(repo_url: str, token: str | None) -> tuple[str, dict[str, str]]:
    """Prepare the canonical Smart HTTP URL and its origin-scoped Git environment."""
    parse_git_target(repo_url, "gitblit")
    repo = parse_repository_url(repo_url, "gitblit")
    if not validate_git_url(repo["clone_url"], "gitblit"):
        raise ValueError("无效或未获授权的 Gitblit 仓库 URL")

    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    parsed = urlsplit(repo_url)
    if not token and parsed.username is not None:
        token = f"{unquote(parsed.username)}:{unquote(parsed.password or '')}"
    if token:
        # Gitblit authenticates native federation tokens with the reserved $gitblit user.
        credential = token if ":" in token else f"$gitblit:{token}"
        basic = b64encode(credential.encode()).decode("ascii")
        index = int(env.get("GIT_CONFIG_COUNT") or 0)
        env["GIT_CONFIG_COUNT"] = str(index + 1)
        env[f"GIT_CONFIG_KEY_{index}"] = f"http.{repo['server_url']}/.extraHeader"
        env[f"GIT_CONFIG_VALUE_{index}"] = f"Authorization: Basic {basic}"
    return repo["clone_url"], env


def ssh_target(url: str) -> tuple[GitTarget, str]:
    target = parse_git_target(url)
    if target.scheme != "ssh":
        raise ValueError("请使用 SSH 仓库地址")
    return target, target.addresses()[0]


class GitHTTPTransport(httpx.AsyncHTTPTransport):
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        host = url.raw_host.decode("ascii")
        addresses = await asyncio.to_thread(resolve_git_host, host, url.port or _PORTS[url.scheme])
        pinned = httpx.Request(
            request.method,
            url.copy_with(host=addresses[0]),
            headers=request.headers,
            stream=request.stream,
            extensions={**request.extensions, "sni_hostname": host},
        )
        return await super().handle_async_request(pinned)


def git_http_client(timeout: float) -> httpx.AsyncClient:
    # A redirected origin must establish its own TLS session even when it shares an IP.
    transport = GitHTTPTransport(limits=httpx.Limits(max_keepalive_connections=0))
    return httpx.AsyncClient(
        transport=transport, timeout=timeout, trust_env=False, follow_redirects=False
    )
