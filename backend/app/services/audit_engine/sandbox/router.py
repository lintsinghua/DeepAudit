from dataclasses import dataclass

from docker.errors import ImageNotFound

import docker

from .models import SandboxProfile


@dataclass(frozen=True)
class SandboxImageSelection:
    profile: SandboxProfile
    fallback_notice: str | None = None
    selected_image: str | None = None

    @property
    def image(self) -> str:
        return self.selected_image or self.profile.image


class SandboxImageRouter:
    def __init__(self, client: docker.DockerClient | None = None):
        self._client = client

    def route(self, languages: list[str], engine_mode: str = "standard") -> SandboxImageSelection:
        names = {name.strip().casefold() for name in languages}
        if engine_mode in ("deep_joern", "deep_codeql"):
            profile, features = SandboxProfile.DEEP, "deep analysis tools"
        elif names & {"java", "kotlin", "go", "golang"}:
            profile, features = SandboxProfile.JVM_GO, "Java, Kotlin and Go LSP tools"
        elif names & {"c", "cpp", "c++", "rust"}:
            profile, features = SandboxProfile.NATIVE, "native-language LSP tools"
        else:
            return SandboxImageSelection(SandboxProfile.BASE)

        base = SandboxProfile.BASE.image
        # Match the configured registry (including mirrors) and version. Source
        # deployments use local tags but can also pull the official extensions.
        if base == "deepaudit/sandbox-base:latest":
            base = "ghcr.io/lintsinghua/deepaudit-sandbox:latest"
        repository, _, tag = base.rpartition(":")
        published = None
        if (
            engine_mode != "deep_codeql"
            and repository.endswith("/deepaudit-sandbox")
            and "@" not in base
        ):
            published = f"{repository}:{profile.value}-{tag}"

        client = self._client or docker.from_env()
        try:
            for image in (profile.image, published):
                if not image:
                    continue
                try:
                    client.images.get(image)
                except ImageNotFound:
                    continue
                return SandboxImageSelection(profile, selected_image=image)
        finally:
            if self._client is None:
                client.close()

        build = f"bash docker/sandbox/build.sh {profile.value}"
        if engine_mode == "deep_codeql":
            build += " --with-codeql"
        hint = f"Pull {published} or run" if published else "Run"
        return SandboxImageSelection(
            SandboxProfile.BASE,
            f"Using {SandboxProfile.BASE.image}. {hint} {build} to enable {features} ({profile.image}).",
        )
